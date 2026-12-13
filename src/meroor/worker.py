"""Háttérfeldolgozó: feladatot bérel, feldolgoz, lezár."""

import logging
import signal
import threading
import time
from datetime import UTC, datetime
from types import FrameType
from typing import Any

import psycopg
from psycopg_pool import ConnectionPool

from meroor import jobs, metrics
from meroor.config import Settings
from meroor.logs import configure_logging

log = logging.getLogger("meroor.worker")
STALL_SECONDS = 120


class Worker:
    def __init__(self, pool: ConnectionPool[Any], settings: Settings) -> None:
        self.pool = pool
        self.settings = settings
        self.stopping = threading.Event()
        self.heartbeat = time.monotonic()

    def is_alive(self) -> bool:
        # Adatbázishiba alatt is ver: azon a konténer újraindítása nem segítene.
        return time.monotonic() - self.heartbeat < STALL_SECONDS

    def stop(self, signum: int, frame: FrameType | None) -> None:
        """SIGTERM: a folyamatban lévő feladatot még befejezi, újat már nem vesz fel."""
        log.info("shutdown requested", extra={"signal": signum})
        self.stopping.set()

    def run_once(self) -> bool:
        """Legfeljebb egy feladatot dolgoz fel. Igaz, ha volt munka."""
        settings = self.settings
        with self.pool.connection() as connection:
            for _ in range(jobs.fail_exhausted(connection, settings.max_attempts)):
                metrics.IMPORT_DURATION.labels("failed").observe(
                    settings.lease_seconds * settings.max_attempts
                )
            job = jobs.claim(connection, settings.lease_seconds, settings.max_attempts)
        if job is None:
            return False

        context = {
            "import_id": job.id,
            "attempt": job.attempts,
            "request_id": job.request_id,
        }
        log.info("import started", extra=context)
        started = time.monotonic()
        try:
            with self.pool.connection() as connection:
                result = jobs.process(connection, job)
        except jobs.StaleLeaseError:
            log.warning("lease lost, result discarded", extra=context)
            return True
        except Exception as error:
            log.exception("import attempt failed", extra=context)
            with self.pool.connection() as connection:
                result = jobs.record_failure(connection, job, error, settings.max_attempts)
        if result == "retry":
            metrics.IMPORT_RETRIES.inc()
        else:
            total = (datetime.now(UTC) - job.queued_at).total_seconds()
            metrics.IMPORT_DURATION.labels(result).observe(total)
        log.info(
            "import finished",
            extra=context | {"result": result, "seconds": round(time.monotonic() - started, 3)},
        )
        return True

    def run(self) -> None:
        while not self.stopping.is_set():
            self.heartbeat = time.monotonic()
            try:
                busy = self.run_once()
            except psycopg.Error as error:
                # A bérlet majd lejár, ezért itt elég várni; a feladat nem vész el.
                log.error("database unavailable", extra={"error": type(error).__name__})
                busy = False
            except jobs.StaleLeaseError:
                log.warning("lease lost while recording a failure")
                busy = False
            if not busy:
                self.stopping.wait(self.settings.poll_seconds)


def main() -> None:
    configure_logging("worker")
    settings = Settings()
    pool = ConnectionPool(
        min_size=1, max_size=2, timeout=5, kwargs={"connect_timeout": 3}, open=True
    )
    worker = Worker(pool, settings)
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    metrics.serve_internal(settings.metrics_port, worker.is_alive)
    log.info("worker started", extra={"lease_seconds": settings.lease_seconds})
    worker.run()
    pool.close()
    log.info("worker stopped")


if __name__ == "__main__":
    main()
