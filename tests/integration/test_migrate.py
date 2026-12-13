from typing import Any

import pytest
from psycopg_pool import ConnectionPool

from meroor import migrate


def test_second_run_changes_nothing(pool: ConnectionPool[Any]) -> None:
    with pool.connection() as connection:
        assert migrate.migrate(connection) == []


def test_edited_migration_is_refused(
    pool: ConnectionPool[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    name, sql = migrate.available()[0]
    monkeypatch.setattr(migrate, "available", lambda: [(name, sql + "-- módosítva")])
    with pool.connection() as connection, pytest.raises(migrate.MigrationError):
        migrate.migrate(connection)


def test_failing_migration_leaves_no_trace(
    pool: ConnectionPool[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = [*migrate.available(), ("9999_rossz.sql", "CREATE TABLE fele (id int); SELECT 1/0;")]
    monkeypatch.setattr(migrate, "available", lambda: broken)
    with pool.connection() as connection:
        with pytest.raises(Exception, match="division by zero"):
            migrate.migrate(connection)
        assert connection.execute("SELECT to_regclass('fele')").fetchone() == (None,)
