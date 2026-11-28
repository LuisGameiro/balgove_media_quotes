"""Regression tests for validation/adapter edge cases found in the fifth review."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from media_quotes.adapters.registry import build_adapter
from media_quotes.registry import load_sources_csv
from media_quotes.source_configs import SourceConfig
from media_quotes.validation.common import check_columns
from media_quotes.validation.quotes import check_quotes

ROOT = Path(__file__).resolve().parents[3]

FORMAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "publication_date": {"type": "string", "format": "date"},
        "extraction_date": {"type": "string", "format": "date-time"},
        "article_url": {"type": "string", "format": "uri"},
    },
}


def _format_errors(tmp_path: Path, record: dict[str, Any]) -> list[str]:
    store = tmp_path / "quotes.jsonl"
    store.write_text(json.dumps(record) + "\n", encoding="utf-8")
    errors: list[str] = []
    check_quotes(store, {}, set(), FORMAT_SCHEMA, errors)
    return errors


def test_unknown_adapter_hint_is_an_error() -> None:
    row = next(
        row for row in load_sources_csv(ROOT / "data/sources.csv") if row.source_id == "guardian"
    )
    config = SourceConfig.model_validate(
        {
            "source_id": row.source_id,
            "source_name": row.source_name,
            "homepage_url": row.homepage_url,
            "feed_url": row.feed_url,
            "tier": row.tier,
            "cadence_hours": row.cadence_hours,
            "country_region": row.country_region,
            "source_type": row.source_type,
            "claim_only": row.claim_only,
            "language": row.language,
            "requires_translation": row.requires_translation,
            "paywalled": row.paywalled,
            "rights_status": row.rights_status,
            "access_mode": row.access_mode,
            "license_reference": row.license_reference,
            "discovery_method": row.discovery_method,
            "archive_start_date": row.archive_start_date.isoformat(),
            "enabled": row.enabled,
            "notes": row.notes,
            "extractor_hints": {"adapter": "no_such_plugin"},
        }
    )
    with pytest.raises(ValueError, match="unknown adapter plugin"):
        build_adapter(row, source_config=config)


@pytest.mark.parametrize(
    ("field", "value", "format_name"),
    [
        ("publication_date", "2026-13-99", "date"),
        ("extraction_date", "not-a-timestamp", "date-time"),
        ("article_url", "not a uri", "uri"),
    ],
)
def test_schema_format_checks_reject_invalid_date_datetime_and_uri(
    tmp_path: Path, field: str, value: str, format_name: str
) -> None:
    # validate() stops at the first schema error, so each format gets its own record.
    errors = _format_errors(tmp_path, {field: value})
    assert any(f"is not a '{format_name}'" in e for e in errors), errors


def test_unparseable_extraction_date_is_a_validation_error(tmp_path: Path) -> None:
    errors = _format_errors(
        tmp_path,
        {
            "publication_date": "2026-10-01",
            "extraction_date": "not-a-timestamp",
            "article_url": "https://example.invalid/a",
        },
    )
    assert any("invalid extraction_date" in e for e in errors)


def test_columns_are_checked_on_every_row() -> None:
    rows = [
        {"source_id": "a", "extra": ""},
        {"source_id": "b", "extra": "", "oops": "x"},
    ]
    errors: list[str] = []
    check_columns(rows, ["source_id", "extra"], "test.csv", errors)
    assert any("unexpected columns" in message and "oops" in message for message in errors)
