from datetime import UTC, date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from media_quotes.models import ArticleIn, ExportQuoteRecord, QuoteCandidate
from media_quotes.risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag


def test_strict_model_rejects_coercion():
    with pytest.raises(ValidationError):
        ArticleIn(
            canonical_url="https://example.invalid/a",
            title=None,
            publication_date="2026-10-01",  # type: ignore[arg-type]
            extracted_text="text",
            extractor_version="v1",
            content_hash="abc",
        )


def test_article_accepts_typed_date():
    article = ArticleIn(
        canonical_url="https://example.invalid/a",
        title="A",
        publication_date=date(2026, 10, 1),
        extracted_text="text",
        extractor_version="v1",
        content_hash="abc",
    )
    assert article.publication_date == date(2026, 10, 1)


def test_quote_candidate_min_length():
    with pytest.raises(ValidationError):
        QuoteCandidate(
            quote_text="too short",
            article_id=uuid4(),
            char_start=0,
            char_end=9,
        )


# --- export record mirrors data/quotes.schema.json -----------------------------------------


def _export_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "quote_id": "Q-20261005-0001",
        "quote_text_original": "A quote long enough for the schema minimum.",
        "source_id": "reuters",
        "source_name": "Reuters",
        "source_tier": 1,
        "source_country_region": "Global",
        "source_type": "independent",
        "rights_status": "license_held",
        "access_mode": "licensed_database",
        "discovery_method": "sitemap",
        "claim_only": False,
        "original_reporting_flag": "first-hand",
        "source_language": "en",
        "publication_date": "2026-10-05",
        "article_name": "Article",
        "article_url": "https://example.invalid/a",
        "extraction_date": "2026-10-06T09:15:00Z",
        "section_id": "war_intensity",
        "is_obsolete": False,
        "content_hash": "a" * 64,
        "verification": {
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "v1",
            "verified_at": "2026-10-06T09:15:00Z",
        },
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize("tier", [0, 6])
def test_export_record_rejects_out_of_range_source_tier(tier: int) -> None:
    with pytest.raises(ValidationError):
        ExportQuoteRecord.model_validate(_export_payload(source_tier=tier))


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_export_record_rejects_out_of_range_language_confidence(confidence: float) -> None:
    with pytest.raises(ValidationError):
        ExportQuoteRecord.model_validate(_export_payload(language_confidence=confidence))


@pytest.mark.parametrize("status", ["translated", "skipped", "failed", "fixture", ""])
def test_export_record_accepts_schema_translation_statuses(status: str) -> None:
    record = ExportQuoteRecord.model_validate(_export_payload(translation_status=status))
    assert record.translation_status == status


def test_export_record_rejects_unknown_translation_status() -> None:
    with pytest.raises(ValidationError):
        ExportQuoteRecord.model_validate(_export_payload(translation_status="bogus"))


# --- obsolescence review timestamps ---------------------------------------------------------


def _evidence() -> ObsolescenceEvidence:
    return ObsolescenceEvidence(
        old_quote_id="Q-20261001-0001",
        old_content_hash="a",
        newer_article_id="article-2",
        newer_content_hash="b",
        newer_is_first_hand=True,
        newer_rights_cleared=True,
        superseding_span="newer fact",
        decision_id="decision-1",
        rationale="superseded",
    )


def test_naive_review_timestamps_become_utc_aware() -> None:
    naive = datetime(2026, 11, 20, 12, 0)
    flag = ObsolescenceFlag(
        evidence=_evidence(),
        confidence=0.9,
        state="confirmed",
        reviewer="BI",
        reviewed_at=naive,
        raised_at=naive,
    )
    assert flag.reviewed_at is not None and flag.reviewed_at.tzinfo is UTC
    assert flag.raised_at is not None and flag.raised_at.tzinfo is UTC
    assert flag.may_hide_quote(now=datetime(2026, 11, 22, 12, 0, tzinfo=UTC)) is True


def test_explicit_timezone_on_review_timestamp_is_preserved() -> None:
    aware = datetime(2026, 11, 20, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    flag = ObsolescenceFlag(
        evidence=_evidence(), confidence=0.9, state="confirmed", reviewer="BI", reviewed_at=aware
    )
    assert flag.reviewed_at is not None and flag.reviewed_at.utcoffset() == timedelta(hours=2)
