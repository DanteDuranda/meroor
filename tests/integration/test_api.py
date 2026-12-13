from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, generate_latest
from psycopg_pool import ConnectionPool

from meroor.api import create_app
from meroor.config import Settings
from meroor.metrics import QueueCollector, serve_internal
from meroor.worker import Worker
from tests.integration.test_jobs import BAD, GOOD

Pool = ConnectionPool[Any]


def upload(client: TestClient, content: bytes) -> Any:
    return client.post("/api/imports", files={"file": ("teszt.csv", content)})


def test_upload_process_report(client: TestClient, pool: Pool, settings: Settings) -> None:
    response = upload(client, GOOD)
    assert response.status_code == 202
    import_id = response.json()["id"]
    assert client.get(f"/api/imports/{import_id}").json()["status"] == "queued"
    Worker(pool, settings).run_once()
    assert client.get("/api/imports").json()[0]["status"] == "completed"
    assert client.get("/api/meters").json()[0]["readings"] == 2
    report = client.get("/api/meters/HU-001/report").json()
    assert report["daily"] == [{"day": "2026-11-01", "kwh": 10.0}]


def test_rejected_import_lists_its_errors(
    client: TestClient, pool: Pool, settings: Settings
) -> None:
    import_id = upload(client, BAD).json()["id"]
    Worker(pool, settings).run_once()
    detail = client.get(f"/api/imports/{import_id}").json()
    assert detail["status"] == "rejected"
    assert [(e["line"], e["code"]) for e in detail["errors"]] == [(3, "timestamp")]
    assert client.post(f"/api/imports/{import_id}/retry").status_code == 409


def test_same_content_is_not_processed_twice(client: TestClient, pool: Pool) -> None:
    first, second = upload(client, GOOD), upload(client, GOOD)
    assert (first.status_code, second.status_code) == (202, 200)
    assert second.json() == {"id": first.json()["id"], "duplicate": True}


def test_failed_import_can_be_retried(client: TestClient, pool: Pool) -> None:
    import_id = upload(client, GOOD).json()["id"]
    with pool.connection() as connection:
        connection.execute("UPDATE imports SET status = 'failed', attempts = 3")
    assert client.post(f"/api/imports/{import_id}/retry").status_code == 202
    assert client.get(f"/api/imports/{import_id}").json()["attempts"] == 0


@pytest.mark.parametrize(("content", "status"), [(b"", 422), (b"x" * 2001, 413)])
def test_size_limits(client: TestClient, pool: Pool, content: bytes, status: int) -> None:
    assert upload(client, content).status_code == status


def test_unknown_resources(client: TestClient, pool: Pool) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/imports/{missing}").status_code == 404
    assert client.post(f"/api/imports/{missing}/retry").status_code == 404
    assert client.get("/api/meters/HU-999/report").status_code == 404
    assert client.get("/api/meters/rossz/report").status_code == 422


def test_request_id_is_kept_only_when_safe(client: TestClient) -> None:
    ok = client.get("/livez", headers={"X-Request-ID": "abc-12345"})
    assert ok.headers["x-request-id"] == "abc-12345"
    bad = client.get("/livez", headers={"X-Request-ID": 'a"} x'})
    assert bad.headers["x-request-id"] != 'a"} x'


def test_page_is_served_with_strict_csp(client: TestClient) -> None:
    page = client.get("/")
    assert "Mérőőr" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/app.js").headers["content-type"].startswith("text/javascript")


def test_readiness_requires_the_expected_schema(client: TestClient, pool: Pool) -> None:
    assert client.get("/readyz").status_code == 200
    with pool.connection() as connection:
        connection.execute(
            "UPDATE schema_migrations SET name = 'x' || name WHERE name LIKE '0002%'"
        )
    try:
        response = client.get("/readyz")
        assert (response.status_code, response.json()["reason"]) == (503, "schema")
    finally:
        with pool.connection() as connection:
            connection.execute(
                "UPDATE schema_migrations SET name = substr(name, 2) WHERE name LIKE 'x%'"
            )


def test_database_outage_is_503_but_process_stays_alive(settings: Settings) -> None:
    broken: Pool = ConnectionPool(
        "host=127.0.0.1 port=1", min_size=1, timeout=0.3, open=False, reconnect_timeout=0.5
    )
    with TestClient(create_app(settings, broken)) as client:
        assert client.get("/livez").status_code == 200
        assert client.get("/readyz").status_code == 503
        response = client.get("/api/imports")
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"
        assert "127.0.0.1" not in response.text
        registry = CollectorRegistry()
        registry.register(QueueCollector(broken))
        assert b"meroor_database_up 0.0" in generate_latest(registry)


def test_queue_metrics(client: TestClient, pool: Pool) -> None:
    upload(client, GOOD)
    registry = CollectorRegistry()
    registry.register(QueueCollector(pool))
    text = generate_latest(registry).decode()
    assert "meroor_queue_depth 1.0" in text
    assert "meroor_database_up 1.0" in text


def test_internal_port() -> None:
    import httpx

    alive = True
    server = serve_internal(0, lambda: alive)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert "meroor_import_duration_seconds" in httpx.get(f"{base}/metrics").text
        assert httpx.get(f"{base}/livez").status_code == 200
        alive = False
        assert httpx.get(f"{base}/livez").status_code == 503
        assert httpx.get(f"{base}/x").status_code == 404
    finally:
        server.shutdown()
