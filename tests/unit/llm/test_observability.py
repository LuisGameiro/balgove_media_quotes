"""Offline tests for structured logging and secret redaction."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
import structlog

from media_quotes import observability
from media_quotes.config import Settings


@pytest.mark.parametrize(
    ("log_json", "renderer_name"),
    [(True, "JSONRenderer"), (False, "ConsoleRenderer")],
)
def test_configure_logging_renderer(monkeypatch, log_json: bool, renderer_name: str) -> None:
    configure = MagicMock()
    monkeypatch.setattr(observability.structlog, "configure", configure)

    observability.configure_logging(Settings(_env_file=None, log_json=log_json))

    configure.assert_called_once()
    kwargs = configure.call_args.kwargs
    assert type(kwargs["processors"][-1]).__name__ == renderer_name
    assert isinstance(kwargs["logger_factory"], structlog.PrintLoggerFactory)
    assert kwargs["cache_logger_on_first_use"] is True


def test_configure_logging_falls_back_for_unknown_level(monkeypatch) -> None:
    configure = MagicMock()
    monkeypatch.setattr(observability.structlog, "configure", configure)

    observability.configure_logging(Settings(_env_file=None, log_level="NOT_A_LEVEL"))

    configure.assert_called_once()


def test_configure_logging_force_flag(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(observability.logging, "basicConfig", lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(observability.structlog, "configure", MagicMock())
    settings = Settings(_env_file=None)

    observability.configure_logging(settings)
    observability.configure_logging(settings, force=False)

    assert calls[0]["force"] is True  # CLI/bootstrap still reset handlers
    assert calls[1]["force"] is False  # Dagster must preserve its own handlers


def test_configure_observability_default_resets_and_no_force_dedupes(monkeypatch: Any) -> None:
    basic_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        observability.logging, "basicConfig", lambda **kwargs: basic_calls.append(kwargs)
    )
    configure = MagicMock()
    monkeypatch.setattr(observability.structlog, "configure", configure)
    settings = Settings(_env_file=None)

    # Default calls keep the CLI/bootstrap contract: handlers are reset every time.
    monkeypatch.setattr(observability, "_CONFIGURED_SIGNATURE", None)
    observability.configure_observability(settings)
    observability.configure_observability(settings)
    assert [call["force"] for call in basic_calls] == [True, True]
    assert configure.call_count == 2

    # Explicit no-force calls dedupe by settings signature; Dagster keeps its handlers.
    monkeypatch.setattr(observability, "_CONFIGURED_SIGNATURE", None)
    observability.configure_observability(settings, force=False)
    observability.configure_observability(settings, force=False)
    assert len(basic_calls) == 3
    assert basic_calls[-1]["force"] is False
    assert configure.call_count == 3


def test_secret_scrub_covers_project_keys() -> None:
    event = observability.redact_sensitive(
        None, "event", {"detail": "key=sk-proj-abcdefghijklmnopqrstuvwxyz012345"}
    )
    assert "sk-proj-" not in str(event)
