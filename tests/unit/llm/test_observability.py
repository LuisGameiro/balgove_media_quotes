"""Offline tests for logging configuration and optional tracing."""

from __future__ import annotations

import atexit
import sys
import types
from typing import Any, cast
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


def test_configure_tracing_disabled() -> None:
    assert observability.configure_tracing(Settings(_env_file=None, otel_enabled=False)) is None
    assert observability.get_tracer() is None


def test_configure_tracing_enabled_with_fake_sdk(monkeypatch) -> None:
    register_shutdown = MagicMock()
    monkeypatch.setattr(atexit, "register", register_shutdown)
    tracer = object()
    trace = cast(Any, types.ModuleType("opentelemetry.trace"))
    trace.set_tracer_provider = MagicMock()
    trace.get_tracer = MagicMock(return_value=tracer)

    otel = cast(Any, types.ModuleType("opentelemetry"))
    otel.trace = trace

    provider = MagicMock()
    sdk_trace = cast(Any, types.ModuleType("opentelemetry.sdk.trace"))
    sdk_trace.TracerProvider = MagicMock(return_value=provider)

    export = cast(Any, types.ModuleType("opentelemetry.sdk.trace.export"))
    export.BatchSpanProcessor = MagicMock(return_value=MagicMock())
    export.ConsoleSpanExporter = MagicMock(return_value=MagicMock())

    monkeypatch.setitem(sys.modules, "opentelemetry", otel)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk", types.ModuleType("opentelemetry.sdk"))
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", sdk_trace)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace.export", export)

    result = observability.configure_tracing(Settings(_env_file=None, otel_enabled=True))

    assert result is tracer
    assert observability.get_tracer() is tracer
    sdk_trace.TracerProvider.assert_called_once_with()
    export.ConsoleSpanExporter.assert_called_once_with()
    export.BatchSpanProcessor.assert_called_once_with(export.ConsoleSpanExporter.return_value)
    provider.add_span_processor.assert_called_once_with(export.BatchSpanProcessor.return_value)
    trace.set_tracer_provider.assert_called_once_with(provider)
    trace.get_tracer.assert_called_once_with("media_quotes")
    register_shutdown.assert_called_once_with(provider.shutdown)


def test_configure_tracing_uses_http_exporter(monkeypatch: Any) -> None:
    import opentelemetry.sdk.trace.export as export
    import opentelemetry.trace as trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    processor = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(export, "BatchSpanProcessor", processor)
    monkeypatch.setattr(trace, "set_tracer_provider", MagicMock())
    settings = Settings(
        _env_file=None,
        otel_enabled=True,
        otel_exporter_otlp_endpoint="http://127.0.0.1:4318/v1/traces",
    )

    assert observability.configure_tracing(settings) is not None
    exporter = processor.call_args.args[0]
    assert isinstance(exporter, OTLPSpanExporter)


def test_root_span_starts_a_real_span_when_enabled(monkeypatch: Any) -> None:
    tracer = MagicMock()
    tracer.start_as_current_span.return_value.__enter__.return_value = MagicMock()
    monkeypatch.setattr(observability, "get_tracer", lambda: tracer)

    @observability.root_span("work")
    def work(value: int) -> int:
        return value + 1

    assert work(2) == 3
    tracer.start_as_current_span.assert_called_once_with("work")
    assert tracer.start_as_current_span.return_value.__exit__.called


def test_root_span_is_a_noop_when_disabled(monkeypatch: Any) -> None:
    monkeypatch.setattr(observability, "get_tracer", lambda: None)

    @observability.root_span("work")
    def work(value: int) -> int:
        return value + 1

    assert work(2) == 3


