"""Budget-cap propagation and metered-call release when a provider call fails."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

import pytest

from conftest import llm_settings
from media_quotes.ai.judge import OpenRouterJudgeProvider
from media_quotes.ai.llm_openrouter import OpenRouterInferenceProvider
from media_quotes.ai.metering import CallMeter, call_meter, record_call
from media_quotes.ai.translation import (
    OpenRouterTranslationProvider,
    TranslationResult,
    translate_quote,
)
from media_quotes.config import Settings
from media_quotes.exceptions import BudgetExceededError
from media_quotes.models import ExportQuoteRecord
from media_quotes.processing.digest import render_digest
from media_quotes.processing.export import quote_record

_SOURCE = "Україна готується до переговорів"


def _translation_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"translation_mode": "translate"}
    values.update(overrides)
    return llm_settings(**values)


def _judge_settings() -> Settings:
    return llm_settings(
        ai_judge_mode="shadow", ai_judge_model_snapshot="openai/gpt-4o-mini-2024-07-18"
    )


class RaisingCompletions:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def create(self, **kwargs: Any) -> Any:
        raise self.exc


def _client(completions: RaisingCompletions) -> Any:
    return type("Client", (), {"chat": type("Chat", (), {"completions": completions})()})()


def test_translation_budget_error_is_not_swallowed() -> None:
    class BudgetProvider:
        def translate(
            self, *, quote_text: str, source_language: str, target_language: str = "en"
        ) -> TranslationResult:
            raise BudgetExceededError("translation cap")

    with pytest.raises(BudgetExceededError, match="translation cap"):
        translate_quote(
            _SOURCE,
            source_language="uk",
            settings=_translation_settings(),
            provider=BudgetProvider(),
        )


def test_judge_budget_error_is_not_swallowed() -> None:
    judge = OpenRouterJudgeProvider(
        _judge_settings(), client=_client(RaisingCompletions(BudgetExceededError("judge cap")))
    )
    with pytest.raises(BudgetExceededError, match="judge cap"):
        judge.decide(task="topic_uncertain", context={"title": "War in Ukraine"})


def _record() -> ExportQuoteRecord:
    """One valid quote in war_intensity so the digest actually calls the provider."""
    return quote_record(
        quote_id="Q-20261119-0001",
        quote_text_original="Air defence deliveries will accelerate this winter.",
        source_id="guardian",
        source_name="Guardian",
        source_tier=2,
        source_country_region="UK",
        source_type="publicly funded",
        rights_status="license_held",
        access_mode="licensed_database",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date="2026-11-19",
        article_name="Article",
        article_url="https://example.invalid/article",
        extraction_date="2026-11-19T12:00:00Z",
        section_id="war_intensity",
        is_obsolete=False,
        content_hash="0" * 64,
        verification={
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "sha256_substring_match_v1",
            "verified_at": "2026-11-19T12:00:00Z",
        },
    )


def test_digest_budget_error_is_not_swallowed() -> None:
    class BudgetProvider:
        def infer(self, *, section_id: str, section_name: str, quote_texts: Sequence[str]) -> str:
            raise BudgetExceededError("inference cap")

    with pytest.raises(BudgetExceededError, match="inference cap"):
        render_digest(
            [_record()],
            report_date=date(2026, 11, 19),
            window_start=date(2026, 11, 1),
            window_end=date(2026, 11, 19),
            sections=[("war_intensity", "War Intensity")],
            provider=BudgetProvider(),  # type: ignore[arg-type]
        )


def test_failed_translation_call_releases_meter_slot() -> None:
    meter = CallMeter(max_calls=1)
    provider = OpenRouterTranslationProvider(
        _translation_settings(persist_to_postgres=False),
        client=_client(RaisingCompletions(RuntimeError("network down"))),
    )
    with call_meter(meter):
        with pytest.raises(RuntimeError, match="network down"):
            provider.translate(quote_text=_SOURCE, source_language="uk")
        assert meter.calls == 0
        assert record_call() is meter


def test_failed_judge_call_releases_meter_slot() -> None:
    meter = CallMeter(max_calls=1)
    judge = OpenRouterJudgeProvider(
        _judge_settings(), client=_client(RaisingCompletions(RuntimeError("network down")))
    )
    with call_meter(meter):
        decision = judge.decide(task="topic_uncertain", context={"title": "War in Ukraine"})
        assert decision.verdict == "escalate"
        assert meter.calls == 0
        assert record_call() is meter


def test_failed_inference_call_releases_meter_slot() -> None:
    meter = CallMeter(max_calls=1)
    provider = OpenRouterInferenceProvider(
        llm_settings(), client=_client(RaisingCompletions(RuntimeError("network down")))
    )
    with call_meter(meter):
        with pytest.raises(RuntimeError, match="network down"):
            provider.infer(section_id="war_intensity", section_name="War", quote_texts=["q1"])
        assert meter.calls == 0
        assert record_call() is meter
