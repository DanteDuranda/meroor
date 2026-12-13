"""Valódi PostgreSQL ellen fut (PG* változók). Minden teszt üres táblákkal indul."""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from meroor.api import create_app
from meroor.config import Settings
from meroor.migrate import migrate


@pytest.fixture(scope="session", autouse=True)
def schema() -> None:
    with psycopg.connect(connect_timeout=5) as connection:
        migrate(connection)


@pytest.fixture
def pool() -> Iterator[ConnectionPool[Any]]:
    with ConnectionPool(min_size=1, max_size=6, timeout=5) as pool:
        with pool.connection() as connection:
            connection.execute(
                "TRUNCATE imports, import_errors, readings, daily_consumption, anomalies"
            )
        yield pool


@pytest.fixture
def settings() -> Settings:
    return Settings(max_upload_bytes=2000, lease_seconds=30, max_attempts=3)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    own_pool: ConnectionPool[Any] = ConnectionPool(min_size=1, max_size=4, timeout=3, open=False)
    with TestClient(create_app(settings, own_pool)) as client:
        yield client
