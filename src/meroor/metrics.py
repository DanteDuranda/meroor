"""Prometheus-metrikák és a belső (9100-as) port, amelyet a Service nem tesz elérhetővé."""

import threading
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import psycopg
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import REGISTRY, Collector
from psycopg_pool import ConnectionPool

from meroor.config import Settings

HTTP_REQUESTS = Counter(
    "meroor_http_requests_total", "Kiszolgált HTTP-kérések", ["method", "route", "status"]
)
HTTP_DURATION = Histogram(
    "meroor_http_request_duration_seconds",
    "HTTP-kérések kiszolgálási ideje",
    ["route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1, 2.5, 5),
)
IMPORT_DURATION = Histogram(
    "meroor_import_duration_seconds",
    "A feltöltéstől a végállapotig eltelt idő",
    ["result"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)
IMPORT_RETRIES = Counter("meroor_import_retries_total", "Váratlan hiba miatti újrapróbálások")

BUILD_INFO = Gauge("meroor_build_info", "A futó alkalmazás verziója", ["version"])
BUILD_INFO.labels(Settings().version).set(1)

# A 0 értékű idősorok már az első esemény előtt létezzenek: a hibaarány így nem "nincs adat".
for _result in ("completed", "rejected", "failed"):
    IMPORT_DURATION.labels(_result)


class QueueCollector(Collector):
    """A sor állapotát az API méri: ha a worker halott, pont akkor kell látszania."""

    def __init__(self, pool: ConnectionPool[Any]) -> None:
        self.pool = pool

    def describe(self) -> Iterable[GaugeMetricFamily]:
        return []

    def collect(self) -> Iterable[GaugeMetricFamily]:
        up = GaugeMetricFamily("meroor_database_up", "Elérhető-e az adatbázis a példányból")
        try:
            with self.pool.connection() as connection:
                row = connection.execute(
                    "SELECT count(*), "
                    "coalesce(extract(epoch FROM now() - min(queued_at)), 0)::float8 "
                    "FROM imports WHERE status IN ('queued', 'processing')"
                ).fetchone()
        except psycopg.Error:
            up.add_metric([], 0)
            yield up
            return
        assert row is not None  # noqa: S101 - az aggregátum mindig egy sort ad
        up.add_metric([], 1)
        yield up
        depth = GaugeMetricFamily("meroor_queue_depth", "Lezáratlan importok száma")
        depth.add_metric([], row[0])
        yield depth
        age = GaugeMetricFamily(
            "meroor_queue_oldest_age_seconds", "A legrégebbi nyitott import kora"
        )
        age.add_metric([], row[1])
        yield age


def serve_internal(port: int, is_alive: Callable[[], bool]) -> ThreadingHTTPServer:
    """/metrics és /livez háttérszálon."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/metrics":
                self._send(200, generate_latest(REGISTRY), CONTENT_TYPE_LATEST)
            elif self.path == "/livez":
                alive = is_alive()
                self._send(200 if alive else 503, b"ok" if alive else b"stalled", "text/plain")
            else:
                self._send(404, b"", "text/plain")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
