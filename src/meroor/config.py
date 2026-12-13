"""Futásidejű beállítások. Minden környezeti változóból jön, alapérték csak nem titkos elemhez van.

Az adatbázis-kapcsolatot a libpq szabványos változói (PGHOST, PGUSER, PGPASSWORD, PGDATABASE)
adják, így a jelszó nem kerül összefűzött URL-be, amely naplóban vagy hibaüzenetben kiszivároghat.
"""

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    version: str = field(default_factory=lambda: os.environ.get("APP_VERSION", "dev"))
    environment: str = field(default_factory=lambda: os.environ.get("APP_ENV", "local"))
    http_port: int = field(default_factory=lambda: _int("HTTP_PORT", 8000))
    metrics_port: int = field(default_factory=lambda: _int("METRICS_PORT", 9100))
    max_upload_bytes: int = field(default_factory=lambda: _int("MAX_UPLOAD_BYTES", 4 * 1024 * 1024))
    lease_seconds: int = field(default_factory=lambda: _int("LEASE_SECONDS", 30))
    max_attempts: int = field(default_factory=lambda: _int("MAX_ATTEMPTS", 3))
    poll_seconds: int = field(default_factory=lambda: _int("POLL_SECONDS", 1))
