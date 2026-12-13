import threading
from typing import Any

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from meroor import jobs
from meroor.config import Settings
from meroor.worker import Worker
from tests.integration.test_jobs import add, expire_lease, state

Pool = ConnectionPool[Any]


def test_loop_survives_database_and_lease_errors_then_stops_on_signal(
    pool: Pool, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = Worker(pool, Settings(poll_seconds=0))
    outcomes = iter([psycopg.OperationalError("megszakadt"), jobs.StaleLeaseError("x"), None])

    def run_once() -> bool:
        outcome = next(outcomes)
        if outcome:
            raise outcome
        worker.stop(15, None)
        return True

    monkeypatch.setattr(worker, "run_once", run_once)
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert next(outcomes, "mind lefutott") == "mind lefutott"


def test_lease_lost_during_processing_discards_the_result(
    pool: Pool, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import_id = add(pool)
    original = jobs.process

    def slow_process(connection: Any, job: jobs.Job) -> str:
        expire_lease(pool)
        with pool.connection() as other:
            assert jobs.claim(other, 30, 3)
        return original(connection, job)

    monkeypatch.setattr(jobs, "process", slow_process)
    assert Worker(pool, settings).run_once() is True
    assert state(pool, import_id) == ("processing", 2), "a másik próbálkozásé maradt"


def test_liveness_detects_a_stalled_loop(pool: Pool, settings: Settings) -> None:
    worker = Worker(pool, settings)
    assert worker.is_alive()
    worker.heartbeat -= 121
    assert not worker.is_alive()
