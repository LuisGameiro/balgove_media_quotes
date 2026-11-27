"""Evaluator pack assembly stays live-only, auditable, and secret-free."""

from __future__ import annotations

import csv
import hashlib
import json
from datetime import date
from pathlib import Path

import pytest
from scripts.package_evaluator import build_pack

from media_quotes.models import ExportQuoteRecord
from media_quotes.processing.export import quote_record

START = date(2026, 10, 1)
END = date(2026, 11, 26)


def _record(*, provenance: str = "live_feed") -> ExportQuoteRecord:
    return quote_record(
        quote_id="Q-20261126-0001",
        quote_text_original="A verbatim quote from the source article.",
        source_id="bbc",
        source_name="BBC News",
        source_tier=1,
        source_country_region="UK",
        source_type="publicly funded",
        rights_status="license_held",
        access_mode="licensed_database",
        discovery_method="rss",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date="2026-11-26",
        article_name="Ukraine briefing",
        article_url="https://www.bbc.co.uk/news/articles/example",
        extraction_date="2026-11-26T12:00:00Z",
        section_id="international_support",
        is_obsolete=False,
        content_hash="0" * 64,
        verification={
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "nfc_exact_span_v1",
            "verified_at": "2026-11-26T12:00:00Z",
        },
        provenance=provenance,  # type: ignore[arg-type]
    )


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "migrations").mkdir()
    (root / "var/output/digests").mkdir(parents=True)
    (root / "var/output/audit").mkdir()
    (root / "var/output/logs").mkdir()
    (root / "docs/Test_News.md").write_text("# Test\n", encoding="utf-8")
    (root / "docs/01-requirements.md").write_text("# Requirements\n", encoding="utf-8")
    (root / "data/quotes.schema.json").write_text("{}", encoding="utf-8")
    (root / "migrations/schema.sql").write_text("SELECT 1;\n", encoding="utf-8")
    (root / "var/output/digests/2026-11-26.md").write_text(
        "# Digest\n\nSTAND-IN INFERENCE\n", encoding="utf-8"
    )
    (root / "var/output/audit/audit-2026-11-26.json").write_text(
        json.dumps({"artifacts": {"logs": "var/output/logs/run-example.jsonl"}}),
        encoding="utf-8",
    )
    (root / "var/output/audit/audit-2026-11-26.md").write_text("# Audit\n", encoding="utf-8")
    (root / "var/output/logs/run-example.jsonl").write_text(
        '{"event":"verified"}\n', encoding="utf-8"
    )
    return root


def test_build_pack_writes_valid_exports_and_hashes(tmp_path: Path) -> None:
    root = _root(tmp_path)
    output = root / "var/output/evaluator-pack"

    manifest = build_pack(root, output, [_record()], start=START, end=END)

    jsonl = output / "data/quotes-2026-10-01_2026-11-26.jsonl"
    payload = json.loads(jsonl.read_text(encoding="utf-8"))
    assert payload["quote_id"] == "Q-20261126-0001"
    assert payload["provenance"] == "live_feed"

    with (output / "data/quotes-2026-10-01_2026-11-26.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["verbatim_match"] == "True"

    assert manifest["quote_count"] == 1
    assert manifest["quality_signals"]["digest_uses_standin_inference"] is True
    relative = "data/quotes-2026-10-01_2026-11-26.jsonl"
    assert manifest["files"][relative]["sha256"] == hashlib.sha256(jsonl.read_bytes()).hexdigest()
    assert "Q-20261126-0001" in (output / "reports/traceability-example.md").read_text(
        encoding="utf-8"
    )
    assert Path(manifest["zip"]["path"]).is_file()
    assert not (output / ".env").exists()
    assert not (output / "private").exists()


def test_build_pack_rejects_fixture_records(tmp_path: Path) -> None:
    root = _root(tmp_path)

    with pytest.raises(ValueError, match="live_feed records only"):
        build_pack(
            root,
            root / "var/output/evaluator-pack",
            [_record(provenance="fixture")],
            start=START,
            end=END,
        )


def test_build_pack_requires_latest_digest(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "var/output/digests/2026-11-26.md").unlink()

    with pytest.raises(FileNotFoundError, match="required evaluator artifact"):
        build_pack(
            root,
            root / "var/output/evaluator-pack",
            [_record()],
            start=START,
            end=END,
        )
