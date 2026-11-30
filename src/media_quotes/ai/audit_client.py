"""Shared client and response parsing for the two opt-in AI audits."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from ..config import Settings
from ..db.resources import SessionContextFactory
from ..exceptions import ConfigError
from .llm_live import PinnedOpenAIClient
from .llm_openrouter import make_openrouter_client


def make_audit_client(
    settings: Settings,
    *,
    label: str,
    prompt_version: str,
    schema_hash: str,
    session_context: SessionContextFactory | None = None,
) -> PinnedOpenAIClient:
    """Build the pinned paid client used by an audit command."""
    if settings.llm_provider.strip().lower() != "openrouter":
        raise ConfigError(f"{label} requires LLM_PROVIDER=openrouter")
    from .llm_cache import DbDecisionCache

    cache_hooks = (
        DbDecisionCache(settings, session_context=session_context)
        if settings.persist_to_postgres
        else None
    )
    return PinnedOpenAIClient(
        make_openrouter_client(settings),
        model_snapshot=settings.llm_model_snapshot,
        prompt_version=prompt_version,
        schema_hash_value=schema_hash,
        cache_hooks=cache_hooks,
        max_completion_tokens=settings.openrouter_max_completion_tokens,
    )


def parse_audit_response[T: BaseModel](raw: str, *, label: str, model: Callable[[Any], T]) -> T:
    """Parse one strict JSON object from an audit provider."""
    if not raw.lstrip().startswith("{"):
        raise ConfigError(f"{label} response must be a JSON object")
    try:
        return model(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ConfigError(f"{label} response does not match the schema") from exc
