"""Advisory locks serializing shared artifact writes (offline-safe)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from conftest import settings_for
from media_quotes.config import Settings
from media_quotes.db.locking import ARTIFACT_WRITE_LOCK, _lock_key, advisory_lock
from media_quotes.exceptions import ConfigError


class _FakeCursor:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False

    def execute(self, sql: str, params: tuple[int, ...]) -> None:
        self._connection.executed.append((sql, params))

    def fetchone(self) -> tuple[bool]:
        return (self._connection.results.pop(0),)


class _FakeConnection:
    def __init__(self, *results: bool) -> None:
        self.executed: list[tuple[str, tuple[int, ...]]] = []
        self.results = list(results)
        self.closed = False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def close(self) -> None:
        self.closed = True


def _multi_host_settings(tmp_path: Path, **overrides: object) -> Settings:
    return settings_for(tmp_path, persist_to_postgres=True, multi_host=True, **overrides)


def test_advisory_lock_is_noop_when_persistence_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_args: object, **_kwargs: object) -> Any:
        raise AssertionError("no psycopg connection may be opened")

    monkeypatch.setattr("psycopg.connect", forbid)

    with advisory_lock(settings_for(tmp_path)):
        pass


def test_advisory_lock_is_active_with_persistence_on_single_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _FakeConnection(True)
    monkeypatch.setattr("psycopg.connect", lambda *_a, **_kw: connection)

    with advisory_lock(settings_for(tmp_path, persist_to_postgres=True, multi_host=False)):
        assert not connection.closed

    assert connection.closed


def test_lock_key_is_stable_signed_64bit() -> None:
    key = _lock_key(ARTIFACT_WRITE_LOCK)
    assert -(2**63) <= key < 2**63
    expected = int.from_bytes(
        hashlib.sha256(ARTIFACT_WRITE_LOCK.encode("utf-8")).digest()[:8],
        byteorder="big",
        signed=True,
    )
    assert key == expected == _lock_key(ARTIFACT_WRITE_LOCK)


def test_advisory_lock_sql_order_url_and_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _FakeConnection(True)
    captured: dict[str, Any] = {}

    def fake_connect(url: str, **kwargs: object) -> _FakeConnection:
        captured.update(url=url, kwargs=kwargs)
        return connection

    monkeypatch.setattr("psycopg.connect", fake_connect)
    settings = _multi_host_settings(tmp_path)

    with advisory_lock(settings):
        assert not connection.closed

    assert connection.closed
    key = _lock_key(ARTIFACT_WRITE_LOCK)
    assert connection.executed == [
        ("SELECT pg_advisory_lock(%s)", (key,)),
        ("SELECT pg_advisory_unlock(%s)", (key,)),
    ]
    assert captured["url"] == settings.database_url_value.replace(
        "postgresql+psycopg://", "postgresql://", 1
    )
    assert captured["url"].startswith("postgresql://")
    assert captured["kwargs"]["autocommit"] is True
    assert captured["kwargs"]["connect_timeout"] == settings.postgres_connect_timeout


def test_advisory_lock_waits_instead_of_failing_on_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _FakeConnection(True)
    monkeypatch.setattr("psycopg.connect", lambda *_a, **_kw: connection)

    entered = False
    with advisory_lock(_multi_host_settings(tmp_path)):
        entered = True

    assert entered
    assert connection.executed == [
        ("SELECT pg_advisory_lock(%s)", (_lock_key(ARTIFACT_WRITE_LOCK),)),
        ("SELECT pg_advisory_unlock(%s)", (_lock_key(ARTIFACT_WRITE_LOCK),)),
    ]


def test_advisory_lock_releases_and_closes_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _FakeConnection(True)
    monkeypatch.setattr("psycopg.connect", lambda *_a, **_kw: connection)

    with pytest.raises(RuntimeError, match="boom"), advisory_lock(_multi_host_settings(tmp_path)):
        raise RuntimeError("boom")

    assert [sql for sql, _params in connection.executed] == [
        "SELECT pg_advisory_lock(%s)",
        "SELECT pg_advisory_unlock(%s)",
    ]
    assert connection.closed


@pytest.mark.parametrize("sqlstate", ["55P03", "57014"])
def test_advisory_lock_timeout_raises_config_error_naming_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sqlstate: str
) -> None:
    class TimeoutError(Exception):
        pass

    error = TimeoutError("lock timeout")
    error.sqlstate = sqlstate  # type: ignore[attr-defined]

    class TimeoutCursor:
        def __enter__(self) -> TimeoutCursor:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

        def execute(self, sql: str, params: tuple[int, ...]) -> None:
            if "pg_advisory_lock" in sql:
                raise error

    class TimeoutConnection:
        def cursor(self) -> TimeoutCursor:
            return TimeoutCursor()

        def close(self) -> None:
            pass

    connection = TimeoutConnection()
    captured: dict[str, Any] = {}

    def fake_connect(url: str, **kwargs: object) -> TimeoutConnection:
        captured.update(kwargs)
        return connection

    monkeypatch.setattr("psycopg.connect", fake_connect)
    settings = _multi_host_settings(tmp_path)

    with pytest.raises(ConfigError, match=ARTIFACT_WRITE_LOCK), advisory_lock(settings):
        pass  # pragma: no cover - the acquire fails before the body runs

    options = str(captured["options"])
    assert f"lock_timeout={settings.postgres_statement_timeout_ms}" in options
    assert f"statement_timeout={settings.postgres_statement_timeout_ms}" in options


def test_nested_locks_reuse_one_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _FakeConnection(True)
    connects: list[object] = []

    def fake_connect(*_args: object, **_kwargs: object) -> _FakeConnection:
        connects.append(connection)
        return connection

    monkeypatch.setattr("psycopg.connect", fake_connect)
    settings = _multi_host_settings(tmp_path)

    with advisory_lock(settings), advisory_lock(settings):
        pass

    assert len(connects) == 1
    assert len(connection.executed) == 2  # one acquire, one release


def test_nested_different_namespace_fails_instead_of_reusing_wrong_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = _FakeConnection(True)
    monkeypatch.setattr("psycopg.connect", lambda *_a, **_kw: connection)
    settings = _multi_host_settings(tmp_path)

    with (
        advisory_lock(settings),
        pytest.raises(ConfigError, match="same namespace"),
        advisory_lock(settings, "media_quotes:other"),
    ):
        pass

    assert connection.closed


def test_pipeline_takes_lock_but_backfill_wrapper_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the per-day pipeline takes the lock; the long backfill wrapper adds a span."""
    from media_quotes import pipeline
    from media_quotes.ingestion import backfill

    settings = _multi_host_settings(tmp_path, otel_enabled=True)
    locks: list[str] = []
    spans: list[tuple[str, dict[str, Any]]] = []

    @contextmanager
    def fake_lock(
        _settings: Settings,
        namespace: str = ARTIFACT_WRITE_LOCK,
        **_kwargs: object,
    ) -> Iterator[None]:
        locks.append(namespace)
        yield

    @contextmanager
    def fake_span(_settings: Settings, name: str, attributes: Any) -> Iterator[None]:
        spans.append((name, dict(attributes)))
        yield

    monkeypatch.setattr(pipeline, "advisory_lock", fake_lock)
    monkeypatch.setattr(backfill, "observation_span", fake_span)

    sentinel = object()
    monkeypatch.setattr(pipeline, "_run_daily_pipeline_impl", lambda *_a, **_kw: sentinel)
    monkeypatch.setattr(backfill, "_run_historical_backfill_impl", lambda *_a, **_kw: {"ok": 1})

    assert pipeline.run_daily_pipeline(settings, report_date=date(2026, 11, 19)) is sentinel
    assert backfill.run_historical_backfill(
        settings, start=date(2026, 11, 1), end=date(2026, 11, 2), max_cost=10
    ) == {"ok": 1}

    assert locks == [ARTIFACT_WRITE_LOCK]  # backfill's multi-day wrapper holds no lock
    assert [name for name, _attrs in spans] == ["mq.historical_backfill"]
    assert spans[0][1]["start"] == "2026-11-01"
    assert spans[0][1]["end"] == "2026-11-02"
