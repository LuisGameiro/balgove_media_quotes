"""Stored-evidence reverification of derived exports (planning, execution, conservation)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from conftest import settings_for
from media_quotes.cli.common import _digest_path
from media_quotes.models import ExportQuoteRecord, VerificationRecord
from media_quotes.processing import reverify as rv
from media_quotes.processing.export import read_jsonl
from media_quotes.registry import SourceRegistryRow

REPORT_DATE = date(2026, 11, 23)
QUOTE_A = "Air defence deliveries will accelerate this winter."
QUOTE_B = "Negotiations will resume in Geneva next month."


def _source_row() -> SourceRegistryRow:
    return SourceRegistryRow.model_validate(
        {
            "source_id": "guardian",
            "source_name": "The Guardian",
            "homepage_url": "https://www.theguardian.com",
            "tier": 2,
            "cadence_hours": 24,
            "country_region": "United Kingdom",
            "source_type": "independent",
            "claim_only": False,
            "language": "en",
            "requires_translation": False,
            "paywalled": None,
            "rights_status": "license_held",
            "access_mode": "public_rss_permitted",
            "license_reference": "guardian-license",
            "discovery_method": "rss",
            "archive_start_date": "2026-01-01",
            "enabled": True,
        }
    )


def _record(
    quote_id: str,
    quote_text: str = QUOTE_A,
    *,
    speaker: str = "",
    resolved: bool = False,
    article_author: str = "Jane Doe",
    publication_date: date = REPORT_DATE,
    provenance: str = "live_feed",
    claim_only: bool = False,
) -> ExportQuoteRecord:
    return ExportQuoteRecord(
        quote_id=quote_id,
        quote_text_original=quote_text,
        source_id="guardian",
        source_name="The Guardian",
        source_tier=2,
        source_country_region="United Kingdom",
        source_type="independent",
        rights_status="license_held",
        access_mode="public_rss_permitted",
        license_reference="guardian-license",
        discovery_method="rss",
        claim_only=claim_only,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date=publication_date,
        article_name="Ukraine air defence update",
        article_author=article_author,
        article_url=f"https://www.theguardian.com/world/{publication_date.isoformat()}/{quote_id}",
        extraction_date=datetime(2026, 11, 23, 10, 0, 0),
        section_id="war_intensity",
        is_obsolete=False,
        content_hash="a" * 64,
        speaker=speaker,
        speaker_resolved=resolved,
        provenance=provenance,  # type: ignore[arg-type]
        verification=VerificationRecord(
            verbatim_match=True,
            metadata_verified=True,
            method="nfc_exact_span_v1",
            verified_at=datetime(2026, 11, 23, 10, 0, 0),
        ),
    )


def _article(quote_text: str, *, byline: str = "Jane Doe") -> tuple[str, int, int]:
    prefix = f"{byline} reported that "
    text = prefix + quote_text + " on Tuesday."
    start = len(prefix)
    return text, start, start + len(quote_text)


def _write(path: Path, records: list[ExportQuoteRecord], *raw_lines: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r.model_dump(mode="json"), ensure_ascii=False) for r in records]
    lines.extend(raw_lines)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _install_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rv, "_load_registry", lambda _settings: [_source_row()])


def _install_pg_evidence(
    monkeypatch: pytest.MonkeyPatch, mapping: dict[str, tuple[str, int, int]]
) -> None:
    monkeypatch.setattr(
        rv,
        "_postgres_evidence",
        lambda _settings, quote_id, *_args, **_kwargs: mapping.get(quote_id),
    )
    monkeypatch.setattr(
        rv,
        "_postgres_evidence_batch",
        lambda _settings, quote_ids, _session: {
            quote_id: mapping.get(quote_id) for quote_id in quote_ids
        },
    )


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# --- window / verification decisions -------------------------------------------------


def test_old_dated_file_uses_its_own_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path, report_date=REPORT_DATE)
    old_date = date(2026, 9, 1)
    record = _record("Q-20260901-0001", publication_date=old_date)
    path = settings.export_dir / "quotes-2026-09-01.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})

    result = rv.reverify(settings)

    assert result.status == "planned"
    assert result.kept == 1 and result.quarantined == 0 and result.ok
    assert result.files_scanned == 1


def test_ghost_speaker_repaired_unattributable_quote_quarantined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    ghost = _record("Q-20261123-0001", QUOTE_A, speaker="Ghost Name", resolved=False)
    ghost_text, ghost_start, ghost_end = _article(QUOTE_A)
    unattributable = _record("Q-20261123-0002", QUOTE_B)
    stray_text, stray_start, stray_end = _article(QUOTE_B, byline="Nobody Here")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [ghost, unattributable])
    _install_registry(monkeypatch)
    _install_pg_evidence(
        monkeypatch,
        {
            ghost.quote_id: (ghost_text, ghost_start, ghost_end),
            unattributable.quote_id: (stray_text, stray_start, stray_end),
        },
    )

    result = rv.reverify(settings)

    assert result.kept == 1 and result.quarantined == 1
    assert result.repaired == 1 and result.ok is False
    plan = rv._build_plans(settings)[0][0]
    assert plan.kept[0].speaker == "" and plan.kept[0].speaker_resolved is False
    assert plan.kept[0].verification.method == "reverify_v1"
    assert "attribution_present" in plan.quarantined[0].reason
    assert result.schema_invalid == 0


def test_stored_text_speaker_recovery_repairs_legacy_blank_speaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001", article_author="Page Byline")
    text = f'"{QUOTE_A}" Jane Doe said.'
    start = text.index(QUOTE_A)
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, start + len(QUOTE_A))})

    result = rv.reverify(settings)

    assert result.kept == 1 and result.quarantined == 0 and result.ok
    kept = rv._build_plans(settings)[0][0].kept[0]
    assert kept.speaker == "Jane Doe"
    assert kept.speaker_resolved is True


def test_missing_evidence_quarantines_without_refetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    monkeypatch.setattr(rv, "_blob_evidence", lambda _settings, _record, *_args, **_kwargs: None)
    network = MagicMock(side_effect=AssertionError("no refetch allowed"))
    monkeypatch.setattr(rv, "get_driver", network)

    result = rv.reverify(settings)

    assert result.kept == 0 and result.quarantined == 1
    assert result.evidence_missing == 1 and result.ok is False
    network.assert_not_called()


def test_postgres_evidence_uses_query_and_recovers_stale_offsets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=True)
    record = _record("Q-20261123-0001")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    text, _start, end = _article(QUOTE_A)
    statements: list[str] = []

    class _Session:
        def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
            statements.append(str(statement))
            return SimpleNamespace(all=lambda: [(record.quote_id, text, 0, end - 1)])

    @contextmanager
    def _context(_settings: Any) -> Any:
        yield _Session()

    monkeypatch.setattr(rv, "default_session_context", _context)
    monkeypatch.setattr(rv, "_blob_evidence", lambda _settings, _r, *_args, **_kwargs: None)

    result = rv.reverify(settings)

    assert result.kept == 1 and result.quarantined == 0
    assert len(statements) == 1
    assert "JOIN articles" in statements[0]
    assert "canonical_quote_id" in statements[0]


def test_postgres_evidence_reuses_one_session_across_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=True)
    first = _record("Q-20261123-0001")
    second = _record("Q-20261122-0002", publication_date=date(2026, 11, 22))
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [first])
    _write(settings.export_dir / "quotes-2026-11-22.jsonl", [second])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    statements: list[str] = []
    opened = 0

    class _Session:
        def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
            statements.append(str(statement))
            return SimpleNamespace(
                all=lambda: [
                    (first.quote_id, text, start, end),
                    (second.quote_id, text, start, end),
                ]
            )

    @contextmanager
    def _context(_settings: Any) -> Any:
        nonlocal opened
        opened += 1
        yield _Session()

    monkeypatch.setattr(rv, "default_session_context", _context)

    result = rv.reverify(settings)

    assert result.kept == 2 and result.quarantined == 0
    assert opened == 1
    assert len(statements) == 1


def test_blob_fallback_folds_punctuation_and_tries_each_occurrence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    quote = 'Air defence systems will arrive "in waves" this winter.'
    record = _record("Q-20261123-0001", quote, speaker="Ghost Name")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    folded = "\u201cin waves\u201d"  # smart quotes fold back to the straight quote
    first = "An unnamed source said " + quote.replace('"in waves"', folded) + "  today."
    second = "Jane Doe said: " + quote + " yesterday."
    text = first + " " + ("filler words here. " * 30) + second
    folder = settings.blob_dir / record.source_id
    folder.mkdir(parents=True)
    stem = "b" * 64
    (folder / f"{stem}.meta").write_text(
        json.dumps({"article_url": record.article_url}), encoding="utf-8"
    )
    (folder / f"{stem}.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(rv, "parse_newspaper_html", lambda _raw, source_url: {"article_text": text})
    assert len(rv._occurrences(text, quote)) == 2

    result = rv.reverify(settings)

    assert result.kept == 1 and result.quarantined == 0
    kept = rv._build_plans(settings)[0][0].kept[0]
    assert kept.speaker == "" and kept.speaker_resolved is False
    assert kept.verification.method == "reverify_v1"


def test_blob_fallback_composes_decomposed_unicode_and_keeps_raw_span() -> None:
    quote = "The café reopened."
    text = f"Prefix {quote} suffix"
    decomposed = text.replace("é", "e\u0301")

    assert rv._occurrences(decomposed, quote) == [(len("Prefix "), len("Prefix ") + len(quote) + 1)]


# --- conservation / dry-run / execute -------------------------------------------------


def test_schema_invalid_lines_are_preserved_and_conservation_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    valid = _record("Q-20261123-0001", QUOTE_A)
    fixture = _record("Q-20261123-0002", QUOTE_B, provenance="fixture")
    malformed = "{ this is not json"
    invalid = '{"quote_id": "Q-20261123-0003", "unexpected": true}'
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [valid, fixture], malformed, invalid)
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {valid.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())

    result = rv.reverify(settings)
    assert result.kept == 1
    assert result.quarantined == 2 and result.schema_invalid == 2
    assert result.skipped_fixture == 1 and result.ok is False
    assert result.kept + result.quarantined + result.skipped_fixture == 4

    executed = rv.reverify(settings, execute=True)
    assert executed.status == "executed"
    quarantine_files = [Path(p) for p in executed.quarantine_files]
    assert len(quarantine_files) == 1
    raw_lines = quarantine_files[0].read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in raw_lines]
    assert {entry["reason"] for entry in entries} == {"schema_invalid"}
    assert {entry["raw"] for entry in entries} == {malformed, invalid}
    assert all(not p.name.startswith("quotes-") for p in quarantine_files)
    assert [item.quote_id for item in read_jsonl(path)] == [valid.quote_id, fixture.quote_id]


def test_fixtures_subtree_is_not_a_discovery_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    fixture_file = settings.export_dir / "fixtures" / "quotes-2026-11-23.jsonl"
    _write(fixture_file, [_record("Q-20261123-0009", provenance="fixture")])
    _install_registry(monkeypatch)

    result = rv.reverify(settings, execute=True)

    assert result.files_scanned == 0 and result.files_skipped == 1
    assert result.backups == [] and result.digests == []
    assert fixture_file.read_text(encoding="utf-8")  # untouched


def test_dry_run_leaves_tree_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    monkeypatch.setattr(rv, "_blob_evidence", lambda _s, _r, *_args, **_kwargs: None)
    before = _snapshot(settings.export_dir), _snapshot(settings.digest_dir)

    result = rv.reverify(settings)

    assert result.execute is False and result.quarantined == 1
    assert _snapshot(settings.export_dir) == before[0]
    assert _snapshot(settings.digest_dir) == before[1]
    assert result.backups == [] and result.quarantine_files == []
    assert result.graph == "skipped" and result.postgres == "skipped"


def test_execute_writes_backups_quarantine_and_regenerates_empty_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    monkeypatch.setattr(rv, "_blob_evidence", lambda _s, _r, *_args, **_kwargs: None)
    apply = MagicMock()
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", apply)

    result = rv.reverify(settings, execute=True)

    assert result.status == "executed" and result.failed_stage is None
    backup = Path(result.backups[0])
    assert not backup.name.endswith(".jsonl")
    assert not backup.exists()  # successful execute cleans up its backups
    assert list(settings.export_dir.rglob("quotes-*.jsonl")) == [path]
    assert path.read_text(encoding="utf-8") == ""
    quarantine = Path(result.quarantine_files[0])
    assert json.loads(quarantine.read_text(encoding="utf-8"))["reason"] == "evidence_missing"
    digest = Path(result.digests[0])
    assert digest == _digest_path(settings, REPORT_DATE, provenance="live_feed")
    assert "_No verified quotes in this window._" in digest.read_text(encoding="utf-8")
    context_path = settings.export_dir / "context-2026-11-23.json"
    assert context_path.exists()
    pack = json.loads(context_path.read_text(encoding="utf-8"))
    assert pack["manifest"]["quote_count"] == 0
    assert not list(settings.export_dir.rglob("*.tmp"))
    assert apply.call_count == 1


def test_empty_manual_sample_digest_keeps_its_provenance_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001", provenance="manual_sample")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    monkeypatch.setattr(rv, "_blob_evidence", lambda _s, _r, *_args, **_kwargs: None)
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())

    result = rv.reverify(settings, execute=True)

    assert result.status == "executed"
    assert Path(result.digests[0]) == _digest_path(
        settings,
        REPORT_DATE,
        provenance="manual_sample",  # type: ignore[arg-type]
    )


def test_context_pack_written_beside_topic_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "ai-policy" / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())

    result = rv.reverify(settings, execute=True)

    assert result.kept == 1 and result.quarantined == 0
    context_path = path.parent / "context-2026-11-23.json"
    assert str(context_path) in result.context_packs
    pack = json.loads(context_path.read_text(encoding="utf-8"))
    assert pack["manifest"]["quote_ids"] == [record.quote_id]


# --- storage / graph boundaries -------------------------------------------------------


def test_storage_and_graph_calls_receive_correct_ids_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(
        tmp_path,
        persist_to_postgres=True,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pw"),
    )
    kept_a = _record("Q-20261123-0001", QUOTE_A)
    lost_b = _record("Q-20261123-0002", QUOTE_B)
    first = settings.export_dir / "quotes-2026-11-23.jsonl"
    second = settings.export_dir / "quotes-2026-11-22.jsonl"
    _write(first, [kept_a])
    _write(second, [lost_b])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {kept_a.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "_blob_evidence", lambda _s, _r, *_args, **_kwargs: None)
    order: list[str] = []
    apply = MagicMock(side_effect=lambda *_args, **_kwargs: order.append("postgres"))
    deleted = MagicMock(side_effect=lambda *_args: order.append("delete") or 2)
    projected = MagicMock(
        side_effect=lambda *_args, **_kwargs: order.append("project") or SimpleNamespace(errors=[])
    )
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", apply)
    monkeypatch.setattr(rv, "delete_quote_ids_from_graph", deleted)
    monkeypatch.setattr(rv, "project_records_to_graph", projected)
    driver = MagicMock()
    monkeypatch.setattr(rv, "get_driver", MagicMock(return_value=driver))

    @contextmanager
    def _session(_driver: Any, _database: str) -> Any:
        yield object()

    monkeypatch.setattr(rv, "graph_session", _session)

    result = rv.reverify(settings, execute=True)

    assert result.status == "executed" and result.graph == "ok" and result.postgres == "ok", (
        result.failed_stage,
        result.error,
    )
    apply.assert_called_once()
    kwargs = apply.call_args.kwargs
    assert [r.quote_id for r in kwargs["repaired"]] == [kept_a.quote_id]
    assert kwargs["quarantined"] == {lost_b.quote_id: "evidence_missing"}
    assert kwargs["run_id"] == result.run_id
    assert deleted.call_args.args[1] == [lost_b.quote_id]
    assert projected.call_count == 2
    kept_call = next(call for call in projected.call_args_list if call.args[0])
    assert [r.quote_id for r in kept_call.args[0]] == [kept_a.quote_id]
    assert kept_call.kwargs["allow_fixtures"] is False
    assert kept_call.kwargs["report_date"] == REPORT_DATE
    assert kept_call.kwargs["run_id"] == result.run_id
    assert order == ["postgres", "delete", "project", "project"]
    assert driver.close.call_count == 2


def test_graph_is_skipped_when_sync_is_disabled_even_with_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(
        tmp_path,
        sync_to_neo4j=False,
        neo4j_password=SecretStr("leftover-production-password"),
    )
    driver = MagicMock()
    monkeypatch.setattr(rv, "get_driver", driver)

    assert rv._delete_graph(settings, []) is False
    assert rv._project_graph(settings, [], "run-1") is False
    driver.assert_not_called()


def test_graph_failure_reports_last_successful_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(
        tmp_path,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pw"),
    )
    record = _record("Q-20261123-0001")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())
    monkeypatch.setattr(rv, "get_driver", MagicMock(return_value=MagicMock()))

    @contextmanager
    def _session(_driver: Any, _database: str) -> Any:
        yield object()

    monkeypatch.setattr(rv, "graph_session", _session)
    monkeypatch.setattr(
        rv, "delete_quote_ids_from_graph", MagicMock(side_effect=RuntimeError("graph down"))
    )

    result = rv.reverify(settings, execute=True)

    assert result.status == "failed" and result.failed_stage == "graph_delete"
    assert result.last_successful_stage == "postgres"
    assert "graph down" in (result.error or "")
    assert result.ok is False
    assert result.backups and not result.digests
    assert (settings.export_dir / "quotes-2026-11-23.jsonl").is_file()


def test_postgres_failure_leaves_graph_untouched_and_converges_on_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(
        tmp_path,
        persist_to_postgres=True,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pw"),
    )
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    apply = MagicMock(side_effect=RuntimeError("postgres down"))
    deleted = MagicMock(return_value=1)
    projected = MagicMock(return_value=SimpleNamespace(errors=[]))
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", apply)
    monkeypatch.setattr(rv, "delete_quote_ids_from_graph", deleted)
    monkeypatch.setattr(rv, "project_records_to_graph", projected)
    monkeypatch.setattr(rv, "get_driver", MagicMock(return_value=MagicMock()))

    @contextmanager
    def _session(_driver: Any, _database: str) -> Any:
        yield object()

    monkeypatch.setattr(rv, "graph_session", _session)

    first = rv.reverify(settings, execute=True)
    assert first.status == "failed" and first.failed_stage == "postgres"
    assert first.last_successful_stage == "backup" and first.graph == "skipped"
    assert first.postgres == "skipped" and not first.digests
    assert deleted.call_count == 0 and projected.call_count == 0
    assert read_jsonl(path)[0].verification.method != "reverify_v1"

    apply.side_effect = None
    second = rv.reverify(settings, execute=True)
    assert second.status == "executed" and second.graph == "ok" and second.postgres == "ok"
    assert apply.call_count == 2 and deleted.call_count == 1
    assert projected.call_count == 1
    assert read_jsonl(path)[0].verification.method == "reverify_v1"


def test_graph_project_failure_happens_after_exports_and_derived_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(
        tmp_path,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pw"),
    )
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())
    monkeypatch.setattr(rv, "get_driver", MagicMock(return_value=MagicMock()))

    @contextmanager
    def _session(_driver: Any, _database: str) -> Any:
        yield object()

    monkeypatch.setattr(rv, "graph_session", _session)
    monkeypatch.setattr(rv, "delete_quote_ids_from_graph", MagicMock(return_value=1))
    monkeypatch.setattr(
        rv,
        "project_records_to_graph",
        MagicMock(side_effect=RuntimeError("projection down")),
    )

    result = rv.reverify(settings, execute=True)

    assert result.status == "failed" and result.failed_stage == "graph_project"
    assert result.last_successful_stage == "derived"
    assert result.digests and result.context_packs
    assert all(Path(backup).is_file() for backup in result.backups)
    assert read_jsonl(path)[0].verification.method != "reverify_v1"  # restored from backup


def test_kept_quote_is_not_quarantined_by_another_cumulative_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=True)
    record = _record("Q-20261123-0001")
    context = rv.ExportContext(
        settings.export_dir / "quotes-2026-11-23.jsonl",
        REPORT_DATE,
        "ukraine-war",
        "live_feed",
        None,
    )
    plans = [
        rv.FilePlan(context=context, kept=[record], repaired=[record], output=[record]),
        rv.FilePlan(
            context=context,
            quarantined=[rv.QuarantineEntry(record.quote_id, "window drift", "raw")],
        ),
    ]
    apply = MagicMock()
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", apply)

    rv._apply_postgres(settings, plans, "run-1")

    assert apply.call_args.kwargs["quarantined"] == {}
    assert [item.quote_id for item in apply.call_args.kwargs["repaired"]] == [record.quote_id]


def test_regenerated_digest_preserves_review_badge_and_live_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [record])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "apply_reverification_to_postgres", MagicMock())
    flag = SimpleNamespace(
        evidence=SimpleNamespace(old_quote_id=record.quote_id),
        state="pending",
        reviewed_at=None,
        may_hide_quote=lambda **_kwargs: False,
    )
    monkeypatch.setattr(rv, "load_review_flags", lambda *_args, **_kwargs: [flag])

    result = rv.reverify(settings, execute=True)

    digest = Path(result.digests[0]).read_text(encoding="utf-8")
    assert "[Under Review]" in digest
    assert "LIVE COLLECTION" in digest


def test_duplicate_records_are_quarantined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_for(tmp_path)
    first = _record("Q-20261123-0001", QUOTE_A)
    duplicate = _record("Q-20261123-0002", "  " + QUOTE_A + "  ")
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", [first, duplicate])
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(
        monkeypatch, {first.quote_id: (text, start, end), duplicate.quote_id: (text, start, end)}
    )

    result = rv.reverify(settings)

    assert result.kept == 1 and result.quarantined == 1
    assert rv._build_plans(settings)[0][0].quarantined[0].reason == "duplicate"


# --- review fixes: one blob index, restore on any failure, backup cleanup -------------


def test_blob_evidence_uses_index_without_reparsing_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    folder = settings.blob_dir / record.source_id
    folder.mkdir(parents=True)
    stem = "b" * 64
    meta = folder / f"{stem}.meta"
    meta.write_text(json.dumps({"article_url": record.article_url}), encoding="utf-8")
    blob = folder / f"{stem}.txt"
    blob.write_text(f"Jane Doe said: {record.quote_text_original} yesterday.", encoding="utf-8")

    index = rv._build_blob_index(settings)
    assert index == {record.source_id: {record.article_url: blob}}
    meta.unlink()  # lookup must not consult meta files again
    assert rv._blob_evidence(settings, record, index) == blob.read_text(encoding="utf-8")


def test_meta_is_globbed_once_for_multiple_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    records = [_record("Q-20261123-0001", QUOTE_A), _record("Q-20261123-0002", QUOTE_B)]
    _write(settings.export_dir / "quotes-2026-11-23.jsonl", records)
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    folder = settings.blob_dir / records[0].source_id
    folder.mkdir(parents=True)
    for stem, record in zip(("a" * 64, "b" * 64), records, strict=True):
        (folder / f"{stem}.meta").write_text(
            json.dumps({"article_url": record.article_url}), encoding="utf-8"
        )
        (folder / f"{stem}.txt").write_text(
            f"Jane Doe said: {record.quote_text_original} yesterday.", encoding="utf-8"
        )
    globs: list[Path] = []
    real_glob = Path.glob

    def counting_glob(self: Path, pattern: str) -> Any:
        if pattern == "*.meta":
            globs.append(self)
        return real_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", counting_glob)

    result = rv.reverify(settings)

    assert result.kept == 2 and result.quarantined == 0
    assert globs == [folder]


def test_failure_during_jsonl_write_restores_backup_and_keeps_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    original = path.read_bytes()
    _install_registry(monkeypatch)
    text, start, end = _article(QUOTE_A)
    _install_pg_evidence(monkeypatch, {record.quote_id: (text, start, end)})
    monkeypatch.setattr(rv, "_write_exports", MagicMock(side_effect=RuntimeError("disk full")))

    result = rv.reverify(settings, execute=True)

    assert result.status == "failed" and result.failed_stage == "jsonl"
    assert path.read_bytes() == original
    assert result.backups and all(Path(backup).is_file() for backup in result.backups)


def test_successful_execute_deletes_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    record = _record("Q-20261123-0001")
    path = settings.export_dir / "quotes-2026-11-23.jsonl"
    _write(path, [record])
    _install_registry(monkeypatch)
    _install_pg_evidence(monkeypatch, {})
    monkeypatch.setattr(rv, "_blob_evidence", lambda *_a, **_k: None)

    result = rv.reverify(settings, execute=True)

    assert result.status == "executed"
    assert result.backups
    assert all(not Path(backup).exists() for backup in result.backups)
