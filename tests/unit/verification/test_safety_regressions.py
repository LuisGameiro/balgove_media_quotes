"""Regressions for digest and context-pack safety at the rendering boundary."""

from __future__ import annotations

from datetime import date
from typing import Any

from media_quotes.context_pack import build_context_pack
from media_quotes.models import ExportQuoteRecord
from media_quotes.processing.digest import _CLAIM_ONLY_MARKER, render_digest
from media_quotes.processing.export import quote_record

REPORT_DATE = date(2026, 10, 1)


def _record(**overrides: object) -> ExportQuoteRecord:
    payload: dict[str, Any] = {
        "quote_id": "Q-20261001-0001",
        "quote_text_original": "Officials said talks would continue through the winter.",
        "source_id": "scmp",
        "source_name": "SCMP",
        "source_tier": 3,
        "source_country_region": "Hong Kong",
        "source_type": "independent",
        "rights_status": "license_held",
        "access_mode": "licensed_database",
        "claim_only": False,
        "original_reporting_flag": "first-hand",
        "source_language": "en",
        "publication_date": "2026-10-01",
        "article_name": "Story",
        "article_url": "https://example.invalid/a",
        "extraction_date": "2026-10-02T00:00:00Z",
        "section_id": "war_intensity",
        "is_obsolete": False,
        "content_hash": "0" * 64,
        "verification": {
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "sha256_substring_match_v1",
            "verified_at": "2026-10-02T00:00:00Z",
        },
    }
    payload.update(overrides)
    return quote_record(**payload)


def _digest_kwargs(**overrides: object) -> dict[str, Any]:
    return {
        "report_date": REPORT_DATE,
        "window_start": REPORT_DATE,
        "window_end": REPORT_DATE,
        "sections": [("war_intensity", "War")],
        **overrides,
    }


def test_digest_fails_closed_for_unrendered_section() -> None:
    record = _record(section_id="sanctions")
    markdown = render_digest([record], **_digest_kwargs())
    assert record.quote_text_original not in markdown
    assert "_No verified quotes in this window._" in markdown


def test_digest_marks_claim_only_records() -> None:
    markdown = render_digest([_record(claim_only=True)], **_digest_kwargs())
    assert _CLAIM_ONLY_MARKER in markdown


def test_digest_escapes_speaker_markdown() -> None:
    markdown = render_digest([_record(speaker="[Jane](https://evil.example)")], **_digest_kwargs())
    assert r"\[Jane\](https://evil.example)" in markdown
    assert "  - Speaker: [Jane](https://evil.example)" not in markdown


def test_digest_indents_multiline_quotes() -> None:
    text = "First line.\nSecond line continues here."
    markdown = render_digest([_record(quote_text_original=text)], **_digest_kwargs())
    assert "- First line.\n  Second line continues here." in markdown


def test_context_pack_excludes_obsolete_and_keeps_claim_only() -> None:
    shown = _record(claim_only=True)
    hidden = _record(quote_id="Q-20261001-0002", is_obsolete=True)
    pack = build_context_pack([shown, hidden])
    assert [item["quote_id"] for item in pack["quotes"]] == [shown.quote_id]
    assert pack["quotes"][0]["claim_only"] is True
