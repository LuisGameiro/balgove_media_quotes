"""Structured logging and optional OpenTelemetry distributed tracing."""

from __future__ import annotations

import atexit
import functools
import logging
import re
import sys
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

import structlog

from .config import Settings

if TYPE_CHECKING:
    from opentelemetry.trace import Tracer

_SENSITIVE_PATTERNS = (
    "password",
    "secret",
    "token",
    "api_key",
    "authorization",
    "auth_token",
    "access_token",
    "database_url",
    "private_key",
)


def _is_sensitive_key(key: Any) -> bool:
    norm = str(key).casefold().replace("-", "_")
    return any(p in norm for p in _SENSITIVE_PATTERNS)


_SECRET_STRING_PATTERNS = re.compile(
    r"("
    r"[a-z][a-z0-9+.-]*://[^:@/\s]+:[^@/\s]+@"
    r"|Bearer\s+[A-Za-z0-9._~+/-]+"
    r"|Basic\s+[A-Za-z0-9+/=]+"
    r"|sk-[A-Za-z0-9_-]{20,}"
    r")",
    re.IGNORECASE,
)


def _scrub_string(s: str) -> str:
    return _SECRET_STRING_PATTERNS.sub("[REDACTED_SECRET]", s)


def _redact(value: Any) -> Any:
    """Redact sensitive mapping keys, string secrets, and collections."""
    if isinstance(value, str):
        return _scrub_string(value)
    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for k, v in value.items():
            if _is_sensitive_key(k):
                redacted[str(k)] = "[REDACTED]"
            else:
                redacted[str(k)] = _redact(v)
        return redacted
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return [_redact(item) for item in value]
    if value is None or isinstance(value, (int, float, bool)):
        return value
    # Exceptions and other objects can hide secrets in their string form.
    return _scrub_string(str(value))


def redact_event_dict(
    _logger: Any, _method_name: str, event_dict: MutableMapping[str, Any]
) -> dict[str, Any]:
    """Structlog processor that redacts secrets before output formatting."""
    return _redact(dict(event_dict))  # type: ignore[no-any-return]


# Backwards-compatible name used by older callers and tests.
redact_sensitive = redact_event_dict

_P = ParamSpec("_P")
_R = TypeVar("_R")

_active_tracer: Tracer | None = None


def get_tracer() -> Tracer | None:
    """Return the tracer installed by configure_tracing, if tracing is enabled."""
    return _active_tracer


def root_span(name: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Wrap work in a top-level OTel span; a no-op while tracing is disabled."""

    def decorate(func: Callable[_P, _R]) -> Callable[_P, _R]:
        @functools.wraps(func)
        def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            tracer = get_tracer()
            if tracer is None:
                return func(*args, **kwargs)
            with tracer.start_as_current_span(name):
                return func(*args, **kwargs)

        return wrapped

    return decorate


def configure_logging(settings: Settings, force: bool = True) -> None:
    """Configure stdlib and structlog logging handlers and formatters."""
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_event_dict,
    ]

    log_level = getattr(logging, settings.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=log_level,
        force=force,
    )

    if settings.log_json:
        processors: list[structlog.types.Processor] = [
            *shared_processors,
            structlog.processors.JSONRenderer(),
        ]
    else:
        processors = [*shared_processors, structlog.dev.ConsoleRenderer()]

    structlog.configure(
        processors=processors,
        logger_factory=structlog.PrintLoggerFactory(sys.stderr),
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        cache_logger_on_first_use=True,
    )


def configure_tracing(settings: Settings) -> Tracer | None:
    """Configure OpenTelemetry tracing if enabled; return the tracer when active."""
    global _active_tracer
    _active_tracer = None
    if not settings.otel_enabled:
        return None

    from importlib import import_module

    try:
        trace = import_module("opentelemetry.trace")
        provider = import_module("opentelemetry.sdk.trace").TracerProvider()
        export = import_module("opentelemetry.sdk.trace.export")
        if settings.otel_exporter_otlp_endpoint:
            otlp = import_module("opentelemetry.exporter.otlp.proto.http.trace_exporter")
            exporter = otlp.OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
        else:
            exporter = export.ConsoleSpanExporter()
        provider.add_span_processor(export.BatchSpanProcessor(exporter))
        try:
            trace.set_tracer_provider(provider)
        except Exception as exc:
            # Another library installed a provider first; OpenTelemetry refuses overrides.
            logging.getLogger(__name__).warning(
                "OTEL_ENABLED=true but a tracer provider is already installed (%s); "
                "using the existing provider",
                exc,
            )
        else:
            atexit.register(provider.shutdown)
        _active_tracer = trace.get_tracer("media_quotes")
        return _active_tracer
    except ImportError:
        # Fail closed: OTEL_ENABLED without the SDK must not crash process startup.
        logging.getLogger(__name__).warning(
            "OTEL_ENABLED=true but OpenTelemetry packages are unavailable; tracing disabled"
        )
        return None


# Process-wide dedupe state stays module-level so callers can inspect/reset it directly.
_CONFIGURED_SIGNATURE: tuple[Any, ...] | None = None
_CONFIGURED_TRACER: Tracer | None = None


def configure_observability(settings: Settings, force: bool = True) -> Tracer | None:
    """Configure logging/tracing once per distinct settings signature unless forced."""
    global _CONFIGURED_SIGNATURE, _CONFIGURED_TRACER
    signature = (
        settings.log_level,
        settings.log_json,
        settings.otel_enabled,
        settings.otel_exporter_otlp_endpoint,
    )
    if not force and signature == _CONFIGURED_SIGNATURE:
        return _CONFIGURED_TRACER
    configure_logging(settings, force=force)
    tracer = configure_tracing(settings)
    _CONFIGURED_SIGNATURE = signature
    _CONFIGURED_TRACER = tracer
    return tracer


@contextmanager
def observation_span(
    settings: Settings, name: str, attributes: Mapping[str, Any]
) -> Iterator[None]:
    """Emit one optional OTel span; callers pass identifiers only, never payload text."""
    if not settings.otel_enabled:
        yield
        return
    tracer = configure_observability(settings, force=False)
    if tracer is None:
        yield
        return
    with tracer.start_as_current_span(name, attributes=dict(attributes)):
        yield
