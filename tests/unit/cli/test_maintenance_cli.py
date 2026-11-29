"""Maintenance CLI — review queue, retention plan and restore drill (offline)."""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from conftest import settings_for
from media_quotes.cli.common import exit_code_for
from media_quotes.cli.maintenance import (
    _do_restore_drill,
    _do_retention,
    _do_reverify,
    _do_review,
)
from media_quotes.config import Settings
from media_quotes.exceptions import ConfigError
from media_quotes.risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag


def test_malformed_review_flag_is_not_silently_dropped(tmp_path: Path) -> None:
    from media_quotes.cli.common import load_review_flags

    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    (settings.audit_dir / "review-queue.json").write_text(
        json.dumps({"flags": [{"not_a_flag": True}]}), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        load_review_flags(settings)


def test_queue_lock_lives_in_common_and_is_re_exported(tmp_path: Path) -> None:
    from media_quotes.cli import common
    from media_quotes.cli.maintenance import _queue_lock as maintenance_lock

    assert maintenance_lock is common._queue_lock


def test_concurrent_review_decisions_are_not_lost(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    queue_file = settings.audit_dir / "review-queue.json"
    queue_file.write_text(
        json.dumps({"flags": [_flag_payload("Q-A"), _flag_payload("Q-B")]}), encoding="utf-8"
    )
    errors: list[Exception] = []

    def decide(quote_id: str) -> None:
        try:
            _do_review(settings, action="decide", quote_id=quote_id)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=decide, args=(quote_id,)) for quote_id in ("Q-A", "Q-B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not any(thread.is_alive() for thread in threads)
    assert not errors
    payload = json.loads(queue_file.read_text(encoding="utf-8"))
    assert {flag["evidence"]["old_quote_id"]: flag["state"] for flag in payload["flags"]} == {
        "Q-A": "confirmed",
        "Q-B": "confirmed",
    }
    assert not queue_file.with_name(".review-queue.json.lock").exists()


def test_queue_lock_is_released(tmp_path: Path) -> None:
    from media_quotes.cli.maintenance import _queue_lock

    path = tmp_path / "review-queue.json"
    lock = path.with_name(".review-queue.json.lock")
    with _queue_lock(path):
        assert lock.is_file()
    assert not lock.exists()


def test_queue_lock_reclaims_stale_lock(tmp_path: Path) -> None:
    from media_quotes.cli.maintenance import _queue_lock

    path = tmp_path / "review-queue.json"
    lock = path.with_name(".review-queue.json.lock")
    lock.write_text("old\n", encoding="utf-8")
    stale_time = time.time() - 120.0
    os.utime(lock, (stale_time, stale_time))
    with _queue_lock(path):
        assert lock.is_file()
    assert not lock.exists()


def test_exit_code_contract() -> None:
    assert exit_code_for() == 0
    assert exit_code_for(ok=False) == 1
    assert exit_code_for(gaps=["x"]) == 2
    assert exit_code_for(config_error=True) == 3


def test_review_queue_list_and_decide(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    evidence = ObsolescenceEvidence(
        old_quote_id="Q-20261118-0001",
        old_content_hash="a" * 64,
        newer_article_id="art-2",
        newer_content_hash="b" * 64,
        newer_is_first_hand=True,
        newer_rights_cleared=True,
        superseding_span="new facts",
        decision_id="dec-1",
        rationale="updated by primary source",
    )
    flag = ObsolescenceFlag(evidence=evidence, confidence=0.95, state="pending")
    queue_file = settings.audit_dir / "review-queue.json"
    queue_file.write_text(json.dumps({"flags": [flag.model_dump(mode="json")]}), encoding="utf-8")

    assert _do_review(settings, action="list") == 0
    assert _do_review(settings, action="decide", quote_id="Q-20261118-0001") == 0
    payload = json.loads(queue_file.read_text(encoding="utf-8"))
    assert payload["flags"][0]["state"] == "confirmed"


def test_review_queue_missing_or_unknown_quote(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ConfigError, match="--quote-id is required"):
        _do_review(settings, action="decide", quote_id=None)
    assert _do_review(settings, action="decide", quote_id="Q-NONEXISTENT") == 1


def test_review_unknown_action(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        _do_review(settings_for(tmp_path), action="unknown")


def _flag_payload(quote_id: str, state: str = "pending") -> dict[str, object]:
    return {
        "evidence": {
            "old_quote_id": quote_id,
            "old_content_hash": "a" * 64,
            "newer_article_id": "art-2",
            "newer_content_hash": "b" * 64,
            "newer_is_first_hand": True,
            "newer_rights_cleared": True,
            "superseding_span": "Updated ceasefire statement.",
            "decision_id": "dec-1",
            "rationale": "Superseded by newer official statement.",
        },
        "confidence": 0.92,
        "state": state,
        "raised_at": "2026-11-19T09:00:00Z",
    }


def test_fixture_and_live_review_queues_coexist(tmp_path: Path) -> None:
    from media_quotes.cli.common import load_review_flags

    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    fixture_path = settings.audit_dir / "review-queue.json"
    live_path = settings.audit_dir / "review-queue-live_feed.json"
    manual_path = settings.audit_dir / "review-queue-manual_sample.json"
    shared_fixture = {"flags": [_flag_payload("Q-SHARED")]}
    shared_live = {"flags": [_flag_payload("Q-SHARED")]}
    fixture_path.write_text(json.dumps(shared_fixture), encoding="utf-8")
    live_path.write_text(json.dumps(shared_live), encoding="utf-8")

    # The same quote ID in two provenance queues must not be merged into one loader.
    assert [f.evidence.old_quote_id for f in load_review_flags(settings)] == ["Q-SHARED"]
    assert [f.evidence.old_quote_id for f in load_review_flags(settings, "live_feed")] == [
        "Q-SHARED"
    ]

    assert _do_review(settings, action="decide", quote_id="Q-SHARED", provenance="live_feed") == 0
    assert json.loads(live_path.read_text(encoding="utf-8"))["flags"][0]["state"] == "confirmed"
    assert json.loads(fixture_path.read_text(encoding="utf-8")) == shared_fixture

    assert (
        _do_review(settings, action="seed", quote_id="Q-MANUAL-SEED", provenance="manual_sample")
        == 0
    )
    assert manual_path.is_file()
    seeded = json.loads(manual_path.read_text(encoding="utf-8"))["flags"]
    assert seeded[0]["evidence"]["old_quote_id"] == "Q-MANUAL-SEED"
    assert json.loads(fixture_path.read_text(encoding="utf-8")) == shared_fixture
    assert json.loads(live_path.read_text(encoding="utf-8"))["flags"][0]["state"] == "confirmed"


def test_review_cli_provenance_option_reaches_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.cli.app import main

    settings = settings_for(tmp_path)
    calls: list[dict[str, object]] = []

    def spy(_settings: Settings, **kwargs: object) -> int:
        calls.append(kwargs)
        return 0

    monkeypatch.setattr("media_quotes.cli.maintenance._do_review", spy)
    monkeypatch.setattr("media_quotes.cli.app.get_settings", lambda: settings)

    assert main(["review", "--action", "list", "--provenance", "live_feed"]) == 0
    assert main(["review", "--action", "list"]) == 0
    assert calls[0]["provenance"] == "live_feed"
    assert calls[1]["provenance"] == "fixture"

    with pytest.raises(SystemExit):
        main(["review", "--provenance", "not-a-provenance"])


def _retention_report(out: str) -> dict[str, Any]:
    lines = out.splitlines()
    start = next(i for i, line in enumerate(lines) if line == "{")
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
    return json.loads("\n".join(lines[start : end + 1]))


def test_retention_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _do_retention(settings_for(tmp_path), dry_run=True) == 0
    out = capsys.readouterr().out
    report = _retention_report(out)
    assert report["partitions_to_detach"] == []
    assert report["partitions_hot"] == []
    assert "no detach plan is fabricated" in out


def test_retention_live_attempt(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _do_retention(settings_for(tmp_path), dry_run=False) == 0
    out = capsys.readouterr().out
    report = _retention_report(out)
    assert report["partitions_to_detach"] == []
    assert "no detach plan is fabricated" in out
    assert "Live retention job is not available" in out


def test_retention_dry_run_never_opens_db(tmp_path: Path, monkeypatch) -> None:
    def forbid_db(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("dry-run must not open a DB session")

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", forbid_db)
    monkeypatch.setattr("media_quotes.db.repository.observed_audit_months", forbid_db)
    settings = settings_for(tmp_path).model_copy(update={"persist_to_postgres": True})
    assert _do_retention(settings, dry_run=True) == 0


def test_retention_live_uses_physical_partitions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    @contextmanager
    def fake_session_context(_settings: Settings):  # type: ignore[no-untyped-def]
        yield object()

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_session_context)
    monkeypatch.setattr(
        "media_quotes.db.repository.audit_partition_health",
        lambda _session: {
            "partition_months": [date(2026, 10, 1), date(2026, 11, 1)],
            "default_partition_rows": 0,
            "default_partition_months": [],
        },
    )
    monkeypatch.setattr(
        "media_quotes.db.repository.measure_longest_transaction_seconds", lambda _s: 0.0
    )
    monkeypatch.setattr("media_quotes.db.repository.measure_index_bloat_ratio", lambda _s: 0.10)
    settings = settings_for(tmp_path).model_copy(
        update={"persist_to_postgres": True, "report_date": date(2026, 11, 19)}
    )
    assert _do_retention(settings, dry_run=False) == 0
    out = capsys.readouterr().out
    report = _retention_report(out)
    assert report["partitions_to_detach"] == ["audit_events_2026_10"]
    assert report["partitions_hot"] == ["audit_events_2026_11"]
    assert report["partition_months_observed"] is True
    assert report["index_bloat_ratio"] == 0.10


def test_restore_drill_needs_two_exports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _do_restore_drill(settings_for(tmp_path)) == 1
    assert "--reference" in capsys.readouterr().out


def test_restore_drill_rejects_fallback_to_the_reference_itself(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    fixtures_dir = settings.export_dir / "fixtures"
    fixtures_dir.mkdir(parents=True)
    reference = fixtures_dir / "quotes-2026-11-18.jsonl"
    reference.write_text("", encoding="utf-8")

    assert _do_restore_drill(settings, reference=reference) == 1
    assert "missing export" in capsys.readouterr().out


def test_restore_drill_with_two_files_and_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path)
    fixtures_dir = settings.export_dir / "fixtures"
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    file1 = fixtures_dir / "quotes-2026-11-19.jsonl"
    file2 = fixtures_dir / "quotes-2026-11-18.jsonl"
    row = {
        "quote_id": "Q-20261118-0001",
        "quote_text_original": "Valid quote text here.",
        "quote_html": "",
        "quote_text_en": "",
        "source_id": "reuters",
        "source_name": "Reuters",
        "publication_name": "Reuters fixture",
        "source_tier": 1,
        "source_country_region": "Global",
        "source_type": "independent",
        "rights_status": "blocked",
        "access_mode": "scraped_prohibited",
        "license_reference": "",
        "discovery_method": "sitemap",
        "claim_only": False,
        "original_reporting_flag": "first-hand",
        "source_language": "en",
        "publication_date": "2026-11-18",
        "article_name": "Test article",
        "article_author": "Reporter",
        "article_url": "https://example.com/test",
        "extraction_date": "2026-11-18T12:00:00Z",
        "section_id": "war_intensity",
        "is_obsolete": False,
        "obsolete_reason": "",
        "content_hash": "a" * 64,
        "verification": {
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "nfc_exact_span_v1",
            "verified_at": "2026-11-18T12:00:00Z",
        },
        "notes": "",
    }
    data = json.dumps(row) + "\n"
    file1.write_text(data, encoding="utf-8")
    file2.write_text(data, encoding="utf-8")

    assert _do_restore_drill(settings) == 0
    assert "PASS" in capsys.readouterr().out

    assert _do_restore_drill(settings, reference=file2) == 0
    assert "PASS" in capsys.readouterr().out


def test_restore_drill_uses_topic_export_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path)
    topic_dir = settings.export_dir / "fixtures" / "ai-policy"
    topic_dir.mkdir(parents=True, exist_ok=True)
    current = topic_dir / "quotes-2026-11-19.jsonl"
    reference = topic_dir / "quotes-2026-11-18.jsonl"
    current.write_text("", encoding="utf-8")
    reference.write_text("", encoding="utf-8")

    assert _do_restore_drill(settings, reference=reference, topic_id="ai-policy") == 0
    assert str(current) in capsys.readouterr().out


def test_restore_drill_from_db_requires_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _do_restore_drill(settings_for(tmp_path), from_db=True) == 1
    assert "--reference" in capsys.readouterr().out


@pytest.mark.parametrize("changed", [False, True])
def test_restore_drill_from_db_compares_reference_records_only(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    changed: bool,
) -> None:
    from contextlib import nullcontext

    from media_quotes.cli.run import _collect
    from media_quotes.db import repository
    from media_quotes.processing.export import write_jsonl

    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    records = _collect(settings, run_id="r", report_date=date(2026, 11, 19))[0]
    assert records
    reference = tmp_path / "reference.jsonl"
    write_jsonl(records, reference)
    restored = [*records, records[0].model_copy(update={"quote_id": "Q-20261119-9999"})]
    if changed:
        restored[0] = restored[0].model_copy(update={"content_hash": "0" * 64})

    monkeypatch.setattr(repository, "read_export_records", lambda *args, **kwargs: restored)
    monkeypatch.setattr(
        "media_quotes.pipeline.default_session_context", lambda _settings: nullcontext(object())
    )

    assert _do_restore_drill(settings, reference=reference, from_db=True) == (1 if changed else 0)
    output = capsys.readouterr().out
    assert "Postgres" in output
    assert ("FAIL" if changed else "PASS") in output


def _reverify_summary(out: str) -> dict[str, Any]:
    lines = out.splitlines()
    start = next(i for i, line in enumerate(lines) if line == "{")
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
    return json.loads("\n".join(lines[start : end + 1]))


def test_reverify_empty_tree_prints_summary_and_succeeds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path)
    assert _do_reverify(settings, execute=False) == 0
    summary = _reverify_summary(capsys.readouterr().out)
    assert summary["files_scanned"] == 0
    assert summary["status"] == "planned"
    assert summary["execute"] is False


def test_reverify_runs_under_advisory_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.cli import maintenance as maint
    from media_quotes.processing import reverify as rv

    settings = settings_for(tmp_path)
    seen: list[str] = []

    @contextmanager
    def _lock(_settings: Settings) -> Any:
        seen.append("lock")
        yield

    class _Result:
        ok = True

        def as_dict(self) -> dict[str, Any]:
            return {"status": "planned"}

    def _reverify(_settings: Settings, *, execute: bool) -> _Result:
        seen.append("reverify")
        return _Result()

    monkeypatch.setattr(maint, "advisory_lock", _lock)
    monkeypatch.setattr(rv, "reverify", _reverify)

    assert _do_reverify(settings, execute=True) == 0
    assert seen == ["lock", "reverify"]


def test_reverify_quarantine_returns_failure_in_both_modes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.models import ExportQuoteRecord, VerificationRecord
    from media_quotes.processing import reverify as rv

    settings = settings_for(tmp_path)
    record = ExportQuoteRecord(
        quote_id="Q-20261123-0001",
        quote_text_original="Air defence deliveries will accelerate this winter.",
        source_id="guardian",
        source_name="The Guardian",
        source_tier=2,
        source_country_region="United Kingdom",
        source_type="independent",
        rights_status="license_held",
        access_mode="public_rss_permitted",
        discovery_method="rss",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date=date(2026, 11, 23),
        article_name="Article",
        article_author="Jane Doe",
        article_url="https://example.invalid/article",
        extraction_date=datetime.fromisoformat("2026-11-23T10:00:00Z"),
        section_id="war_intensity",
        is_obsolete=False,
        content_hash="a" * 64,
        provenance="live_feed",
        verification=VerificationRecord(
            verbatim_match=True,
            metadata_verified=True,
            method="nfc_exact_span_v1",
            verified_at=datetime.fromisoformat("2026-11-23T10:00:00Z"),
        ),
    )
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record.model_dump(mode="json")) + "\n", encoding="utf-8")
    monkeypatch.setattr(rv, "_load_registry", lambda _settings: [])
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", lambda *a, **kw: None)

    assert _do_reverify(settings, execute=False) == 1
    planned = _reverify_summary(capsys.readouterr().out)
    assert planned["quarantined"] == 1
    assert planned["status"] == "planned" and planned["backups"] == []

    assert _do_reverify(settings, execute=True) == 1
    applied = _reverify_summary(capsys.readouterr().out)
    assert applied["status"] == "executed"
    assert applied["backups"] and applied["quarantine_files"]
    assert applied["digests"] and applied["context_packs"]


def _tombstones_file(tmp_path: Path) -> Path:
    path = tmp_path / "tombstones.json"
    path.write_text("[]", encoding="utf-8")
    return path


def test_blob_prune_pinned_today_reaches_prune_blobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.cli import maintenance
    from media_quotes.governance import blob_prune

    seen: list[date] = []
    monkeypatch.setattr(blob_prune, "load_tombstones", lambda _path: frozenset())

    def fake_prune(
        _settings: Settings,
        *,
        today: date,
        tombstones: frozenset[str],
        dry_run: bool,
        referenced: frozenset[str],
    ) -> dict[str, Any]:
        seen.append(today)
        return {"dry_run": dry_run, "today": today.isoformat()}

    monkeypatch.setattr(blob_prune, "prune_blobs", fake_prune)
    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    tombstones = _tombstones_file(tmp_path)

    assert (
        maintenance._do_blob_prune(
            settings, tombstones_path=tombstones, execute=False, today=date(2026, 10, 1)
        )
        == 0
    )
    assert seen == [date(2026, 10, 1)]

    assert maintenance._do_blob_prune(settings, tombstones_path=tombstones, execute=False) == 0
    assert seen == [date(2026, 10, 1), date(2026, 11, 19)]


def test_blob_prune_lock_is_noop_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.cli import maintenance
    from media_quotes.governance import blob_prune

    def forbid(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("no psycopg connection may be opened")

    monkeypatch.setattr("psycopg.connect", forbid)
    monkeypatch.setattr(blob_prune, "load_tombstones", lambda _path: frozenset())
    monkeypatch.setattr(blob_prune, "prune_blobs", lambda *_a, **_kw: {})

    assert (
        maintenance._do_blob_prune(
            settings_for(tmp_path), tombstones_path=_tombstones_file(tmp_path), execute=False
        )
        == 0
    )
