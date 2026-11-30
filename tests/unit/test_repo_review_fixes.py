"""Regressions for the pipeline/repository review fixes (pure-logic, mocked boundaries)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from conftest import settings_for
from media_quotes.db import repository
from media_quotes.exceptions import BudgetExceededError
from media_quotes.pipeline import DailyPipelineResult, _persist_result, run_daily_pipeline
from media_quotes.processing.audit import _audit_report
from media_quotes.text_utils import require_safe_id

REPORT_DATE = date(2026, 11, 20)


def _empty_collect(*args: Any, **kwargs: Any) -> tuple[Any, ...]:
    return [], [], [], [], 0, {}


def test_caller_run_id_with_separator_is_rejected(tmp_path: Any) -> None:
    """A caller-supplied run_id is interpolated into paths; traversal must fail fast."""
    settings = settings_for(tmp_path)
    with pytest.raises(ValueError, match="invalid run_id"):
        run_daily_pipeline(settings, report_date=REPORT_DATE, run_id="../escape")


# Kept separate so the check stays cheap and documents the exact Dagster format.
def test_dagster_style_run_id_satisfies_safe_id() -> None:
    run_id = "dagster-2026-11-20-ukraine-war-fixtures-t1"
    assert require_safe_id(run_id, "run_id") == run_id


def test_audit_report_honours_persist_override(tmp_path: Any) -> None:
    kwargs: dict[str, Any] = dict(
        report_date=REPORT_DATE,
        run_id="r",
        records=[],
        coverage=[],
        gaps=[],
        events=[],
        rejected=0,
    )
    offline = settings_for(tmp_path, persist_to_postgres=False, llm_provider="local")
    report = _audit_report(offline, **kwargs)
    assert report["checks"]["no_database_writes"] is True
    assert "degraded" in report["mode"]

    forced_on = _audit_report(offline, should_persist=True, **kwargs)
    assert forced_on["checks"]["no_database_writes"] is False
    assert forced_on["mode"] == "Postgres persistent"

    online = settings_for(tmp_path, persist_to_postgres=True, llm_provider="local")
    forced_off = _audit_report(online, should_persist=False, **kwargs)
    assert forced_off["checks"]["no_database_writes"] is True
    assert "degraded" in forced_off["mode"]


def test_budget_exceeded_is_not_swallowed_by_obsolescence(tmp_path: Any, monkeypatch: Any) -> None:
    settings = settings_for(tmp_path)
    monkeypatch.setattr("media_quotes.ingestion.collect._collect", _empty_collect)
    monkeypatch.setattr("media_quotes.pipeline.make_judge", lambda *a, **k: object())

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise BudgetExceededError("budget cap reached")

    monkeypatch.setattr("media_quotes.risk_controls.obsolescence.propose_obsolescence", boom)
    with pytest.raises(BudgetExceededError, match="budget cap reached"):
        run_daily_pipeline(settings, report_date=REPORT_DATE, run_id="budget-cap")


def test_canonical_export_is_not_published_when_persistence_fails(
    tmp_path: Any, monkeypatch: Any
) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=True)
    monkeypatch.setattr("media_quotes.ingestion.collect._collect", _empty_collect)

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("persist boom")

    monkeypatch.setattr("media_quotes.pipeline._persist_result", explode)
    with pytest.raises(RuntimeError, match="persist boom"):
        run_daily_pipeline(settings, report_date=REPORT_DATE, run_id="persist-fail")
    assert not list(settings.export_dir.rglob("*.jsonl"))


def test_persist_result_appends_run_events_without_deleting_earlier_attempts(
    tmp_path: Any, monkeypatch: Any
) -> None:
    session = MagicMock()

    @contextmanager
    def fake_context(_settings: Any) -> Any:
        yield session

    calls: list[str] = []
    monkeypatch.setattr(repository, "start_pipeline_run", lambda *a, **k: "uuid")
    monkeypatch.setattr(repository, "persist_articles_and_quotes", lambda *a, **k: (0, 0))
    monkeypatch.setattr(repository, "persist_quote_classifications", lambda *a, **k: 0)
    monkeypatch.setattr(repository, "persist_digest_manifest", lambda *a, **k: "digest")
    monkeypatch.setattr(repository, "persist_obsolescence_flags", lambda *a, **k: 0)
    monkeypatch.setattr(repository, "append_audit_events", lambda *a, **k: calls.append("append"))
    monkeypatch.setattr(repository, "finish_pipeline_run", lambda *a, **k: None)

    result = DailyPipelineResult(
        run_id="r",
        report_date=REPORT_DATE,
        dry_run=False,
        records=(),
        coverage=(),
        gaps=(),
        events=(),
        rejected=0,
        rejected_total=0,
        status="succeeded",
    )
    _persist_result(result, settings_for(tmp_path), pipeline="test", session_context=fake_context)
    assert calls == ["append"]


def test_append_audit_events_skips_duplicates_without_deleting_history() -> None:
    session = MagicMock()
    event = {
        "run_id": "retry-run",
        "step": "pipeline",
        "entity_type": "article",
        "entity_id": "a1",
        "status": "failed",
        "details": {"error": "boom"},
    }
    session.execute.return_value = SimpleNamespace(
        all=lambda: [
            SimpleNamespace(
                step="pipeline",
                entity_type="article",
                entity_id="a1",
                status="failed",
                details={"error": "boom"},
            )
        ]
    )
    assert repository.append_audit_events(session, [event], commit=False) == 0
    assert session.execute.call_count == 1  # only the existence check, no insert or delete


def test_persist_result_uses_kept_records_only(tmp_path: Any, monkeypatch: Any) -> None:
    session = MagicMock()

    @contextmanager
    def fake_context(_settings: Any) -> Any:
        yield session

    captured: list[Any] = []
    monkeypatch.setattr(repository, "start_pipeline_run", lambda *a, **k: "uuid")
    monkeypatch.setattr(
        repository,
        "persist_articles_and_quotes",
        lambda _s, records, *_a, **_k: captured.append(records) or (0, 0),
    )
    monkeypatch.setattr(repository, "persist_quote_classifications", lambda *a, **k: 0)
    monkeypatch.setattr(repository, "persist_digest_manifest", lambda *a, **k: "digest")
    monkeypatch.setattr(repository, "persist_obsolescence_flags", lambda *a, **k: 0)
    monkeypatch.setattr(repository, "delete_audit_events_for_run", lambda *a, **k: None)
    monkeypatch.setattr(repository, "append_audit_events", lambda *a, **k: None)
    monkeypatch.setattr(repository, "finish_pipeline_run", lambda *a, **k: None)

    record: Any = object()
    result = DailyPipelineResult(
        run_id="r",
        report_date=REPORT_DATE,
        dry_run=False,
        records=(record,),
        coverage=(),
        gaps=(),
        events=(),
        rejected=0,
        rejected_total=0,
        status="succeeded",
    )
    _persist_result(result, settings_for(tmp_path), pipeline="test", session_context=fake_context)
    assert captured == [(record,)]


def test_persist_result_does_not_pass_report_date_as_obsolescence_now(
    tmp_path: Any, monkeypatch: Any
) -> None:
    from datetime import UTC, datetime

    session = MagicMock()

    @contextmanager
    def fake_context(_settings: Any) -> Any:
        yield session

    seen: dict[str, Any] = {}
    monkeypatch.setattr(repository, "start_pipeline_run", lambda *a, **k: "uuid")
    monkeypatch.setattr(repository, "persist_articles_and_quotes", lambda *a, **k: (0, 0))
    monkeypatch.setattr(repository, "persist_quote_classifications", lambda *a, **k: 0)
    monkeypatch.setattr(repository, "persist_digest_manifest", lambda *a, **k: "digest")
    monkeypatch.setattr(
        repository,
        "persist_obsolescence_flags",
        lambda *a, **k: seen.update(k) or 0,
    )
    monkeypatch.setattr(repository, "delete_audit_events_for_run", lambda *a, **k: None)
    monkeypatch.setattr(repository, "append_audit_events", lambda *a, **k: None)
    monkeypatch.setattr(repository, "finish_pipeline_run", lambda *a, **k: None)

    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    result = DailyPipelineResult(
        run_id="r",
        report_date=REPORT_DATE,
        dry_run=False,
        records=(),
        coverage=(),
        gaps=(),
        events=(),
        rejected=0,
        rejected_total=0,
        status="succeeded",
    )
    _persist_result(
        result, settings_for(tmp_path), pipeline="test", session_context=fake_context, now=now
    )
    assert "now" not in seen  # a backfill must not rewind the hold clock
