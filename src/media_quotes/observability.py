"""Structured logging with secret redaction."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from typing import Any, ParamSpec, TypeVar

import structlog

from .config import Settings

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

# Process-wide dedupe state stays module-level so callers can inspect/reset it directly.
_CONFIGURED_SIGNATURE: tuple[Any, ...] | None = None


def root_span(_name: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Compatibility decorator; distributed tracing was removed."""

    def decorate(func: Callable[_P, _R]) -> Callable[_P, _R]:
        return func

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


def configure_observability(settings: Settings, force: bool = True) -> None:
    """Configure logging once per distinct settings signature unless forced."""
    global _CONFIGURED_SIGNATURE
    signature = (settings.log_level, settings.log_json)
    if not force and signature == _CONFIGURED_SIGNATURE:
        return
    configure_logging(settings, force=force)
    _CONFIGURED_SIGNATURE = signature
