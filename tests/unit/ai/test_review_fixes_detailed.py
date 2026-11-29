"""Targeted review fixes: translation digits, authored-only refusal scan, audit mode."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from conftest import settings_for
from media_quotes.ai.llm_live import is_refusal_text
from media_quotes.ai.translation import _validate_translation

_RECORD: dict[str, Any] = {
    "quote_id": "Q-20261123-0001",
    "quote_text": "A quote that needs translation into English",
    "speaker": "Jane Doe",
    "speaker_resolved": True,
    "article_author": "Jane Doe",
    "article_url": "https://example.invalid/a",
    "section_id": "other",
    "provenance": "live_feed",
    "quote_html": "<span>verbatim</span>",
    "verification": {"verbatim_match": True},
}


def test_validate_translation_rejects_changed_digits() -> None:
    assert _validate_translation("200 drones were deployed", "100 drones were deployed") == (
        "digit_mismatch"
    )
    assert _validate_translation("100 drones were deployed", "100 drones were deployed") is None
    # Multiset, not order: reordered digit runs stay valid.
    assert _validate_translation("26 people in 20 places", "20 people in 26 places") is None


def test_refusal_scan_ignores_copied_native_quote() -> None:
    native_refusal = (
        '{"quote_text": "I cannot provide details about the attack", '
        '"quote_text_en": "Translated quote about the attack", "inference": ""}'
    )
    assert is_refusal_text(native_refusal) is False
    authored_refusal = (
        '{"quote_text": "A routine report", "quote_text_en": "I cannot provide details"}'
    )
    assert is_refusal_text(authored_refusal) is True


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("off", False), ("detect_only", False), ("translate", True)],
)
def test_audit_translation_finding_follows_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, expected: bool
) -> None:
    import media_quotes.ai.data_audit as module

    monkeypatch.setattr(module, "_load_articles", lambda *_a, **_k: ([], []))
    monkeypatch.setattr(module, "_records_for", lambda *_a, **_k: [dict(_RECORD)])
    overrides: dict[str, object] = {}
    if mode == "translate":
        overrides = {
            "llm_provider": "openrouter",
            "llm_model_snapshot": "openai/gpt-4o-mini-2024-07-18",
            "openrouter_api_key": "test-key",
        }
    settings = settings_for(tmp_path, translation_mode=mode, **overrides)

    report, _path = module.audit_data(settings, report_date=date(2026, 11, 23))

    codes = [item["code"] for item in report["findings"]]
    assert ("translation_required_missing" in codes) is expected
