"""Contract tests for the export retier helper."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def script() -> ModuleType:
    path = ROOT / "scripts" / "migrations" / "retier_exports.py"
    spec = importlib.util.spec_from_file_location("retier_exports_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_retier_updates_only_stored_tier(script: ModuleType, tmp_path: Path) -> None:
    csv_path = tmp_path / "sources.csv"
    csv_path.write_text(
        "source_id,tier,source_name,homepage_url,feed_url,cadence_hours,country_region,"
        "source_type,claim_only,language,requires_translation,paywalled,rights_status,"
        "access_mode,license_reference,discovery_method,archive_start_date,enabled,tier_block,"
        "blocker_reason,availability_status,notes\n"
        "bbc,1,BBC,https://example.com,,24,UK,publicly funded,false,en,false,false,"
        "license_held,licensed_database,LIC,rss,2026-10-01,true,false,,live,\n",
        encoding="utf-8",
    )
    export = tmp_path / "var/output/quotes/quotes-2026-11-26.jsonl"
    export.parent.mkdir(parents=True)
    export.write_text(
        json.dumps({"source_id": "bbc", "source_tier": 3})
        + "\n"
        + json.dumps({"source_id": "unknown", "source_tier": 9})
        + "\n",
        encoding="utf-8",
    )
    assert script.retier_exports(tmp_path / "var/output", csv_path) == 1
    records = [json.loads(line) for line in export.read_text(encoding="utf-8").splitlines()]
    assert records[0]["source_tier"] == 1
    assert records[1]["source_tier"] == 9


def test_retier_dry_run_reports_without_modifying(script: ModuleType, tmp_path: Path) -> None:
    csv_path = tmp_path / "sources.csv"
    csv_path.write_text(
        "source_id,tier,source_name,homepage_url,feed_url,cadence_hours,country_region,"
        "source_type,claim_only,language,requires_translation,paywalled,rights_status,"
        "access_mode,license_reference,discovery_method,archive_start_date,enabled,tier_block,"
        "blocker_reason,availability_status,notes\n"
        "bbc,1,BBC,https://example.com,,24,UK,publicly funded,false,en,false,false,"
        "license_held,licensed_database,LIC,rss,2026-10-01,true,false,,live,\n",
        encoding="utf-8",
    )
    export = tmp_path / "var/output/quotes/quotes-2026-11-26.jsonl"
    export.parent.mkdir(parents=True)
    original = json.dumps({"source_id": "bbc", "source_tier": 3}) + "\n"
    export.write_text(original, encoding="utf-8")

    assert script.retier_exports(tmp_path / "var/output", csv_path, dry_run=True) == 1
    assert export.read_text(encoding="utf-8") == original
