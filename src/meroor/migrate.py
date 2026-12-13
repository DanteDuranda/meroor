"""Egyirányú, sorszámozott SQL-migrációk.

Szabály: a migráció csak bővíthet (új tábla, új NULL-ozható oszlop, index), hogy az előző
alkalmazásverzió is működjön az új sémán, és a verzió-visszaállítás ne igényeljen sémavisszavonást.
"""

import hashlib
import logging
from importlib import resources
from typing import Any

import psycopg

from meroor.logs import configure_logging

log = logging.getLogger("meroor.migrate")
LOCK_ID = 7_262_001


class MigrationError(RuntimeError):
    pass


def available() -> list[tuple[str, str]]:
    folder = resources.files("meroor") / "migrations"
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    return [(f.name, f.read_text(encoding="utf-8")) for f in files]


def latest() -> str:
    return available()[-1][0]


def migrate(connection: psycopg.Connection[Any]) -> list[str]:
    """Egyetlen tranzakcióban fut: vagy minden hiányzó lépés érvényesül, vagy egyik sem."""
    applied_now = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz DEFAULT now())"
        )
        done: dict[str, str] = dict(
            connection.execute("SELECT name, sha256 FROM schema_migrations").fetchall()
        )
        for name, sql in available():
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if name in done:
                if done[name] != digest:
                    raise MigrationError(f"a már lefuttatott {name} tartalma megváltozott")
                continue
            connection.execute(sql)
            connection.execute(
                "INSERT INTO schema_migrations (name, sha256) VALUES (%s, %s)", (name, digest)
            )
            applied_now.append(name)
    return applied_now


def main() -> None:
    configure_logging("migrate")
    with psycopg.connect(connect_timeout=5) as connection:
        applied = migrate(connection)
    log.info("migrations finished", extra={"applied": applied, "schema": latest()})


if __name__ == "__main__":
    main()
