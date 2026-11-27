"""Contract tests for the legacy provenance retag helper."""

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
    path = ROOT / "scripts" / "migrations" / "retag_provenance.py"
    spec = importlib.util.spec_from_file_location("retag_provenance_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_retag_jsonl_and_review_queue(script: ModuleType, tmp_path: Path) -> None:
    export = tmp_path / "quotes/quotes-2026-11-26.jsonl"
    export.parent.mkdir(parents=True)
    export.write_text(
        json.dumps({"source_id": "bbc", "provenance": "live_bing"}) + "\n", encoding="utf-8"
    )
    queue = tmp_path / "audit/review-queue-live_bing.json"
    queue.parent.mkdir()
    queue.write_text(
        json.dumps({"flags": [{"quote_id": "Q-1", "provenance": "live_bing"}]}), encoding="utf-8"
    )

    assert script.retag_artifacts(tmp_path) == 3
    assert json.loads(export.read_text(encoding="utf-8").strip())["provenance"] == "live_feed"
    assert not queue.exists()
    renamed = tmp_path / "audit/review-queue-live_feed.json"
    assert json.loads(renamed.read_text(encoding="utf-8"))["flags"][0]["provenance"] == "live_feed"


def test_retag_merges_real_shaped_flags_without_losing_them(
    script: ModuleType, tmp_path: Path
) -> None:
    audit = tmp_path / "audit"
    audit.mkdir()
    legacy = audit / "review-queue-live_bing.json"
    current = audit / "review-queue-live_feed.json"

    def flag(quote_id: str, provenance: str) -> dict[str, object]:
        return {
            "evidence": {"old_quote_id": quote_id},
            "provenance": provenance,
            "state": "pending",
        }

    legacy.write_text(
        json.dumps({"flags": [flag("Q-1", "live_bing"), flag("Q-2", "live_bing")]}),
        encoding="utf-8",
    )
    current.write_text(json.dumps({"flags": [flag("Q-2", "live_feed")]}), encoding="utf-8")

    script.retag_artifacts(tmp_path)

    merged = json.loads(current.read_text(encoding="utf-8"))["flags"]
    assert {item["evidence"]["old_quote_id"] for item in merged} == {"Q-1", "Q-2"}
    assert len(merged) == 2
    assert all(item["provenance"] == "live_feed" for item in merged)
    assert not legacy.exists()


def test_retag_dry_run_reports_without_modifying(script: ModuleType, tmp_path: Path) -> None:
    export = tmp_path / "quotes/quotes-2026-11-26.jsonl"
    export.parent.mkdir(parents=True)
    original = json.dumps({"source_id": "bbc", "provenance": "live_bing"}) + "\n"
    export.write_text(original, encoding="utf-8")
    queue = tmp_path / "audit/review-queue-live_bing.json"
    queue.parent.mkdir()
    original_queue = json.dumps({"flags": [{"quote_id": "Q-1", "provenance": "live_bing"}]})
    queue.write_text(original_queue, encoding="utf-8")

    assert script.retag_artifacts(tmp_path, dry_run=True) == 3
    assert export.read_text(encoding="utf-8") == original
    assert queue.read_text(encoding="utf-8") == original_queue
    assert not (tmp_path / "audit/review-queue-live_feed.json").exists()