def test_cli_entry_defers_settings_and_observability_to_main(monkeypatch: Any) -> None:
    from media_quotes import pipeline
    from media_quotes.cli import app

    calls: list[Settings] = []
    monkeypatch.setattr(app, "get_settings", lambda: calls.append(Settings(_env_file=None)))
    monkeypatch.setattr(app, "configure_observability", calls.append)
    monkeypatch.setattr(app, "main", lambda argv: 0)

    assert app.cli_entry([]) == 0
    # Settings and logging are loaded inside main(), so --help cannot be blocked by a bad .env.
    assert calls == []
    assert not hasattr(pipeline, "configure_observability")  # not per pipeline run


def test_observation_span_disabled_never_configures_tracing(monkeypatch: Any) -> None:
    configure = MagicMock()
    monkeypatch.setattr(observability, "configure_observability", configure)

    with observability.observation_span(
        Settings(_env_file=None, otel_enabled=False), "mq.daily_pipeline", {"report_date": "x"}
    ):
        pass

    configure.assert_not_called()


def test_observation_span_without_tracer_is_noop(monkeypatch: Any) -> None:
    monkeypatch.setattr(observability, "configure_observability", lambda _settings, **_kwargs: None)

    with observability.observation_span(
        Settings(_env_file=None, otel_enabled=True), "mq.daily_pipeline", {}
    ):
        pass


def test_observation_span_passes_only_safe_attributes(monkeypatch: Any) -> None:
    tracer = MagicMock()
    monkeypatch.setattr(
        observability, "configure_observability", lambda _settings, **_kwargs: tracer
    )
    attributes = {"report_date": "2026-11-19", "source_mode": "fixtures", "topic_id": "ukraine-war"}

    with observability.observation_span(
        Settings(_env_file=None, otel_enabled=True), "mq.daily_pipeline", attributes
    ):
        pass

    tracer.start_as_current_span.assert_called_once_with("mq.daily_pipeline", attributes=attributes)
    span = tracer.start_as_current_span.return_value
    span.__enter__.assert_called_once_with()
    span.__exit__.assert_called_once()


def test_observation_span_propagates_exception(monkeypatch: Any) -> None:
    tracer = MagicMock()
    monkeypatch.setattr(
        observability, "configure_observability", lambda _settings, **_kwargs: tracer
    )

    with (
        pytest.raises(ValueError, match="boom"),
        observability.observation_span(
            Settings(_env_file=None, otel_enabled=True), "mq.historical_backfill", {}
        ),
    ):
        raise ValueError("boom")

    span = tracer.start_as_current_span.return_value
    assert span.__exit__.call_args.args[0] is ValueError


def test_configure_tracing_survives_an_existing_provider(monkeypatch: Any) -> None:
    """A second provider (e.g. from Dagster) must not lose all spans or crash startup."""
    register_shutdown = MagicMock()
    monkeypatch.setattr(atexit, "register", register_shutdown)
    tracer = object()
    trace = cast(Any, types.ModuleType("opentelemetry.trace"))
    trace.set_tracer_provider = MagicMock(
        side_effect=RuntimeError("Overriding of current TracerProvider is not allowed")
    )
    trace.get_tracer = MagicMock(return_value=tracer)

    otel = cast(Any, types.ModuleType("opentelemetry"))
    otel.trace = trace

    provider = MagicMock()
    sdk_trace = cast(Any, types.ModuleType("opentelemetry.sdk.trace"))
    sdk_trace.TracerProvider = MagicMock(return_value=provider)
    export = cast(Any, types.ModuleType("opentelemetry.sdk.trace.export"))
    export.BatchSpanProcessor = MagicMock(return_value=MagicMock())
    export.ConsoleSpanExporter = MagicMock(return_value=MagicMock())

    monkeypatch.setitem(sys.modules, "opentelemetry", otel)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk", types.ModuleType("opentelemetry.sdk"))
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", sdk_trace)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace.export", export)

    result = observability.configure_tracing(Settings(_env_file=None, otel_enabled=True))

    assert result is tracer
    assert observability.get_tracer() is tracer
    trace.get_tracer.assert_called_once_with("media_quotes")
    register_shutdown.assert_not_called()  # an uninstalled provider must not be shut down later
