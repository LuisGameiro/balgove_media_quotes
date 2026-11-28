"""PostgreSQL advisory locks serializing artifact writes across hosts."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from ..config import Settings
from ..exceptions import ConfigError

ARTIFACT_WRITE_LOCK = "media_quotes:artifact-write"

_held = threading.local()


def _lock_key(namespace: str) -> int:
    """Stable signed 64-bit key derived from the namespace."""
    digest = hashlib.sha256(namespace.encode("utf-8")).digest()[:8]
    return int.from_bytes(digest, byteorder="big", signed=True)


@contextmanager
def advisory_lock(settings: Settings, namespace: str = ARTIFACT_WRITE_LOCK) -> Iterator[None]:
    """Hold the shared artifact-write lock, or no-op in offline/single-host mode."""
    if not (settings.persist_to_postgres and settings.multi_host):
        yield
        return

    # Nested pipeline/backfill calls share one session lock; re-enter without a second
    # connection (pg_try_advisory_lock on a new connection would fail against ourselves).
    key = _lock_key(namespace)
    depth = int(getattr(_held, "depth", 0))
    if depth:
        if getattr(_held, "key", None) != key:
            raise ConfigError("nested advisory locks must use the same namespace")
        _held.depth = depth + 1
        try:
            yield
        finally:
            _held.depth -= 1
        return

    import psycopg

    url = settings.database_url_value.replace("postgresql+psycopg://", "postgresql://", 1)
    connection = psycopg.connect(
        url, connect_timeout=settings.postgres_connect_timeout, autocommit=True
    )
    _held.depth = 1
    _held.key = key
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", (key,))
            row = cursor.fetchone()
        if row is None or not row[0]:
            raise ConfigError(f"could not acquire advisory lock: {namespace}")
        try:
            yield
        finally:
            # Best-effort release; session death also drops the lock on a crash.
            with suppress(Exception), connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", (key,))
    finally:
        _held.depth = 0
        _held.key = None
        connection.close()
