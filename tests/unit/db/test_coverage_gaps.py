"""Branch coverage for repository helpers, digest rendering and audit path selection."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects.postgresql.dml import Insert as PgInsert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from conftest import settings_for
from media_quotes.config import DEFAULT_TOPIC_ID
from media_quotes.db import repository as repo
from media_quotes.enums import AcquisitionProvenance
from media_quotes.exceptions import BudgetExceededError
from media_quotes.governance.gold_set import GoldArticle, GoldQuoteLabel, GoldSet, NegativeCandidate
from media_quotes.models import ExportQuoteRecord
from media_quotes.processing import audit, digest
from media_quotes.processing.export import quote_record
from media_quotes.registry import SourceRegistryRow
from media_quotes.risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag
from media_quotes.topics import TopicPack

REPORT_DATE = date(2026, 10, 1)


class _Session(Session):
    """Minimal Session stand-in: statements are recorded, commits are counted."""

    def __init__(self, *, execute: Any = None, result: Any = None) -> None:
        self.commits = 0
        self.statements: list[Any] = []
        self._execute = execute
        self._result = MagicMock() if result is None else result
        if result is None:
            self._result.rowcount = 1
            self._result.fetchall.return_value = [object()]

    def execute(self, statement: Any, *_args: Any, **_kwargs: Any) -> Any:
        self.statements.append(statement)
        return self._execute(statement, len(self.statements)) if self._execute else self._result

    def commit(self) -> None:
        self.commits += 1

    def begin_nested(self) -> Any:
        return nullcontext()


def _mappings(rows: list[dict[str, Any]]) -> MagicMock:
    result = MagicMock()
    result.mappings.return_value = rows
    return result


def _rows(rows: list[Any]) -> MagicMock:
    result = MagicMock()
    result.all.return_value = rows
    result.fetchall.return_value = rows
    result.rowcount = len(rows)
    return result


def _record(
    *,
    quote_id: str = "Q-20261001-0001",
    section_id: str = "war_intensity",
    article_url: str = "https://example.invalid/a",
    text: str = "Quote text",
    provenance: str = "fixture",
    is_obsolete: bool = False,
    quote_text_en: str = "",
    publication_name: str = "",
    article_author: str = "",
) -> ExportQuoteRecord:
    return quote_record(
        quote_id=quote_id,
        quote_text_original=text,
        source_id="scmp",
        source_name="SCMP",
        source_tier=3,
        source_country_region="Hong Kong",
        source_type="independent",
        rights_status="pending_counsel_review",
        access_mode="pending_review",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date="2026-10-01",
        article_name="Story",
        article_url=article_url,
        extraction_date="2026-10-02T00:00:00Z",
        section_id=section_id,
        is_obsolete=is_obsolete,
        content_hash="0" * 64,
        verification={
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "sha256_substring_match_v1",
            "verified_at": "2026-10-02T00:00:00Z",
        },
        quote_text_en=quote_text_en,
        publication_name=publication_name,
        article_author=article_author,
        provenance=provenance,  # type: ignore[arg-type]
    )


def _offsets(*records: ExportQuoteRecord) -> dict[str, dict[str, Any]]:
    return {
        record.quote_id: {
            "char_start": 0,
            "char_end": 9,
            "content_hash": "0" * 64,
            "raw_blob_ref": "blob://a",
        }
        for record in records
    }


def _quote_uuid(record: ExportQuoteRecord, detail: dict[str, Any]) -> Any:
    article_id = repo._run_uuid(f"article:{record.article_url}")
    return repo._run_uuid(f"quote:{article_id}:{detail['char_start']}:{detail['char_end']}")


def _flag(old: str, *, new: str = "", hide: bool = True) -> ObsolescenceFlag:
    evidence = ObsolescenceEvidence(
        old_quote_id=old,
        old_content_hash="a" * 64,
        newer_article_id="art",
        newer_content_hash="b" * 64,
        newer_is_first_hand=True,
        newer_rights_cleared=True,
        superseding_span="new fact",
        decision_id="d1",
        rationale="superseded",
        new_quote_id=new,
    )
    return ObsolescenceFlag(
        evidence=evidence,
        confidence=0.9,
        state="confirmed" if hide else "pending",
        reviewer="BI" if hide else None,
        reviewed_at=datetime.now(UTC) - timedelta(hours=25) if hide else None,
    )


# --- repository: gold-set labels --------------------------------------------------------------


@pytest.mark.parametrize("commit", [True, False])
def test_sync_gold_set_labels_all_row_shapes(commit: bool) -> None:
    gold = GoldSet(
        version="v1",
        articles=[
            GoldArticle(
                article_ref="blob://a",
                source_id="scmp",
                publication_date="2026-10-01",
                relevant=True,
                quotes=[GoldQuoteLabel(quote_text="a quote", section_id="other", human_label=True)],
            ),
            GoldArticle(
                article_ref="blob://b",
                source_id="scmp",
                publication_date="2026-10-02",
                relevant=False,
            ),
        ],
        negative_candidates=[NegativeCandidate(quote_text="not a quote", reason="noise")],
    )
    result = MagicMock()
    result.rowcount = 3
    result.fetchall.return_value = [object(), object(), object()]
    session = _Session(result=result)
    assert repo.sync_gold_set_labels(session, gold, commit=commit) == 3
    assert session.commits == int(commit)


def test_sync_gold_set_labels_without_rows_skips_write() -> None:
    gold = GoldSet.model_construct(version="v1", articles=[], negative_candidates=[])
    session = _Session()
    assert repo.sync_gold_set_labels(session, gold, commit=False) == 0
    assert session.statements == []


# --- repository: canonical id assignment and article/quote writes -----------------------------


def test_assign_canonical_quote_ids_reuses_and_remaps_ids() -> None:
    record = _record()
    detail = _offsets(record)[record.quote_id]
    article_id = str(repo._run_uuid(f"article:{record.article_url}"))
    stored_id = "2026-11-19-0042"
    key_row = (stored_id, article_id, "quote text", detail["char_start"], detail["char_end"])
    session = _Session(execute=lambda _stmt, _n: [key_row])
    items = [
        {
            "canonical_quote_id": stored_id,
            "article_id": article_id,
            "quote_text_normalised": "quote text",
            "char_start": detail["char_start"],
            "char_end": detail["char_end"],
        },
        {
            "canonical_quote_id": "2026-11-19-0042",
            "article_id": "another",
            "quote_text_normalised": "other",
            "char_start": 1,
            "char_end": 2,
        },
    ]
    repo._assign_canonical_quote_ids(session, items)
    assert items[0]["canonical_quote_id"] == stored_id
    assert items[1]["canonical_quote_id"] == "2026-11-19-0043"


def test_assign_canonical_quote_ids_exhausts_namespace() -> None:
    taken = [(f"2026-11-19-{i:04d}", f"other-{i}", "", 0, 0) for i in range(10000)]
    session = _Session(execute=lambda _stmt, _n: taken)
    item = {
        "canonical_quote_id": "2026-11-19-0000",
        "article_id": "target",
        "quote_text_normalised": "text",
        "char_start": 1,
        "char_end": 2,
    }
    with pytest.raises(RuntimeError, match="Exhausted quote id namespace"):
        repo._assign_canonical_quote_ids(session, [item])


def _is_quote_insert(statement: Any) -> bool:
    return isinstance(statement, PgInsert) and statement.table.name == "quotes"


@pytest.mark.parametrize("failures,expected", [(1, 1), (4, 1), (5, None)])
def test_persist_articles_and_quotes_retries_id_collisions(
    failures: int, expected: int | None
) -> None:
    record = _record()
    offsets = _offsets(record)
    seen = {"count": 0}

    def execute(statement: Any, _call: int) -> Any:
        if _is_quote_insert(statement):
            seen["count"] += 1
            if seen["count"] <= failures:
                raise IntegrityError("INSERT", {}, Exception("id collision"))
        result = MagicMock()
        result.fetchall.return_value = [object()]
        return result

    session = _Session(execute=execute)
    if expected is None:
        with pytest.raises(IntegrityError):
            repo.persist_articles_and_quotes(session, [record], offsets, commit=False)
        assert seen["count"] == 5
        assert session.commits == 0
    else:
        assert repo.persist_articles_and_quotes(session, [record], offsets) == (1, expected)
        assert session.commits == 1


def test_persist_articles_and_quotes_skips_duplicate_spans() -> None:
    first = _record(quote_id="Q-20261001-0001")
    second = _record(quote_id="Q-20261001-0002")
    offsets = _offsets(first, second)
    session = _Session()
    assert repo.persist_articles_and_quotes(session, [first, second], offsets) == (1, 1)


@pytest.mark.parametrize("commit", [True, False])
def test_persist_articles_and_quotes_without_insert_attempts(
    monkeypatch: pytest.MonkeyPatch, commit: bool
) -> None:
    monkeypatch.setattr(repo, "_QUOTE_ID_INSERT_ATTEMPTS", 0)
    record = _record()
    session = _Session()
    assert repo.persist_articles_and_quotes(session, [record], _offsets(record), commit=commit) == (
        1,
        0,
    )
    assert session.commits == int(commit)


def test_persist_articles_and_quotes_skips_records_without_offsets() -> None:
    session = _Session()
    assert repo.persist_articles_and_quotes(session, [_record()], {}) == (0, 0)
    assert session.statements == []
    assert session.commits == 1


def test_persist_articles_and_quotes_refuses_fixture_span_on_live_article() -> None:
    fixture = _record(quote_id="Q-20261001-0001")
    live = _record(quote_id="Q-20261001-0002", provenance="live_feed", text="Different live text")
    offsets = _offsets(fixture, live)
    offsets[live.quote_id]["char_start"] = 10
    offsets[live.quote_id]["char_end"] = 19
    article_id = repo._run_uuid(f"article:{fixture.article_url}")
    session = _Session(execute=lambda _stmt, _n: _rows([(article_id, "live_feed")]))
    # The fixture span is dropped; the live one is still eligible for insert.
    assert repo.persist_articles_and_quotes(session, [fixture, live], offsets) == (0, 1)


# --- repository: classifications, digest manifest, flags --------------------------------------


def test_persist_quote_classifications_validates_and_skips_missing_offsets() -> None:
    with pytest.raises(ValueError, match="invalid assigned_by"):
        repo.persist_quote_classifications(_Session(), [], {}, assigned_by="ai")
    session = _Session()
    assert repo.persist_quote_classifications(session, [_record()], {}) == 0
    assert session.statements == []
    assert session.commits == 0


@pytest.mark.parametrize(
    "case,records,expected",
    [
        ("duplicate", 2, 1),
        ("missing_db", 1, 0),
        ("mismatched_provenance", 1, 0),
        ("matching", 1, 1),
    ],
)
def test_persist_quote_classifications_provenance_gate(
    case: str, records: int, expected: int
) -> None:
    record = _record()
    offsets = _offsets(record)
    quote_uuid = _quote_uuid(record, offsets[record.quote_id])
    db_rows = {
        "missing_db": [],
        "mismatched_provenance": [(quote_uuid, "live_feed")],
    }.get(case, [(quote_uuid, "fixture")])
    session = _Session(execute=lambda _stmt, _n: _rows(db_rows))
    got = repo.persist_quote_classifications(
        session, [record] * records, offsets, commit=case == "matching"
    )
    assert got == expected, case
    assert session.commits == int(expected > 0 and case == "matching")


def test_persist_digest_manifest_seed_and_commit() -> None:
    record = _record()
    cases = [
        (DEFAULT_TOPIC_ID, "fixture", f"digest:{REPORT_DATE.isoformat()}"),
        ("custom-topic", "fixture", f"digest:custom-topic:{REPORT_DATE.isoformat()}"),
        (DEFAULT_TOPIC_ID, "live_feed", f"digest:{REPORT_DATE.isoformat()}:live_feed"),
    ]
    for topic_id, provenance, seed in cases:
        for commit in (True, False):
            session = _Session()
            digest_id = repo.persist_digest_manifest(
                session,
                digest_date=REPORT_DATE,
                window_start=REPORT_DATE,
                window_end=REPORT_DATE,
                md_path="digest.md",
                records=[record],
                topic_id=topic_id,
                provenance=provenance,  # type: ignore[arg-type]
                commit=commit,
            )
            assert digest_id == str(repo._run_uuid(seed))
            assert session.commits == int(commit)


@pytest.mark.parametrize("commit", [True, False])
def test_persist_obsolescence_flags_branches(commit: bool) -> None:
    old = _record(quote_id="Q-20261001-0001")
    new = _record(quote_id="Q-20261001-0002")
    mapping = [(old.quote_id, repo._run_uuid("q1")), (new.quote_id, repo._run_uuid("q2"))]
    session = _Session(execute=lambda _stmt, _n: _rows(mapping))

    assert repo.persist_obsolescence_flags(session, [], commit=commit) == 0
    assert session.statements == []

    assert repo.persist_obsolescence_flags(session, [_flag("unknown")], commit=commit) == 0
    assert session.commits == 0

    flags = [_flag(old.quote_id, new=new.quote_id), _flag(new.quote_id)]
    assert repo.persist_obsolescence_flags(session, flags, commit=commit) == 2
    assert session.commits == int(commit)


# --- repository: pipeline runs, audit events, decision cache ----------------------------------


@pytest.mark.parametrize("commit", [True, False])
def test_start_and_finish_pipeline_run(commit: bool) -> None:
    start_session = _Session()
    assert repo.start_pipeline_run(
        start_session,
        run_id="run-1",
        pipeline="daily",
        partition_date=REPORT_DATE,
        stats={"n": 1},
        commit=commit,
    ) == str(repo._run_uuid("run-1"))
    assert start_session.commits == int(commit)

    for status in ("succeeded", "failed", "partial"):
        session = _Session()
        assert (
            repo.finish_pipeline_run(
                session, run_id="run-1", status=status, stats={}, commit=commit
            )
            is None
        )
        assert session.commits == int(commit)


@pytest.mark.parametrize("status", ["running", "", "unknown"])
def test_finish_pipeline_run_rejects_non_terminal_status(status: str) -> None:
    with pytest.raises(ValueError, match="invalid terminal run status"):
        repo.finish_pipeline_run(_Session(), run_id="r", status=status, stats={})


def test_finish_pipeline_run_upserts_failed_row_when_start_rolled_back() -> None:
    from sqlalchemy import create_engine, select

    from media_quotes.db.tables import pipeline_runs_table

    engine = create_engine("sqlite://")
    pipeline_runs_table.create(engine)
    with Session(engine) as session:
        repo.finish_pipeline_run(
            session,
            run_id="first-run",
            status="failed",
            stats={"persistence_error": True},
            commit=True,
            pipeline="daily",
        )
        row = session.execute(
            select(pipeline_runs_table).where(
                pipeline_runs_table.c.run_id == repo._run_uuid("first-run")
            )
        ).one()
        assert row.pipeline == "daily"
        assert row.status == "failed"
        assert row.stats == {"persistence_error": True}
        assert row.finished_at is not None


def test_audit_event_delete_and_event_details() -> None:
    result = MagicMock(rowcount=3)
    session = _Session(result=result)
    assert repo.delete_audit_events_for_run(session, "r", commit=True) == 3
    assert session.commits == 1
    plain = _Session(result=MagicMock(rowcount=0))
    assert repo.delete_audit_events_for_run(plain, "r") == 0
    assert plain.commits == 0
    assert repo._event_details(
        {
            "run_id": "r",
            "trace_id": "t",
            "step": "s",
            "entity_type": "quote",
            "entity_id": "Q1",
            "status": "ok",
            "license_reference": "LIC",
        }
    ) == {"license_reference": "LIC"}


def test_append_audit_events_builds_rows_and_respects_commit() -> None:
    assert repo.append_audit_events(_Session(), []) == 0
    events = [
        {
            "run_id": "r",
            "trace_id": "t",
            "step": "verify",
            "entity_type": "quote",
            "entity_id": "Q1",
            "status": "verified",
            "details": {"license_reference": "LIC"},
        },
        {"step": "coverage", "status": "gap", "source_id": "scmp"},
    ]
    for commit in (True, False):
        session = _Session()
        assert repo.append_audit_events(session, events, commit=commit) == 2
        assert session.commits == int(commit)


@pytest.mark.parametrize("trace_id", [None, "t1"])
def test_read_audit_events_filters_trace(trace_id: str | None) -> None:
    rows = [{"step": "verify", "status": "verified", "details": {}}]
    session = _Session(result=_mappings(rows))
    assert repo.read_audit_events(session, "r", trace_id=trace_id) == rows


def _entry() -> repo.DecisionCacheEntry:
    return repo.DecisionCacheEntry(
        cache_key="k",
        model_snapshot="m",
        prompt_version="p",
        schema_hash="s",
        input_hash="i",
        output={"ok": True},
        trace_id="t",
    )


@pytest.mark.parametrize(
    "commit,rowcount,expected", [(True, None, False), (False, 0, False), (True, 1, True)]
)
def test_upsert_decision_cache_reports_insert_state(
    commit: bool, rowcount: int | None, expected: bool
) -> None:
    result = object() if rowcount is None else MagicMock(rowcount=rowcount)
    session = _Session(result=result)
    assert repo.upsert_decision_cache(session, _entry(), commit=commit) is expected
    assert session.commits == int(commit)


def test_get_decision_cache_returns_row_or_none() -> None:
    result = MagicMock()
    result.mappings.return_value.first.return_value = {"cache_key": "k"}
    assert repo.get_decision_cache(_Session(result=result), "k") == {"cache_key": "k"}
    result.mappings.return_value.first.return_value = None
    assert repo.get_decision_cache(_Session(result=result), "k") is None


# --- repository: eval, export reconstruction and partition/registry sync ----------------------


@pytest.mark.parametrize("split", ["all", "dev"])
@pytest.mark.parametrize("commit", [True, False])
def test_record_eval_run_stable_ids(split: str, commit: bool) -> None:
    session = _Session()
    eval_id = repo.record_eval_run(
        session,
        gold_set_version="v1",
        report_date=REPORT_DATE,
        metrics={"evaluated_split": split},
        thresholds={},
        passed=True,
        trace_id="t",
        commit=commit,
    )
    assert isinstance(eval_id, str)
    assert session.commits == int(commit)


def test_eval_recent_failures_rejects_non_positive_limit() -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        repo.eval_recent_failures(_Session(), "v1", limit=0)


@pytest.mark.parametrize("rows,expected", [([False, True, False], 1), ([False, False], 2)])
def test_eval_recent_failures_stops_at_first_pass(rows: list[bool], expected: int) -> None:
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = rows
    assert repo.eval_recent_failures(session, "v1") == expected


def _export_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "q_id": "Q-20261001-0001",
        "q_text": "Quote text",
        "q_text_en": "",
        "q_char_start": 0,
        "q_meta": {},
        "q_details": {},
        "q_method": "sha256_substring_match_v1",
        "q_topic": DEFAULT_TOPIC_ID,
        "q_topic_status": "accepted",
        "q_rule_version": "",
        "q_score": 0.0,
        "q_terms": [],
        "q_language": "",
        "q_lang_conf": 0.0,
        "q_t_model": "",
        "q_t_prompt": "",
        "q_t_hash": "",
        "q_t_status": "",
        "q_provenance": "fixture",
        "a_url": "https://example.invalid/a",
        "a_title": "Story",
        "a_language": "en",
        "a_date": REPORT_DATE,
        "a_meta": {},
        "a_hash": "c" * 64,
        "a_provenance": "fixture",
        "s_id": "scmp",
        "s_name": "SCMP",
        "s_tier": 3,
        "s_region": "Hong Kong",
        "s_type": "independent",
        "s_rights": "pending_counsel_review",
        "s_access": "pending_review",
        "s_license": "",
        "s_discovery": "web",
        "s_claim": False,
        "s_language": "en",
        "o_obsolete": None,
        "o_reason": None,
        "o_created_at": None,
    }
    row.update(overrides)
    return row


def _read_records(rows: list[dict[str, Any]], provenance: Any = None) -> list[ExportQuoteRecord]:
    session = _Session(result=_mappings(rows))
    return repo.read_export_records(
        session, report_date=date(2026, 10, 3), window_days=3, provenance=provenance
    )


def test_read_export_records_maps_defaults_and_provenance_filter() -> None:
    rows = [_export_row()]
    assert len(_read_records(rows)) == 1
    assert len(_read_records(rows, "fixture")) == 1
    record = _read_records(rows)[0]
    assert record.content_hash == "c" * 64
    assert record.quote_id == "Q-20261001-0001"
    assert record.verification.verified_at == datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def test_read_export_records_keeps_newest_flag() -> None:
    old = _export_row(o_created_at=datetime(2026, 10, 1, tzinfo=UTC), o_obsolete=False)
    new = _export_row(
        o_created_at=datetime(2026, 10, 2, tzinfo=UTC), o_obsolete=True, o_reason="superseded"
    )
    oldest = _export_row(
        o_created_at=datetime(2026, 9, 30, tzinfo=UTC), o_obsolete=False, o_reason="stale"
    )
    record = _read_records([old, new, oldest])[0]
    assert record.is_obsolete is True
    assert record.obsolete_reason == "superseded"


@pytest.mark.parametrize(
    "meta,details,expected",
    [
        ({"content_hash": "a" * 64}, {}, "a" * 64),
        ({}, {"content_hash": "b" * 64}, "b" * 64),
        ({}, {}, "c" * 64),
    ],
)
def test_read_export_records_content_hash_fallbacks(
    meta: dict[str, Any], details: dict[str, Any], expected: str
) -> None:
    record = _read_records([_export_row(q_meta=meta, q_details=details)])[0]
    assert record.content_hash == expected


@pytest.mark.parametrize(
    "stored,expected",
    [
        ("2026-10-02T00:00:00Z", datetime(2026, 10, 2, tzinfo=UTC)),
        (datetime(2026, 10, 2, tzinfo=UTC), datetime(2026, 10, 2, tzinfo=UTC)),
        (None, datetime(2026, 10, 1, 12, 0, tzinfo=UTC)),
    ],
)
def test_read_export_records_verified_at_sources(stored: Any, expected: datetime) -> None:
    details = {} if stored is None else {"verified_at": stored}
    record = _read_records([_export_row(q_details=details)])[0]
    assert record.verification.verified_at == expected


def test_observed_audit_months_and_sync_storage_partitions(monkeypatch: pytest.MonkeyPatch) -> None:
    result = MagicMock()
    result.scalars.return_value.all.return_value = [
        datetime(2026, 10, 1, tzinfo=UTC),
        None,
    ]
    assert repo.observed_audit_months(_Session(result=result)) == [date(2026, 10, 1)]

    monkeypatch.setattr(repo, "audit_partition_months", lambda _session: [])
    assert repo.sync_storage_partitions(_Session()) == 0

    month = date(2026, 10, 1)
    monkeypatch.setattr(repo, "audit_partition_months", lambda _session: [month])
    for commit in (True, False):
        session = _Session()
        assert repo.sync_storage_partitions(session, commit=commit) == 1
        assert session.commits == int(commit)


def _source_row() -> SourceRegistryRow:
    return SourceRegistryRow(
        source_id="scmp",
        source_name="SCMP",
        homepage_url="https://example.invalid",
        tier=3,
        cadence_hours=24,
        country_region="Hong Kong",
        source_type="independent",
        claim_only=False,
        language="en",
        requires_translation=False,
        paywalled=None,
        rights_status="pending_counsel_review",
        access_mode="pending_review",
        discovery_method="web",
        archive_start_date=date(2026, 1, 1),
    )


@pytest.mark.parametrize("commit", [True, False])
def test_sync_sources_upserts_rows(commit: bool) -> None:
    session = _Session()
    assert repo.sync_sources(session, []) == 0
    assert session.statements == []
    session = _Session()
    assert repo.sync_sources(session, [_source_row()], commit=commit) == 1
    assert session.commits == int(commit)


# --- digest rendering -------------------------------------------------------------------------


def test_load_sections_and_escape_quote_text(tmp_path: Path) -> None:
    sections_csv = tmp_path / "sections.csv"
    sections_csv.write_text(
        "section_id,section_name\nwar_intensity,War\n,skip\nother,Other\n", encoding="utf-8"
    )
    assert digest.load_sections(sections_csv) == [("war_intensity", "War"), ("other", "Other")]
    assert digest._escape_quote_text("[link] #head\n#second") == "\\[link\\] #head\n\\#second"


def _topic_pack(topic_id: str) -> TopicPack:
    return TopicPack.model_validate(
        {
            "topic_id": topic_id,
            "name": "Custom topic",
            "default_section": "other",
            "sections": [{"section_id": "other", "section_name": "Other"}],
            "relevance": {"rule_id": "r1", "anchors": {"en": ["anchor"]}},
        }
    )


@pytest.mark.parametrize("source", ["sections", "topic_pack", "sections_csv", "none"])
def test_render_digest_section_sources(tmp_path: Path, source: str) -> None:
    kwargs: dict[str, Any] = {}
    if source == "sections":
        kwargs["sections"] = [("war_intensity", "War"), ("other", "Other")]
    elif source == "topic_pack":
        kwargs["topic_pack"] = _topic_pack("custom-topic")
    elif source == "sections_csv":
        sections_csv = tmp_path / "sections.csv"
        sections_csv.write_text("section_id,section_name\nwar_intensity,War\n", encoding="utf-8")
        kwargs["sections_csv"] = sections_csv
    markdown = digest.render_digest(
        [_record()],
        report_date=REPORT_DATE,
        window_start=REPORT_DATE,
        window_end=REPORT_DATE,
        **kwargs,
    )
    assert "Media quotes digest" in markdown
    if source == "topic_pack":
        assert "# Media quotes digest (Custom topic):" in markdown
    else:
        assert "# Media quotes digest:" in markdown


def test_render_digest_metadata_and_hidden_quotes() -> None:
    shown = _record(
        quote_text_en="A translated quote.",
        article_url="https://example.invalid/a(b) c",
        publication_name="Daily  News",
        article_author="Jane  Doe",
    ).model_copy(update={"quote_language": "fr"})
    hidden = _record(quote_id="Q-20261001-0002", text="Hidden text")
    obsolete = _record(quote_id="Q-20261001-0003", text="Obsolete text", is_obsolete=True)
    markdown = digest.render_digest(
        [shown, hidden, obsolete],
        report_date=REPORT_DATE,
        window_start=REPORT_DATE,
        window_end=REPORT_DATE,
        sections=[("war_intensity", "War")],
        obsolescence_flags=[_flag(hidden.quote_id)],
        review_badges={shown.quote_id: "[Under Review]"},
        notice="Notice text",
    )
    assert "Quote text" in markdown
    assert "Hidden text" not in markdown
    assert "Obsolete text" not in markdown
    assert "Translation (EN): A translated quote." in markdown
    assert "Source: SCMP; publication: Daily News" in markdown
    assert "Byline: Jane Doe" in markdown
    assert "Status: [Under Review] (provisional hold)" in markdown
    assert "> Notice text" in markdown
    assert "%28" in markdown and "%29" in markdown and "%20" in markdown


def test_render_digest_escapes_untrusted_article_metadata() -> None:
    record = _record(
        publication_name="[Daily](https://evil.example)",
        article_author="[Jane](https://evil.example)",
    ).model_copy(update={"article_name": "[Story](https://evil.example)"})
    markdown = digest.render_digest(
        [record],
        report_date=REPORT_DATE,
        window_start=REPORT_DATE,
        window_end=REPORT_DATE,
        sections=[("war_intensity", "War")],
    )
    assert r"\[Story\](https://evil.example)" in markdown
    assert r"\[Daily\](https://evil.example)" in markdown
    assert r"\[Jane\](https://evil.example)" in markdown
    assert "  - [Story](https://evil.example)" not in markdown


def test_render_digest_sanitises_non_https_url() -> None:
    markdown = digest.render_digest(
        [_record(article_url="example.invalid/plain")],
        report_date=REPORT_DATE,
        window_start=REPORT_DATE,
        window_end=REPORT_DATE,
        sections=[("war_intensity", "War")],
    )
    assert "[Original article](#)" in markdown


class _Provider:
    def __init__(self, error: Exception | None = None, result: str = "summary") -> None:
        self.error = error
        self.result = result
        self.calls: list[str] = []

    def infer(self, *, section_id: str, section_name: str, quote_texts: Any) -> str:
        self.calls.append(section_id)
        if self.error is not None:
            raise self.error
        return self.result


def test_render_digest_inference_error_paths() -> None:
    record = _record(text="Quote text in the war_intensity section")
    kwargs = {
        "report_date": REPORT_DATE,
        "window_start": REPORT_DATE,
        "window_end": REPORT_DATE,
        "sections": [("war_intensity", "War")],
    }
    failures: list[str] = []
    markdown = digest.render_digest(
        [record],
        provider=_Provider(RuntimeError("down")),
        inference_failures=failures,
        **kwargs,
    )
    assert failures == ["war_intensity"]
    assert digest._INFERENCE_FAILURE_MARKER in markdown
    assert digest._INFERENCE_FAILURE_MARKER in digest.render_digest(
        [record], provider=_Provider(RuntimeError("down")), **kwargs
    )
    with pytest.raises(BudgetExceededError):
        digest.render_digest([record], provider=_Provider(BudgetExceededError("cap")), **kwargs)
    assert "summary" in digest.render_digest([record], provider=_Provider(), **kwargs)

    # An empty section must not spend a provider call at all.
    no_call = _Provider(RuntimeError("down"))
    empty_failures: list[str] = []
    empty_markdown = digest.render_digest(
        [], provider=no_call, inference_failures=empty_failures, **kwargs
    )
    assert no_call.calls == []
    assert empty_failures == []
    assert digest._INFERENCE_FAILURE_MARKER not in empty_markdown


def test_write_digest_writes_rendered_markdown(tmp_path: Path) -> None:
    out_path = tmp_path / "digest.md"
    written = digest.write_digest(
        [],
        report_date=REPORT_DATE,
        window_start=REPORT_DATE,
        window_end=REPORT_DATE,
        out_path=out_path,
        sections=[("war_intensity", "War")],
        notice="Note",
    )
    assert written == out_path
    assert "> Note" in out_path.read_text(encoding="utf-8")


# --- audit path selection ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "provenance,scope,topic_id,expected",
    [
        ("fixture", None, None, "fixtures"),
        ("live_feed", "run-1", None, "runs/run-1"),
        ("live_feed", None, None, ""),
        ("live_feed", None, "custom-topic", "custom-topic"),
        ("fixture", None, "custom-topic", "fixtures/custom-topic"),
    ],
)
def test_audit_target_dir_paths(
    tmp_path: Path,
    provenance: AcquisitionProvenance,
    scope: str | None,
    topic_id: str | None,
    expected: str,
) -> None:
    settings = settings_for(tmp_path)
    target = audit._audit_target_dir(
        settings, topic_id=topic_id, provenance=provenance, scope=scope
    )
    assert target == settings.audit_dir / expected
    assert target.is_dir()


def _report(*, gaps: bool = False, reconstructed: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = {
        "topic_id": DEFAULT_TOPIC_ID,
        "report_date": REPORT_DATE.isoformat(),
        "run_id": "run-1",
        "mode": "blocked/degraded (synthetic fixture replay)",
        "verified_quotes": 0,
        "rejected_candidates": 0,
        "checks": {"gates_pass": True},
        "coverage_gaps": (
            [{"source_id": "scmp", "status": "gap", "gap_reason": "blocked"}] if gaps else []
        ),
        "artifacts": {"digest": "digest.md", "quotes": "quotes.jsonl"},
    }
    if reconstructed:
        report["reconstructed"] = True
    return report


@pytest.mark.parametrize("case", ["default", "dir", "json"])
@pytest.mark.parametrize("gaps,reconstructed", [(False, False), (True, False), (False, True)])
def test_write_audit_paths(tmp_path: Path, case: str, gaps: bool, reconstructed: bool) -> None:
    settings = settings_for(tmp_path)
    if case == "default":
        out_dir = None
        expected_dir = settings.audit_dir / "fixtures"
        json_name = "audit-2026-10-01.json"
    elif case == "dir":
        out_dir = tmp_path / "custom"
        expected_dir = out_dir
        json_name = "audit-2026-10-01.json"
    else:
        out_dir = tmp_path / "explicit.json"
        expected_dir = tmp_path
        json_name = "explicit.json"
    json_path, md_path = audit._write_audit(
        settings, _report(gaps=gaps, reconstructed=reconstructed), out_dir=out_dir
    )
    assert json_path == expected_dir / json_name
    assert md_path == expected_dir / json_path.with_suffix(".md").name
    assert json_path.is_file()
    markdown = md_path.read_text(encoding="utf-8")
    if gaps:
        assert "| scmp | gap | blocked |" in markdown
    else:
        assert "_No coverage gaps._" in markdown
    assert ("Reconstructed: true" in markdown) is reconstructed
