"""Postgres engine runtime options stay bounded and explicit."""

from __future__ import annotations

from contextlib import nullcontext
from typing import Any

from media_quotes import pipeline
from media_quotes.config import Settings
from media_quotes.db import engine as engine_module


def test_postgres_engine_receives_timeouts_and_pool_limits(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_create_engine(url: str, **kwargs: Any) -> object:
        calls.append((url, kwargs))
        return object()

    monkeypatch.setattr(engine_module, "create_engine", fake_create_engine)
    engine_module.create_db_engine_from_url(
        "postgresql+psycopg://news:secret@localhost/news",
        connect_timeout=7,
        statement_timeout_ms=1234,
        pool_size=2,
        max_overflow=3,
    )

    assert calls[0][1]["connect_args"] == {
        "connect_timeout": 7,
        "options": "-c statement_timeout=1234",
    }
    assert calls[0][1]["pool_size"] == 2
    assert calls[0][1]["max_overflow"] == 3
    assert calls[0][1]["pool_pre_ping"] is True


def test_bootstrap_engine_can_disable_statement_timeout(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_from_url(url: str, **kwargs: Any) -> object:
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(engine_module, "create_db_engine_from_url", fake_from_url)
    settings = Settings(
        _env_file=None,
        postgres_connect_timeout=9,
        postgres_statement_timeout_ms=5000,
        postgres_pool_size=4,
        postgres_pool_max_overflow=1,
    )
    engine_module.create_db_engine(settings, statement_timeout_ms=0)

    assert seen["connect_timeout"] == 9
    assert seen["statement_timeout_ms"] == 0
    assert seen["pool_size"] == 4
    assert seen["max_overflow"] == 1


def test_default_session_context_passes_runtime_options_to_shared_engine(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_factory(_database_url: str, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return lambda: nullcontext(object())

    monkeypatch.setattr(pipeline, "_shared_session_factory", fake_factory)
    settings = Settings(
        _env_file=None,
        postgres_connect_timeout=8,
        postgres_statement_timeout_ms=4321,
        postgres_pool_size=3,
        postgres_pool_max_overflow=2,
    )
    with pipeline.default_session_context(settings):
        pass

    assert seen == {
        "connect_timeout": 8,
        "statement_timeout_ms": 4321,
        "pool_size": 3,
        "max_overflow": 2,
    }


def test_non_postgres_engine_does_not_receive_postgres_pool_options(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_create_engine(url: str, **kwargs: Any) -> object:
        calls.append(kwargs)
        return object()

    monkeypatch.setattr(engine_module, "create_engine", fake_create_engine)
    engine_module.create_db_engine_from_url("sqlite://")

    assert calls == [{"pool_pre_ping": True, "future": True}]
