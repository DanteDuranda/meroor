"""HTTP API és webes felület."""

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from importlib import resources
from typing import Annotated, Any, LiteralString
from uuid import UUID

import psycopg
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client.registry import REGISTRY
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import StringConstraints

from meroor import jobs, metrics
from meroor.config import Settings
from meroor.logs import configure_logging
from meroor.migrate import latest

log = logging.getLogger("meroor.api")
REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
MeterId = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{2,31}$")]
Rows = list[dict[str, Any]]

IMPORT_COLUMNS: LiteralString = (
    "id, filename, status, attempts, created_at, finished_at, row_count, last_error"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; connect-src 'self'; img-src 'self' data:; "
    "style-src 'unsafe-inline'; script-src 'self'; form-action 'none'; "
    "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_app(settings: Settings, pool: ConnectionPool[Any]) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Nem várunk az adatbázisra: a folyamat elindul, a /readyz jelzi, hogy még nem kész.
        pool.open(wait=False)
        yield
        pool.close()

    # A CSP miatt a külső CDN-ről töltő dokumentációs oldal ki van kapcsolva; az /openapi.json él.
    app = FastAPI(
        title="Mérőőr", version=settings.version, lifespan=lifespan, docs_url=None, redoc_url=None
    )
    schema = latest()
    static = resources.files("meroor") / "static"
    page = (static / "index.html").read_text(encoding="utf-8")
    script = (static / "app.js").read_text(encoding="utf-8")

    def query(sql: LiteralString, params: tuple[object, ...] = ()) -> Rows:
        with pool.connection() as connection, connection.cursor(row_factory=dict_row) as cursor:
            rows: Rows = cursor.execute(sql, params).fetchall()
            return rows

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if REQUEST_ID.fullmatch(supplied) else str(uuid.uuid4())
        request.state.request_id = request_id
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            seconds = time.perf_counter() - started
            # Az útvonalsablon kerül címkébe, nem a nyers URL: így korlátos a sorozatok száma.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            metrics.HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
            metrics.HTTP_DURATION.labels(route).observe(seconds)
            if route not in ("/livez", "/readyz"):
                log.info(
                    "request",
                    extra={
                        "request_id": request_id,
                        "method": request.method,
                        "route": route,
                        "status": status,
                        "milliseconds": round(seconds * 1000, 1),
                    },
                )
        response.headers["X-Request-ID"] = request_id
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(psycopg.OperationalError)
    def database_unavailable(request: Request, error: Exception) -> JSONResponse:
        # A PoolTimeout is OperationalError; a részletek csak a naplóba kerülnek.
        log.error(
            "database unavailable",
            extra={"request_id": request.state.request_id, "error": type(error).__name__},
        )
        return JSONResponse(
            {"detail": "az adatbázis átmenetileg nem érhető el"}, 503, {"Retry-After": "5"}
        )

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(page)

    @app.get("/app.js", include_in_schema=False)
    def app_js() -> Response:
        return Response(script, media_type="text/javascript")

    @app.get("/livez")
    def livez() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        try:
            with pool.connection(timeout=1.5) as connection:
                row = connection.execute(
                    "SELECT 1 FROM schema_migrations WHERE name = %s", (schema,)
                ).fetchone()
        except psycopg.Error as error:
            return JSONResponse({"status": "not ready", "reason": type(error).__name__}, 503)
        if row is None:
            return JSONResponse({"status": "not ready", "reason": "schema"}, 503)
        return JSONResponse({"status": "ready"})

    @app.get("/version")
    def version() -> dict[str, str]:
        return {"version": settings.version, "environment": settings.environment, "schema": schema}

    @app.post("/api/imports", status_code=202)
    def create_import(request: Request, response: Response, file: UploadFile) -> dict[str, Any]:
        content = file.file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, f"a fájl legfeljebb {settings.max_upload_bytes} bájt lehet")
        if not content:
            raise HTTPException(422, "a fájl üres")
        with pool.connection() as connection:
            import_id, created = jobs.enqueue(
                connection, (file.filename or "névtelen")[:200], content, request.state.request_id
            )
        if not created:
            response.status_code = 200
        log.info(
            "import accepted",
            extra={
                "request_id": request.state.request_id,
                "import_id": import_id,
                "duplicate": not created,
            },
        )
        return {"id": import_id, "duplicate": not created}

    @app.get("/api/imports")
    def list_imports() -> Rows:
        return query(
            "SELECT " + IMPORT_COLUMNS + " FROM imports "  # noqa: S608 - konstans oszloplista
            "ORDER BY created_at DESC LIMIT 50"
        )

    @app.get("/api/imports/{import_id}")
    def get_import(import_id: UUID) -> dict[str, Any]:
        found = query(
            "SELECT " + IMPORT_COLUMNS + " FROM imports "  # noqa: S608 - konstans oszloplista
            "WHERE id = %s",
            (import_id,),
        )
        if not found:
            raise HTTPException(404, "nincs ilyen import")
        errors = query(
            "SELECT line, code, message FROM import_errors WHERE import_id = %s ORDER BY position",
            (import_id,),
        )
        return found[0] | {"errors": errors}

    @app.post("/api/imports/{import_id}/retry", status_code=202)
    def retry_import(import_id: UUID) -> dict[str, Any]:
        with pool.connection() as connection:
            accepted = jobs.retry(connection, import_id)
        if not accepted:
            if not query("SELECT 1 AS found FROM imports WHERE id = %s", (import_id,)):
                raise HTTPException(404, "nincs ilyen import")
            raise HTTPException(409, "csak meghiúsult import indítható újra")
        return {"id": import_id}

    @app.get("/api/meters")
    def list_meters() -> Rows:
        return query(
            "SELECT r.meter_id, count(*) AS readings, max(r.taken_at) AS last_reading, "
            "(SELECT count(*) FROM anomalies a WHERE a.meter_id = r.meter_id) AS anomalies "
            "FROM readings r GROUP BY r.meter_id ORDER BY r.meter_id LIMIT 500"
        )

    @app.get("/api/meters/{meter_id}/report")
    def meter_report(meter_id: MeterId) -> dict[str, Any]:
        if not query("SELECT 1 AS found FROM readings WHERE meter_id = %s LIMIT 1", (meter_id,)):
            raise HTTPException(404, "nincs ilyen mérő")
        daily = query(
            "SELECT day, kwh::float8 AS kwh FROM daily_consumption "
            "WHERE meter_id = %s ORDER BY day",
            (meter_id,),
        )
        found = query(
            "SELECT day, kind, detail FROM anomalies WHERE meter_id = %s ORDER BY day, kind",
            (meter_id,),
        )
        return {"meter_id": meter_id, "daily": daily, "anomalies": found}

    return app


def main() -> None:
    configure_logging("api")
    settings = Settings()
    pool = ConnectionPool(
        min_size=1,
        max_size=8,
        timeout=3,
        kwargs={"connect_timeout": 3},
        open=False,
        check=ConnectionPool.check_connection,
    )
    REGISTRY.register(metrics.QueueCollector(pool))
    metrics.serve_internal(settings.metrics_port, lambda: True)
    uvicorn.run(
        create_app(settings, pool),
        host="0.0.0.0",  # noqa: S104 - konténeren belül minden interfészen figyel
        port=settings.http_port,
        log_config=None,
        server_header=False,
        timeout_graceful_shutdown=20,
    )


if __name__ == "__main__":
    main()
