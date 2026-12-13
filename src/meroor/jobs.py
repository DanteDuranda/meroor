"""Az importok életciklusa. A PostgreSQL egyszerre adattár és feladatsor.

    queued ──claim──> processing ──┬──> completed   (adat mentve)
      ^                   │        ├──> rejected    (hibás fájl, a felhasználó javítja)
      │                   │        └──> failed      (elfogytak a próbálkozások)
      └── újrapróbálás / lejárt bérlet ┘

A feladat kiosztása bérlet: ha a worker meghal, a lease_until lejárta után más veszi át.
Az `attempts` egyben kerítő (fencing) token: a lezárás csak a saját próbálkozást érinti,
így egy megkésett worker nem írhatja felül az utána következő eredményét.
"""

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from meroor.analysis import analyse_meter
from meroor.parsing import RowError, parse_readings

log = logging.getLogger("meroor.jobs")
Connection = psycopg.Connection[Any]


@dataclass(frozen=True)
class Job:
    id: UUID
    content: bytes
    attempts: int
    queued_at: datetime
    request_id: str | None


class StaleLeaseError(RuntimeError):
    """A bérlet közben lejárt, és a feladatot már más próbálkozás birtokolja."""


def enqueue(
    connection: Connection, filename: str, content: bytes, request_id: str | None
) -> tuple[UUID, bool]:
    """Elmenti a fájlt. Azonos tartalomnál a meglévő importot adja vissza (idempotens)."""
    digest = hashlib.sha256(content).hexdigest()
    with connection.transaction():
        row = connection.execute(
            "INSERT INTO imports (filename, sha256, content, request_id) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (sha256) DO NOTHING RETURNING id",
            (filename, digest, content, request_id),
        ).fetchone()
        if row:
            return row[0], True
        existing = connection.execute(
            "SELECT id FROM imports WHERE sha256 = %s", (digest,)
        ).fetchone()
        assert existing is not None  # noqa: S101 - az ütközés bizonyítja, hogy létezik
        return existing[0], False


def claim(connection: Connection, lease_seconds: int, max_attempts: int) -> Job | None:
    """Kiosztja a legrégebbi futtatható feladatot; párhuzamos workerek nem kaphatják ugyanazt."""
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            """
            UPDATE imports SET status = 'processing', attempts = attempts + 1,
                               lease_until = now() + make_interval(secs => %s)
            WHERE id = (
                SELECT id FROM imports
                WHERE (status = 'queued' AND available_at <= now())
                   OR (status = 'processing' AND lease_until < now() AND attempts < %s)
                ORDER BY queued_at
                FOR UPDATE SKIP LOCKED LIMIT 1
            )
            RETURNING id, content, attempts, queued_at, request_id
            """,
            (lease_seconds, max_attempts),
        ).fetchone()
    return Job(**row) if row else None


def fail_exhausted(connection: Connection, max_attempts: int) -> int:
    """Lezárja azokat, amelyeknél az utolsó megengedett próbálkozás közben halt meg a worker."""
    return connection.execute(
        "UPDATE imports SET status = 'failed', finished_at = now(), lease_until = NULL, "
        "last_error = 'a feldolgozó többször megszakadt' "
        "WHERE status = 'processing' AND lease_until < now() AND attempts >= %s",
        (max_attempts,),
    ).rowcount


def _finish(
    connection: Connection, job: Job, status: str, row_count: int | None, error: str | None = None
) -> None:
    updated = connection.execute(
        "UPDATE imports SET status = %s, row_count = %s, last_error = %s, finished_at = now(), "
        "lease_until = NULL WHERE id = %s AND status = 'processing' AND attempts = %s",
        (status, row_count, error, job.id, job.attempts),
    ).rowcount
    if updated != 1:
        raise StaleLeaseError(str(job.id))


def _save_errors(connection: Connection, job: Job, errors: list[RowError]) -> None:
    connection.execute("DELETE FROM import_errors WHERE import_id = %s", (job.id,))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO import_errors (import_id, position, line, code, message) "
            "VALUES (%s, %s, %s, %s, %s)",
            [(job.id, i, e.line, e.code, e.message) for i, e in enumerate(errors)],
        )


def _recompute_meter(connection: Connection, meter_id: str) -> None:
    readings = connection.execute(
        "SELECT taken_at, value FROM readings WHERE meter_id = %s ORDER BY taken_at", (meter_id,)
    ).fetchall()
    report = analyse_meter(readings)
    connection.execute("DELETE FROM daily_consumption WHERE meter_id = %s", (meter_id,))
    connection.execute("DELETE FROM anomalies WHERE meter_id = %s", (meter_id,))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO daily_consumption (meter_id, day, kwh) VALUES (%s, %s, %s)",
            [(meter_id, day, kwh) for day, kwh in report.daily.items()],
        )
        cursor.executemany(
            "INSERT INTO anomalies (meter_id, day, kind, detail) VALUES (%s, %s, %s, %s)",
            [(meter_id, a.day, a.kind, a.detail) for a in report.anomalies],
        )


def process(connection: Connection, job: Job) -> str:
    """Egy tranzakcióban ment mindent: félbeszakadt feldolgozás után nem marad részleges adat."""
    parsed = parse_readings(job.content, datetime.now(UTC))
    with connection.transaction():
        if parsed.errors:
            _save_errors(connection, job, parsed.errors)
            _finish(connection, job, "rejected", None)
            return "rejected"

        meters = sorted({reading.meter_id for reading in parsed.readings})
        for meter_id in meters:
            # Rendezett sorrend: két worker nem várhat körbe egymásra.
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (meter_id,))
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO readings (meter_id, taken_at, value, import_id) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (meter_id, taken_at) "
                "DO UPDATE SET value = EXCLUDED.value, import_id = EXCLUDED.import_id",
                [(r.meter_id, r.taken_at, r.value, job.id) for r in parsed.readings],
            )
        for meter_id in meters:
            _recompute_meter(connection, meter_id)
        _finish(connection, job, "completed", len(parsed.readings))
    return "completed"


def record_failure(connection: Connection, job: Job, error: Exception, max_attempts: int) -> str:
    """Váratlan hiba: exponenciális várakozással újra sorba teszi, vagy végleg lezárja."""
    summary = f"{type(error).__name__}"
    with connection.transaction():
        if job.attempts >= max_attempts:
            _finish(connection, job, "failed", None, summary)
            return "failed"
        connection.execute(
            "UPDATE imports SET status = 'queued', lease_until = NULL, last_error = %s, "
            "available_at = now() + make_interval(secs => %s) "
            "WHERE id = %s AND status = 'processing' AND attempts = %s",
            (summary, 2**job.attempts, job.id, job.attempts),
        )
    return "retry"


def retry(connection: Connection, import_id: UUID) -> bool:
    """Kézi újraindítás; csak végleg meghiúsult importra engedélyezett."""
    return (
        connection.execute(
            "UPDATE imports SET status = 'queued', attempts = 0, queued_at = now(), "
            "available_at = now(), finished_at = NULL, last_error = NULL "
            "WHERE id = %s AND status = 'failed'",
            (import_id,),
        ).rowcount
        == 1
    )
