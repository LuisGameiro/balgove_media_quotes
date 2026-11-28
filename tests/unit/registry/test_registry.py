from datetime import date
from pathlib import Path

import pytest

from media_quotes.registry import SourceRegistryRow, load_sources_csv

SOURCES_CSV = Path(__file__).resolve().parents[3] / "data" / "sources.csv"
ENABLED_SOURCE_IDS = {
    "reuters",
    "bbc",
    "guardian",
    "dw",
    "aljazeera",
    "interfaxukraine",
    "kyivindependent",
    "thehindu",
    "indianexpress",
    "tass",
    "xinhua",
    "globaltimes",
}


def test_load_registry():
    rows = load_sources_csv(SOURCES_CSV)
    assert len(rows) == 28
    by_id = {row.source_id: row for row in rows}
    assert by_id["reuters"].rights_status == "license_held"
    assert by_id["reuters"].license_reference
    assert by_id["reuters"].discovery_method == "sitemap"
    assert by_id["bbc"].discovery_method == "rss"
    assert by_id["kyodo"].paywalled is None
    assert by_id["anadolu"].claim_only is True
    assert by_id["nyt_api"].paywalled is None
    assert by_id["ap"].tier == 5
    assert by_id["ap"].enabled is False
    assert by_id["ap"].rights_status == "pending_counsel_review"
    assert by_id["ap"].tier_block is True
    assert by_id["ap"].availability_status == "blocked"
    assert by_id["anadolu"].tier == 5
    assert by_id["yonhap"].tier == 5
    assert by_id["thehindu"].availability_status == "partial_body"
    assert by_id["indianexpress"].availability_status == "partial_body"
    assert by_id["anadolu"].availability_status == "blocked"
    assert by_id["anadolu"].enabled is False
    assert by_id["anadolu"].rights_status == "license_held"
    assert by_id["yonhap"].enabled is False
    assert by_id["yonhap"].tier_block is True
    assert by_id["yonhap"].availability_status == "blocked"
    assert by_id["yonhap"].rights_status == "license_held"
    assert {row.source_id for row in rows if row.enabled} == ENABLED_SOURCE_IDS
    assert all(row.claim_only for row in rows if row.source_type == "state-controlled")
    assert all(row.archive_start_date == date(2026, 10, 1) for row in rows)


def test_usable_gate_blocks_every_non_cleared_row():
    rows = load_sources_csv(SOURCES_CSV)
    # Rights-review holds and Tier 4-5 sources stay disabled; state-controlled rows remain
    # claim-only.
    assert {row.source_id for row in rows if row.usable} == ENABLED_SOURCE_IDS
    bad = rows[0].model_copy(update={"rights_status": "blocked", "license_reference": ""})
    assert bad.usable is False


def test_policy_flags_travel_with_quotes():
    row = load_sources_csv(SOURCES_CSV)[0]
    flags = row.policy_flags
    assert flags["source_id"] == row.source_id
    assert flags["source_tier"] == row.tier
    assert flags["requires_translation"] == row.requires_translation


def test_strict_row_rejects_bad_boolean():
    base = load_sources_csv(SOURCES_CSV)[0].model_dump(mode="python")
    base["claim_only"] = "maybe"
    with pytest.raises(ValueError):
        SourceRegistryRow.model_validate(base)
