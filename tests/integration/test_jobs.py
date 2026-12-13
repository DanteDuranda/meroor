from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from psycopg_pool import ConnectionPool

from meroor import jobs
from meroor.config import Settings
from meroor.worker import Worker

GOOD = (
    b"meter_id,timestamp,value\n"
    b"HU-001,2026-11-01T00:00:00+01:00,100\n"
    b"HU-001,2026-11-02T00:00:00+01:00,110\n"
)
BAD = b"meter_id,timestamp,value\nHU-001,2026-11-01T00:00:00+01:00,100\nHU-001,rossz,1\n"
Pool = ConnectionPool[Any]


def add(pool: Pool, content: bytes = GOOD) -> UUID:
    with pool.connection() as connection:
        return jobs.enqueue(connection, "teszt.csv", content, "req-12345")[0]


def one(pool: Pool, sql: Any, *params: object) -> tuple[Any, ...]:
    with pool.connection() as connection:
        row = connection.execute(sql, params).fetchone()
    assert row is not None
    return row


def state(pool: Pool, import_id: UUID) -> tuple[str, int]:
    status, attempts = one(pool, "SELECT status, attempts FROM imports WHERE id = %s", import_id)
    return status, attempts


def expire_lease(pool: Pool) -> None:
    with pool.connection() as connection:
        connection.execute("UPDATE imports SET lease_until = now() - interval '1 second'")


def test_good_file_is_completed(pool: Pool, settings: Settings) -> None:
    import_id = add(pool)
    worker = Worker(pool, settings)
    assert worker.run_once() is True
    assert worker.run_once() is False
    assert state(pool, import_id) == ("completed", 1)
    assert one(pool, "SELECT kwh::int FROM daily_consumption WHERE meter_id = 'HU-001'") == (10,)


def test_bad_file_is_rejected_without_partial_data(pool: Pool, settings: Settings) -> None:
    import_id = add(pool, BAD)
    Worker(pool, settings).run_once()
    assert state(pool, import_id) == ("rejected", 1)
    assert one(pool, "SELECT line, code FROM import_errors") == (3, "timestamp")
    assert one(pool, "SELECT count(*) FROM readings") == (0,)


def test_parallel_workers_never_share_a_job(pool: Pool) -> None:
    for index in range(12):
        add(pool, GOOD + b"\n" * index)

    def claim(_: int) -> UUID | None:
        with pool.connection() as connection:
            job = jobs.claim(connection, 30, 3)
        return job.id if job else None

    with ThreadPoolExecutor(6) as executor:
        claimed = [job for job in executor.map(claim, range(20)) if job]
    assert len(claimed) == 12
    assert len(set(claimed)) == 12


def test_crashed_workers_job_is_taken_over_after_lease(pool: Pool, settings: Settings) -> None:
    import_id = add(pool)
    with pool.connection() as connection:
        assert jobs.claim(connection, 30, 3)  # az első worker itt "meghal"
    worker = Worker(pool, settings)
    assert worker.run_once() is False, "érvényes bérletet nem vehet el"
    expire_lease(pool)
    assert worker.run_once() is True
    assert state(pool, import_id) == ("completed", 2)


def test_late_worker_cannot_overwrite_the_result(pool: Pool) -> None:
    import_id = add(pool)
    with pool.connection() as connection:
        late = jobs.claim(connection, 30, 3)
    expire_lease(pool)
    with pool.connection() as connection:
        current = jobs.claim(connection, 30, 3)
    assert late and current
    with pool.connection() as connection, pytest.raises(jobs.StaleLeaseError):
        jobs.process(connection, late)
    assert one(pool, "SELECT count(*) FROM readings") == (0,), "a megkésett írás visszagördült"
    with pool.connection() as connection:
        assert jobs.process(connection, current) == "completed"
    assert state(pool, import_id) == ("completed", 2)


def test_unexpected_error_is_retried_then_failed_then_manually_restarted(
    pool: Pool, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import_id = add(pool)
    worker = Worker(pool, settings)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "analyse_meter", lambda readings: 1 / 0)
        for attempt in (1, 2):
            assert worker.run_once() is True
            assert state(pool, import_id) == ("queued", attempt)
            assert worker.run_once() is False, "a várakozási idő alatt nem próbálkozik"
            with pool.connection() as connection:
                connection.execute("UPDATE imports SET available_at = now()")
        worker.run_once()
    assert state(pool, import_id) == ("failed", 3)
    with pool.connection() as connection:
        assert jobs.retry(connection, import_id) is True
        assert jobs.retry(connection, import_id) is False
    worker.run_once()
    assert state(pool, import_id) == ("completed", 1)


def test_job_that_kills_every_worker_ends_as_failed(pool: Pool, settings: Settings) -> None:
    import_id = add(pool)
    for _ in range(settings.max_attempts):
        with pool.connection() as connection:
            assert jobs.claim(connection, 30, settings.max_attempts)
        expire_lease(pool)
    assert Worker(pool, settings).run_once() is False
    assert state(pool, import_id) == ("failed", 3)


def test_overlapping_import_corrects_the_reading(pool: Pool, settings: Settings) -> None:
    worker = Worker(pool, settings)
    add(pool)
    worker.run_once()
    add(pool, GOOD.replace(b",110", b",125"))
    worker.run_once()
    assert one(pool, "SELECT count(*) FROM readings") == (2,)
    assert one(pool, "SELECT kwh::int FROM daily_consumption") == (25,)
