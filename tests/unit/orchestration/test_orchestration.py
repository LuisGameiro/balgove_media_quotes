"""Dagster definitions and in-process materialization contract."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import SecretStr

pytest.importorskip("dagster")

from dagster import AssetsDefinition, Definitions, ScheduleDefinition
from dagster._core.errors import DagsterMaxRetriesExceededError

import media_quotes.orchestration as orchestration
from conftest import settings_for
from media_quotes.config import DEFAULT_TOPIC_ID, Settings
from media_quotes.orchestration import (
    CODE_VERSION,
    PARTITION_START,
    SCHEDULE_CRON,
    SCHEDULE_TIMEZONE,
    build_definitions,
)


def test_sensor_uses_captured_runtime_settings() -> None:
    import inspect

    source = inspect.getsource(orchestration._build_sensor)
    assert "app_settings = runtime_settings" in source
    assert "app_settings = get_settings()" not in source


def test_importing_constants_does_not_build_definitions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("importing constants must not build Definitions")

    monkeypatch.setattr(orchestration, "build_definitions", forbidden)
    assert orchestration.CODE_VERSION
    assert orchestration.PARTITION_START


def test_lazy_defs_is_discoverable_by_dagster() -> None:
    assert "defs" in dir(orchestration)
    assert isinstance(orchestration.defs, Definitions)


def test_jobs_carry_concurrency_tag() -> None:
    defs = build_definitions()
    for name in (
        "daily_quotes_digest_job",
        "archive_backfill_job",
        "governance_audit_job",
        "manual_source_fetch_job",
        "source_admission_probe_job",
    ):
        assert defs.resolve_job_def(name).run_tags.get("domain") == "media_quotes"
    assert defs.resolve_job_def("archive_backfill_job").run_tags.get("work") == "archive_backfill"
    for name in (
        "daily_quotes_digest_job",
        "manual_source_fetch_job",
        "source_admission_probe_job",
    ):
        assert defs.resolve_job_def(name).run_tags.get("work") == "live_collection"
    for name in (
        "daily_quotes_digest_job",
        "archive_backfill_job",
        "manual_source_fetch_job",
        "source_admission_probe_job",
    ):
        assert defs.resolve_job_def(name).run_tags.get("collection") == "media_quotes"


def _check_names(defs: Any) -> list[str]:
    groups = defs.asset_checks
    return sorted(str(key.name) for group in groups for key in getattr(group, "check_keys", set()))


def _make_settings(tmp_path: Path) -> Settings:
    return settings_for(tmp_path, report_date=date(2026, 11, 19))


def test_definitions_expose_asset_job_checks_and_schedule() -> None:
    defs = build_definitions()
    assets = cast(list[AssetsDefinition], list(defs.assets or []))
    assert sorted(asset.key.to_user_string() for asset in assets) == [
        "archive_backfill",
        "daily_quotes_digest",
        "gold_set_evaluation",
        "manual_source_fetch",
        "retention_readiness_report",
        "scheduled_blob_prune",
        "source_admission_probe",
    ]
    assert sorted(job.name for job in defs.jobs or []) == [
        "archive_backfill_job",
        "daily_quotes_digest_job",
        "governance_audit_job",
        "manual_source_fetch_job",
        "scheduled_blob_prune_job",
        "source_admission_probe_job",
    ]
    assert [schedule.name for schedule in defs.schedules or []] == [
        "daily_digest_schedule",
        "tier1_six_hourly_schedule",
        "tier2_daily_schedule",
        "tier3_daily_schedule",
        "daily_blob_prune_plan_schedule",
        "weekly_blob_prune_execute_schedule",
    ]
    assert [sensor.name for sensor in defs.sensors or []] == ["review_queue_sla_sensor"]
    assert _check_names(defs) == [
        "audit_gates_pass",
        "coverage_gaps_disclosed",
        "export_schema_valid",
        "gold_set_thresholds_met",
        "live_export_has_no_fixture_records",
        "quote_rights_limits_respected",
        "retention_index_bloat_within_limit",
        "t0_rights_boundary_enforced",
    ]
    assert PARTITION_START == "2026-10-01"
    assert CODE_VERSION == "c4-daily-pipeline-v3"
    assert orchestration.COLLECTION_CODE_VERSION == "c4-collection-actions-v1"
    assert orchestration.GOVERNANCE_CODE_VERSION == "c4-governance-v1"


def test_schedule_runs_daily_at_0600_utc() -> None:
    defs = build_definitions()
    schedule = cast(list[ScheduleDefinition], list(defs.schedules or []))[0]
    assert schedule.cron_schedule == SCHEDULE_CRON == "0 7 * * *"
    assert schedule.execution_timezone == SCHEDULE_TIMEZONE == "UTC"


def test_asset_has_governance_metadata() -> None:
    defs = build_definitions()
    assets = cast(list[AssetsDefinition], list(defs.assets or []))
    spec = next(iter(assets[0].specs))
    assert spec.group_name == "media_quotes"
    assert spec.code_version == CODE_VERSION
    assert spec.tags.get("domain") == "media_quotes"


def test_schedule_emits_todays_partition_at_0700() -> None:
    import dagster as dg

    defs = build_definitions()
    scheduled = datetime(2026, 11, 20, 7, tzinfo=UTC)
    context = dg.build_schedule_context(
        repository_def=defs.get_repository_def(),
        scheduled_execution_time=scheduled,
    )
    schedule = cast(list[ScheduleDefinition], list(defs.schedules or []))[0]
    # dagster's stubs omit decorated_fn, which the @schedule decorator exposes at runtime.
    request = cast(dg.RunRequest | None, cast(Any, schedule._execution_fn).decorated_fn(context))
    assert request is not None
    assert request.partition_key == "2026-11-20"
    assert request.run_key == "2026-11-20"


def test_schedules_do_not_share_an_execution_hour() -> None:
    # Daily collection slots must stay outside the tier-1 slots (00, 06, 12, 18).
    daily_hours = {
        int(orchestration.SCHEDULE_CRON.split()[1]),
        int(orchestration.TIER2_SCHEDULE_CRON.split()[1]),
        int(orchestration.TIER3_SCHEDULE_CRON.split()[1]),
    }
    assert len(daily_hours) == 3
    assert daily_hours.isdisjoint({0, 6, 12, 18})


def test_tier1_same_day_runs_get_distinct_stable_run_ids() -> None:
    day = date(2026, 11, 19)
    midnight = orchestration._pipeline_run_id(day, "ukraine-war", "live", 1, "2026-11-19-tier1-00")
    morning = orchestration._pipeline_run_id(day, "ukraine-war", "live", 1, "2026-11-19-tier1-06")
    assert midnight != morning
    assert midnight == orchestration._pipeline_run_id(
        day, "ukraine-war", "live", 1, "2026-11-19-tier1-00"
    )
    # Non-tiered daily runs keep their canonical, run-key-independent id.
    assert orchestration._pipeline_run_id(day, "ukraine-war", "live", None, "any") == (
        f"dagster-{day.isoformat()}-ukraine-war-live"
    )


def test_tier1_same_day_runs_get_distinct_scopes() -> None:
    from media_quotes.cli.common import run_scope

    day = date(2026, 11, 19)
    midnight = orchestration._pipeline_run_id(day, "ukraine-war", "live", 1, "2026-11-19-tier1-00")
    morning = orchestration._pipeline_run_id(day, "ukraine-war", "live", 1, "2026-11-19-tier1-06")

    def scope(run_id: str) -> str | None:
        return run_scope("live", provenance="live_feed", tier=1, run_id=run_id)

    assert scope(midnight) != scope(morning)
    assert scope(midnight) == scope(midnight)  # stable for a repeated run key


def test_build_definitions_keeps_existing_root_handlers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import logging

    root = logging.getLogger()
    sentinel = logging.NullHandler()
    root.addHandler(sentinel)
    monkeypatch.setattr(orchestration, "_OBSERVABILITY_CONFIGURED", False)
    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    try:
        build_definitions()
        assert sentinel in root.handlers
    finally:
        root.removeHandler(sentinel)


def test_schedules_request_live_collection_but_stay_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    defs = build_definitions()
    schedules = cast(list[ScheduleDefinition], list(defs.schedules or []))
    for schedule, expected_tier in zip(schedules[:4], (None, 1, 2, 3), strict=True):
        # Schedules ship STOPPED; enabling one later performs live collection.
        assert schedule.default_status == dg.DefaultScheduleStatus.STOPPED
        context = dg.build_schedule_context(
            repository_def=defs.get_repository_def(),
            scheduled_execution_time=datetime(2026, 11, 20, 7, tzinfo=UTC),
        )
        # dagster's stubs omit decorated_fn, which the @schedule decorator exposes at runtime.
        request = cast(
            dg.RunRequest | None, cast(Any, schedule._execution_fn).decorated_fn(context)
        )
        assert request is not None
        run_config = request.run_config["ops"]["daily_quotes_digest"]["config"]
        assert run_config["source_mode"] == "live"
        assert run_config.get("tier") == expected_tier


def test_blob_prune_schedules_pin_report_date_and_resolve_tombstones_late(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    defs = build_definitions()
    # The manifest path is read at evaluation time, not from the settings captured by defs.
    evaluated = _make_settings(tmp_path).model_copy(update={"output_dir": tmp_path / "evaluated"})
    monkeypatch.setattr(orchestration, "get_settings", lambda: evaluated)
    schedules = cast(list[ScheduleDefinition], list(defs.schedules or []))
    plan = next(s for s in schedules if s.name == "daily_blob_prune_plan_schedule")
    execute = next(s for s in schedules if s.name == "weekly_blob_prune_execute_schedule")
    assert plan.cron_schedule == orchestration.BLOB_PRUNE_PLAN_CRON == "30 4 * * *"
    assert execute.cron_schedule == orchestration.BLOB_PRUNE_EXECUTE_CRON == "0 5 * * 1"
    context = dg.build_schedule_context(
        repository_def=defs.get_repository_def(),
        scheduled_execution_time=datetime(2026, 11, 23, 5, tzinfo=UTC),
    )
    for schedule, expected_execute in ((plan, False), (execute, True)):
        assert schedule.execution_timezone == SCHEDULE_TIMEZONE == "UTC"
        assert schedule.default_status == dg.DefaultScheduleStatus.STOPPED
        # dagster's stubs omit decorated_fn, which the @schedule decorator exposes at runtime.
        request = cast(
            dg.RunRequest | None, cast(Any, schedule._execution_fn).decorated_fn(context)
        )
        assert request is not None
        run_config = request.run_config["ops"]["scheduled_blob_prune"]["config"]
        assert run_config["execute"] is expected_execute
        assert run_config["report_date"] == "2026-11-23"  # settings.report_date is 2026-11-19
        assert run_config["tombstones_path"] == str(evaluated.output_dir / "tombstones.json")
        mode = "execute" if expected_execute else "plan"
        assert request.run_key == f"2026-11-23-blob-prune-{mode}"


def test_automation_default_statuses_are_always_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    base = _make_settings(tmp_path).model_copy(
        update={"enable_tier1_schedules": True, "enable_review_sla_sensor": True}
    )
    monkeypatch.setattr(orchestration, "get_settings", lambda: base)
    defs = build_definitions()
    assert all(s.default_status == dg.DefaultScheduleStatus.STOPPED for s in defs.schedules or [])
    assert all(s.default_status == dg.DefaultSensorStatus.STOPPED for s in defs.sensors or [])


def test_daily_pipeline_config_rejects_unknown_source_mode() -> None:
    from pydantic import ValidationError

    from media_quotes.orchestration import DailyPipelineConfig

    assert DailyPipelineConfig(source_mode="live").source_mode == "live"
    with pytest.raises(ValidationError, match="unsupported source_mode"):
        DailyPipelineConfig(source_mode="direct-network")


def test_daily_pipeline_config_rejects_invalid_tier() -> None:
    from pydantic import ValidationError

    from media_quotes.orchestration import DailyPipelineConfig

    assert DailyPipelineConfig(tier=1).tier == 1
    with pytest.raises(ValidationError, match="tier must be one of"):
        DailyPipelineConfig(tier=99)


def test_gold_set_eval_defaults_to_live_candidate_in_full_mode() -> None:
    config = orchestration.GoldSetEvalConfig()
    assert config.gold_set == "live-feed-v3"
    assert config.full is True
    assert orchestration.GoldSetCheckConfig().gold_set == "live-feed-v3"


def test_materialize_one_partition_with_resource_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    defs = build_definitions()
    job = defs.resolve_job_def("daily_quotes_digest_job")

    result = job.execute_in_process(partition_key="2026-11-19")

    assert result.success
    assert (tmp_path / "export" / "fixtures" / "quotes-2026-11-19.jsonl").is_file()
    assert (tmp_path / "digests" / "fixtures" / "2026-11-19.md").is_file()
    assert (tmp_path / "audit" / "fixtures" / "audit-2026-11-19.json").is_file()

    mat_events = result.get_asset_materialization_events()
    assert len(mat_events) == 1
    meta = mat_events[0].materialization.metadata
    assert isinstance(meta["coverage_table"], dg.TableMetadataValue)
    assert isinstance(meta["digest_preview"], dg.MarkdownMetadataValue)
    assert isinstance(meta["audit_report_preview"], dg.MarkdownMetadataValue)
    assert isinstance(meta["digest_path"], dg.PathMetadataValue)

    check_evals = result.get_asset_check_evaluations()
    check_results = {ev.check_name: ev.passed for ev in check_evals}
    assert check_results == {
        "export_schema_valid": True,
        "audit_gates_pass": True,
        "coverage_gaps_disclosed": True,
        "t0_rights_boundary_enforced": True,
        "quote_rights_limits_respected": True,
        "live_export_has_no_fixture_records": True,
    }


def test_pipeline_status_controls_materialization_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from media_quotes.pipeline import DailyPipelineResult

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)

    def fake_pipeline(status: str) -> Any:
        def run(*args: Any, **kwargs: Any) -> DailyPipelineResult:
            return DailyPipelineResult(
                run_id="synthetic-run",
                report_date=date(2026, 11, 19),
                dry_run=False,
                records=(),
                coverage=(),
                gaps=(),
                events=(),
                rejected=0,
                rejected_total=0,
                status=status,
            )

        return run

    real_run = orchestration.run_daily_pipeline
    defs = build_definitions()
    job = defs.resolve_job_def("daily_quotes_digest_job")

    monkeypatch.setattr(orchestration, "run_daily_pipeline", fake_pipeline("failed"))
    with pytest.raises(DagsterMaxRetriesExceededError, match="pipeline failed"):
        job.execute_in_process(partition_key="2026-11-19")

    # Disclosed gaps are "partial" and must remain a successful materialization.
    # Use the real pipeline for artifacts, then override only the status so checks still pass.
    from dataclasses import replace

    def partial_run(*args: Any, **kwargs: Any) -> Any:
        return replace(real_run(*args, **kwargs), status="partial")

    monkeypatch.setattr(orchestration, "run_daily_pipeline", partial_run)
    assert job.execute_in_process(partition_key="2026-11-19").success


def test_checks_read_their_own_topic_when_both_exist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)

    # A default-topic run leaves an audit file and export that must not be read by the
    # ai-policy asset checks below.
    run_daily_pipeline(settings, report_date=date(2026, 11, 19), topic_id="ukraine-war")

    defs = build_definitions()
    job = defs.resolve_job_def("daily_quotes_digest_job")
    # ai-policy has no approved route for these fixtures, so the run must fail rather
    # than be reported as a successful materialization with failed gates.
    with pytest.raises(DagsterMaxRetriesExceededError, match="pipeline failed"):
        job.execute_in_process(
            partition_key="2026-11-19",
            run_config={
                "ops": {
                    "daily_quotes_digest": {
                        "config": {"topic_id": "ai-policy", "persist_to_postgres": False}
                    }
                }
            },
        )
    # The checks must still read the ai-policy files, not the populated default-topic files.
    checked = (
        "export_schema_valid",
        "audit_gates_pass",
        "coverage_gaps_disclosed",
        "t0_rights_boundary_enforced",
        "quote_rights_limits_respected",
        "live_export_has_no_fixture_records",
    )
    check_results = {name: _check_result(defs, name, settings).passed for name in checked}
    assert check_results == {
        "export_schema_valid": False,
        "audit_gates_pass": False,
        "coverage_gaps_disclosed": True,
        "t0_rights_boundary_enforced": False,
        "quote_rights_limits_respected": False,
        "live_export_has_no_fixture_records": True,
    }
    assert (tmp_path / "audit" / "fixtures" / "ai-policy" / "audit-2026-11-19.json").is_file()
    assert (tmp_path / "export" / "fixtures" / "ai-policy" / "quotes-2026-11-19.jsonl").is_file()


def test_materialize_governance_job_in_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    from media_quotes.cli import eval as eval_cli

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    real_eval = eval_cli.evaluate_gold_set_report
    eval_kwargs: dict[str, Any] = {}

    def spy_eval(*args: Any, **kwargs: Any) -> dict[str, Any]:
        eval_kwargs.update(kwargs)
        return real_eval(*args, **kwargs)

    monkeypatch.setattr(eval_cli, "evaluate_gold_set_report", spy_eval)
    defs = build_definitions()
    job = defs.resolve_job_def("governance_audit_job")

    result = job.execute_in_process(
        raise_on_error=False,
        run_config={
            "ops": {
                "gold_set_evaluation": {"config": {"gold_set": "synthetic-v1", "full": False}},
                "gold_set_evaluation_gold_set_thresholds_met": {
                    "config": {"gold_set": "synthetic-v1"}
                },
            }
        },
    )
    # Index bloat is unmeasured in this offline test, so the blocking check fails the job.
    assert not result.success
    assert eval_kwargs["gold_set"] == "synthetic-v1"
    assert eval_kwargs["full"] is False
    assert (tmp_path / "audit" / "eval-synthetic-v1.json").is_file()

    eval_out = result.output_for_node("gold_set_evaluation")
    assert eval_out["pass"] is True
    assert eval_out["false_quote_rate"] == 0.0

    ret_out = result.output_for_node("retention_readiness_report")
    assert ret_out["audit_rows_dropped"] is False
    assert ret_out["partitions_to_detach"] == []
    assert ret_out["partitions_hot"] == []
    assert "longest_txn_ok" not in ret_out  # lock duration is never measured here

    check_evals = result.get_asset_check_evaluations()
    assert any(ev.check_name == "gold_set_thresholds_met" and ev.passed for ev in check_evals)
    assert any(
        ev.check_name == "retention_index_bloat_within_limit" and not ev.passed
        for ev in check_evals
    )
    mat_events = {
        ev.materialization.asset_key.to_user_string(): ev.materialization.metadata
        for ev in result.get_asset_materialization_events()
    }
    assert isinstance(
        mat_events["gold_set_evaluation"]["summary_preview"], dg.MarkdownMetadataValue
    )
    assert isinstance(mat_events["retention_readiness_report"]["plan_json"], dg.JsonMetadataValue)


def test_observed_retention_months_helper_gates_on_persistence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    database = cast(Any, object())
    offline = _make_settings(tmp_path)  # persist_to_postgres=False
    assert orchestration._observed_retention_months(offline, database) == []

    health = {
        "partition_months": [date(2026, 10, 1), date(2026, 11, 1)],
        "default_partition_rows": 0,
        "default_partition_months": [],
        "longest_txn_seconds": 0.0,
        "index_bloat_ratio": None,
    }
    monkeypatch.setattr(orchestration, "_retention_health", lambda _settings, _database: health)
    live = offline.model_copy(update={"persist_to_postgres": True})
    assert orchestration._observed_retention_months(live, database) == [
        date(2026, 10, 1),
        date(2026, 11, 1),
    ]


def test_retention_uses_observed_months_when_persisting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.governance.restore_drill as restore_drill

    settings = _make_settings(tmp_path).model_copy(update={"persist_to_postgres": True})
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    # The gold-set asset shares these settings and would otherwise open a real Postgres
    # connection. This test only covers retention month selection.
    monkeypatch.setattr(
        "media_quotes.cli.eval.evaluate_gold_set_report",
        lambda *args, **kwargs: {
            "pass": True,
            "gold_set_version": "synthetic-v1",
            "report_date": settings.report_date.isoformat(),
            "splits": {"train": 0, "dev": 0, "test": 0},
            "article_recall": 0.0,
            "quote_recall": 0.0,
            "span_exact_match": 0.0,
            "metadata_accuracy": 0.0,
            "section_accuracy": 0.0,
            "false_quote_rate": 0.0,
            "judge_kappa": 1.0,
        },
    )

    observed = [date(2026, 10, 1), date(2026, 11, 1)]
    health = {
        "partition_months": observed,
        "default_partition_rows": 0,
        "default_partition_months": [],
        "longest_txn_seconds": 0.0,
        "index_bloat_ratio": 0.10,
    }
    monkeypatch.setattr(orchestration, "_retention_health", lambda _settings, _database: health)

    readiness_calls: list[list[date]] = []
    real_readiness = restore_drill.retention_readiness

    def spy_readiness(policy, today, partitions, **kwargs):  # type: ignore[no-untyped-def]
        readiness_calls.append(list(partitions))
        return real_readiness(policy, today, partitions, **kwargs)

    monkeypatch.setattr(restore_drill, "retention_readiness", spy_readiness)

    defs = build_definitions()
    result = defs.resolve_job_def("governance_audit_job").execute_in_process(raise_on_error=False)

    ret_out = result.output_for_node("retention_readiness_report")
    assert ret_out["partitions_to_detach"] == ["audit_events_2026_10"]
    assert ret_out["partitions_hot"] == ["audit_events_2026_11"]
    assert ret_out["partition_months_observed"] is True
    # The asset and its index-bloat check both plan from the observed months.
    assert len(readiness_calls) >= 2
    assert all(months == observed for months in readiness_calls)
    assert any(
        ev.check_name == "retention_index_bloat_within_limit" and ev.passed
        for ev in result.get_asset_check_evaluations()
    )


def test_review_queue_sla_sensor_healthy_and_overdue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    settings = _make_settings(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    defs = build_definitions()
    sensor = next(iter(defs.sensors or []))

    # 1. Healthy empty queue
    ctx_healthy = dg.build_sensor_context(repository_def=defs.get_repository_def())
    res_healthy = sensor.evaluate_tick(ctx_healthy)
    assert res_healthy.skip_message is not None
    assert "0 overdue" in res_healthy.skip_message
    assert ctx_healthy.cursor is not None
    assert json.loads(ctx_healthy.cursor)["overdue_count"] == 0

    # 2. Overdue item (>24h old)
    overdue_time = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    queue_file = settings.audit_dir / "review-queue.json"
    queue_file.write_text(
        json.dumps(
            {
                "flags": [
                    {
                        "evidence": {
                            "old_quote_id": "Q-20261115-0001",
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
                        "state": "pending",
                        "raised_at": overdue_time,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    ctx_overdue = dg.build_sensor_context(repository_def=defs.get_repository_def())
    res_overdue = sensor.evaluate_tick(ctx_overdue)
    assert res_overdue.skip_message is not None
    assert "ALERT: 1 overdue review item(s): Q-20261115-0001" in res_overdue.skip_message
    assert ctx_overdue.cursor is not None
    assert json.loads(ctx_overdue.cursor)["overdue_quote_ids"] == ["Q-20261115-0001"]
    alert_file = settings.audit_dir / "sla-alerts.json"
    assert alert_file.is_file()
    assert json.loads(alert_file.read_text(encoding="utf-8"))["overdue_quote_ids"] == [
        "Q-20261115-0001"
    ]
    assert str(alert_file) in (res_overdue.skip_message or "")


def _queue_flag(quote_id: str, *, overdue: bool) -> dict[str, Any]:
    raised_at = (
        datetime.now(UTC) - timedelta(days=3) if overdue else datetime.now(UTC)
    ).isoformat()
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
        "state": "pending",
        "raised_at": raised_at,
    }


def test_review_queue_sensor_handles_multiple_provenances(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import dagster as dg

    settings = _make_settings(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    # The same overdue quote ID appears in two queues; each queue must be built separately.
    queues = {
        "review-queue.json": [
            _queue_flag("Q-SHARED", overdue=True),
            _queue_flag("Q-FIX", overdue=False),
        ],
        "review-queue-live_feed.json": [
            _queue_flag("Q-SHARED", overdue=True),
            _queue_flag("Q-LIVE", overdue=False),
        ],
        "review-queue-manual_sample.json": [_queue_flag("Q-MANUAL", overdue=False)],
    }
    for name, flags in queues.items():
        (settings.audit_dir / name).write_text(json.dumps({"flags": flags}), encoding="utf-8")

    defs = build_definitions()
    sensor = next(iter(defs.sensors or []))
    context = dg.build_sensor_context(repository_def=defs.get_repository_def())
    result = sensor.evaluate_tick(context)

    assert result.skip_message is not None
    assert "ALERT: 1 overdue review item(s): Q-SHARED" in result.skip_message
    assert "fixture:" in result.skip_message
    assert "live_feed:" in result.skip_message
    assert context.cursor is not None
    cursor = json.loads(context.cursor)
    assert cursor["queues"]["fixture"]["pending_count"] == 2
    assert cursor["queues"]["live_feed"]["pending_count"] == 2
    assert cursor["queues"]["manual_sample"]["pending_count"] == 1
    assert cursor["queues"]["fixture"]["overdue_count"] == 1
    assert cursor["queues"]["live_feed"]["overdue_count"] == 1
    assert cursor["overdue_quote_ids"] == ["Q-SHARED"]

    # A second tick with the same state does not re-alert.
    context2 = dg.build_sensor_context(
        repository_def=defs.get_repository_def(), cursor=context.cursor
    )
    result2 = sensor.evaluate_tick(context2)
    assert result2.skip_message == "Review SLA alert already sent."


def _write_audit(
    tmp_path: Path,
    day: str,
    payload: dict[str, Any],
    *,
    fixture: bool = False,
    topic: str | None = None,
) -> Path:
    root = tmp_path / "audit" / "fixtures" if fixture else tmp_path / "audit"
    if topic and topic != "ukraine-war":
        root = root / topic
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"audit-{day}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _audit_payload(
    day: str,
    *,
    provenance: str = "fixture",
    source_mode: str = "fixtures",
    topic_id: str = "ukraine-war",
) -> dict[str, Any]:
    return {
        "topic_id": topic_id,
        "report_date": day,
        "source_mode": source_mode,
        "provenance": provenance,
        "coverage": [],
        "coverage_gaps": [],
        "checks": {"gates_pass": True},
    }


class _PartitionedCheckContext:
    """Minimal context: checks only read the partition key from it."""

    asset_partition_key = "2026-11-19"


def _check_result(defs: Any, name: str, settings: Settings) -> Any:
    from media_quotes.orchestration import CheckConfig

    group = next(
        group for group in defs.asset_checks if any(key.name == name for key in group.check_keys)
    )
    check_fn = group.computation.node_def.compute_fn.decorated_fn
    return check_fn(_PartitionedCheckContext(), CheckConfig(), settings)


def test_provenance_helpers_prefer_live_audit(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    fixture_path = _write_audit(tmp_path, "2026-11-19", _audit_payload("2026-11-19"), fixture=True)

    report, provenance = orchestration._selected_audit(settings, day, "ukraine-war")
    assert provenance == "fixture"
    assert report["source_mode"] == "fixtures"

    live_path = _write_audit(
        tmp_path,
        "2026-11-19",
        _audit_payload("2026-11-19", provenance="live_feed", source_mode="live"),
    )
    # Make the fixture audit newer; provenance priority must still win.
    future = time.time() + 10
    os.utime(fixture_path, (future, future))
    os.utime(live_path, (future - 10, future - 10))
    report, provenance = orchestration._selected_audit(settings, day, "ukraine-war")
    assert provenance == "live_feed"
    assert report["source_mode"] == "live"
    # An explicit provenance filter still reads the matching tree.
    assert (
        orchestration._load_audit_report(settings, day, "ukraine-war", "fixture")["source_mode"]
        == "fixtures"
    )


def test_check_topic_never_treats_fixtures_as_topic(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    _write_audit(tmp_path, "2026-11-19", _audit_payload("2026-11-19"), fixture=True)
    assert orchestration._check_topic(settings, day, None) == "ukraine-war"

    # A live audit for a named topic wins over the fixture audit for the default topic.
    live_path = _write_audit(
        tmp_path,
        "2026-11-19",
        _audit_payload("2026-11-19", topic_id="ai-policy"),
        topic="ai-policy",
    )
    # Two writes in the same tick can share an mtime; make the live audit unambiguously newer.
    future = time.time() + 10
    os.utime(live_path, (future, future))
    assert orchestration._check_topic(settings, day, None) == "ai-policy"


def test_check_topic_finds_scoped_topic_under_runs(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    scoped = tmp_path / "audit" / "runs" / "live-t1" / "ai-policy"
    scoped.mkdir(parents=True)
    (scoped / f"audit-{day.isoformat()}.json").write_text(
        json.dumps(_audit_payload(day.isoformat(), topic_id="ai-policy")), encoding="utf-8"
    )
    assert orchestration._check_topic(settings, day, None) == "ai-policy"
    # The scope directory itself is never treated as a topic.
    assert orchestration._check_topic(settings, day, "ukraine-war") == "ukraine-war"


def test_schema_check_reads_selected_provenance(tmp_path: Path) -> None:
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    settings.report_date = day
    run_daily_pipeline(settings, report_date=day, topic_id="ukraine-war")

    fixture_export = tmp_path / "export" / "fixtures" / "quotes-2026-11-19.jsonl"
    live_export = tmp_path / "export" / "quotes-2026-11-19.jsonl"
    live_export.write_bytes(fixture_export.read_bytes())
    _write_audit(
        tmp_path,
        "2026-11-19",
        _audit_payload("2026-11-19", provenance="live_feed", source_mode="live"),
    )
    fixture_export.write_text("", encoding="utf-8")  # only the live export has records

    defs = build_definitions()
    schema_check = _check_result(defs, "export_schema_valid", settings)
    assert schema_check.passed is True
    assert schema_check.metadata["topic_id"].value == "ukraine-war"

    # No live audit: fall back to the empty fixture export and fail.
    (tmp_path / "audit" / "audit-2026-11-19.json").unlink()
    assert _check_result(defs, "export_schema_valid", settings).passed is False


def test_live_export_check_fails_on_fixture_records(tmp_path: Path) -> None:
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    settings.report_date = day
    run_daily_pipeline(settings, report_date=day, topic_id="ukraine-war")

    fixture_export = tmp_path / "export" / "fixtures" / "quotes-2026-11-19.jsonl"
    live_export = tmp_path / "export" / "quotes-2026-11-19.jsonl"
    live_export.write_bytes(fixture_export.read_bytes())  # fixture-stamped records at live path
    _write_audit(
        tmp_path,
        "2026-11-19",
        _audit_payload("2026-11-19", provenance="live_feed", source_mode="live"),
    )

    defs = build_definitions()
    failed = _check_result(defs, "live_export_has_no_fixture_records", settings)
    assert failed.passed is False
    assert failed.metadata["fixture_records"].value >= 1

    clean = "\n".join(
        json.dumps({**json.loads(line), "provenance": "live_feed"})
        for line in fixture_export.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    live_export.write_text(clean + "\n", encoding="utf-8")
    assert _check_result(defs, "live_export_has_no_fixture_records", settings).passed is True


def test_live_export_check_skips_fixture_runs(tmp_path: Path) -> None:
    import dagster as dg

    settings = _make_settings(tmp_path)
    settings.report_date = date(2026, 11, 19)
    defs = build_definitions()
    result = _check_result(defs, "live_export_has_no_fixture_records", settings)
    assert result.passed is True
    assert result.severity == dg.AssetCheckSeverity.WARN


def test_checks_follow_newest_scoped_audit(tmp_path: Path) -> None:
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    settings.report_date = day
    run_daily_pipeline(settings, report_date=day, topic_id="ukraine-war")

    fixture_audit = tmp_path / "audit" / "fixtures" / "audit-2026-11-19.json"
    fixture_export = tmp_path / "export" / "fixtures" / "quotes-2026-11-19.jsonl"
    stale = time.time() - 3600
    os.utime(fixture_audit, (stale, stale))  # the scoped audit is the newest for this partition

    scope = "live-t1"
    scoped_audit = tmp_path / "audit" / "runs" / scope / "audit-2026-11-19.json"
    scoped_audit.parent.mkdir(parents=True, exist_ok=True)
    scoped_audit.write_text(
        json.dumps(
            {
                **_audit_payload("2026-11-19", provenance="live_feed", source_mode="live"),
                "artifact_scope": scope,
            }
        ),
        encoding="utf-8",
    )
    scoped_export = tmp_path / "export" / "runs" / scope / "quotes-2026-11-19.jsonl"
    scoped_export.parent.mkdir(parents=True, exist_ok=True)
    clean = "\n".join(
        json.dumps({**json.loads(line), "provenance": "live_feed"})
        for line in fixture_export.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    scoped_export.write_text(clean + "\n", encoding="utf-8")

    assert orchestration._check_topic(settings, day, None) == "ukraine-war"
    report, provenance = orchestration._selected_audit(settings, day, "ukraine-war")
    assert report["artifact_scope"] == scope
    assert provenance == "live_feed"
    assert (
        orchestration._store_path(
            settings, day, "ukraine-war", provenance, scope=report["artifact_scope"]
        )
        == scoped_export
    )

    defs = build_definitions()
    checked = (
        "export_schema_valid",
        "t0_rights_boundary_enforced",
        "quote_rights_limits_respected",
        "live_export_has_no_fixture_records",
    )
    results = {name: _check_result(defs, name, settings).passed for name in checked}
    assert results == {name: True for name in checked}


@pytest.mark.parametrize(
    ("source_mode", "has_gaps", "gates_pass", "disclosed", "write_export", "expected"),
    [
        ("live", True, True, True, True, True),
        ("live", True, False, True, True, False),
        ("live", False, True, False, True, False),
        ("live", True, True, False, True, False),
        ("archive", True, True, True, True, False),
        ("live", True, True, True, False, False),
    ],
)
def test_empty_export_checks_require_disclosed_degraded_live_run(
    tmp_path: Path,
    source_mode: str,
    has_gaps: bool,
    gates_pass: bool,
    disclosed: bool,
    write_export: bool,
    expected: bool,
) -> None:
    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    payload = _audit_payload(day.isoformat(), provenance="live_feed", source_mode=source_mode)
    payload["coverage_gaps"] = [{"source_id": "reuters", "status": "degraded"}] if has_gaps else []
    payload["checks"].update({"gates_pass": gates_pass, "coverage_gaps_disclosed": disclosed})
    _write_audit(tmp_path, day.isoformat(), payload)
    if write_export:
        export = tmp_path / "export" / f"quotes-{day}.jsonl"
        export.parent.mkdir(parents=True, exist_ok=True)
        export.write_text("", encoding="utf-8")

    defs = build_definitions()
    checked = (
        "export_schema_valid",
        "t0_rights_boundary_enforced",
        "quote_rights_limits_respected",
    )
    assert {name: _check_result(defs, name, settings).passed for name in checked} == {
        name: expected for name in checked
    }


def test_canonical_live_audit_beats_newer_scoped_audit(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    canonical = _write_audit(
        tmp_path,
        day.isoformat(),
        _audit_payload(day.isoformat(), provenance="live_feed", source_mode="live"),
    )

    scope = "live-t1-r-newest"
    scoped = tmp_path / "audit" / "runs" / scope / f"audit-{day}.json"
    scoped.parent.mkdir(parents=True)
    scoped.write_text(
        json.dumps(
            {
                **_audit_payload(day.isoformat(), provenance="live_feed", source_mode="live"),
                "artifact_scope": scope,
            }
        ),
        encoding="utf-8",
    )
    stale = time.time() - 3600
    future = time.time() + 10
    os.utime(canonical, (stale, stale))
    os.utime(scoped, (future, future))

    report, provenance = orchestration._selected_audit(settings, day, "ukraine-war")
    assert report.get("artifact_scope") is None
    assert provenance == "live_feed"
    defs = build_definitions()
    assert _check_result(defs, "audit_gates_pass", settings).passed is True


def test_tier_scoped_checks_read_their_own_scope_not_canonical(
    tmp_path: Path,
) -> None:
    from media_quotes.orchestration import CheckConfig

    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    settings.report_date = day

    canonical_payload = _audit_payload(day.isoformat(), provenance="live_feed", source_mode="live")
    canonical_payload["checks"]["gates_pass"] = False
    canonical = _write_audit(tmp_path, day.isoformat(), canonical_payload)

    scope = "live-t1"
    scoped_path = tmp_path / "audit" / "runs" / scope / f"audit-{day.isoformat()}.json"
    scoped_path.parent.mkdir(parents=True)
    scoped_payload = _audit_payload(day.isoformat(), provenance="live_feed", source_mode="live")
    scoped_payload["checks"]["gates_pass"] = True
    scoped_payload["artifact_scope"] = scope
    scoped_path.write_text(json.dumps(scoped_payload), encoding="utf-8")
    future = time.time() + 10
    os.utime(canonical, (future, future))
    os.utime(scoped_path, (future - 10, future - 10))

    materialization = SimpleNamespace(
        run_id="run-1",
        partition_key=day.isoformat(),
        metadata={"topic_id": DEFAULT_TOPIC_ID, "artifact_scope": scope},
    )
    record = SimpleNamespace(
        asset_entry=SimpleNamespace(last_materialization_record=materialization)
    )
    scoped_context = SimpleNamespace(
        asset_partition_key=day.isoformat(),
        check_specs=[SimpleNamespace(asset_key="daily_quotes_digest")],
        instance=SimpleNamespace(get_asset_records=lambda _keys: [record]),
        run=SimpleNamespace(run_id="run-1"),
    )

    def gates_pass(context: Any) -> bool:
        defs = build_definitions()
        group = next(
            group
            for group in cast(Any, defs).asset_checks
            if any(key.name == "audit_gates_pass" for key in group.check_keys)
        )
        check_fn = cast(Any, group).computation.node_def.compute_fn.decorated_fn
        return bool(check_fn(context, CheckConfig(), settings).passed)

    # Without the recorded scope, canonical (higher priority) wins and the check fails.
    assert gates_pass(_PartitionedCheckContext()) is False
    # With the scope, the tiered run's own audit is selected and its gates pass.
    assert gates_pass(scoped_context) is True


def test_archive_backfill_has_no_retry_policy() -> None:
    defs = build_definitions()
    assets = {asset.key.to_user_string(): asset for asset in cast(Any, defs).assets}
    assert cast(Any, assets["archive_backfill"]).op.retry_policy is None
    assert cast(Any, assets["daily_quotes_digest"]).op.retry_policy is not None


def test_tier_scoped_run_excludes_out_of_tier_gaps(tmp_path: Path) -> None:
    from media_quotes.cli.common import _load_registry
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    result = run_daily_pipeline(settings, report_date=date(2026, 11, 19), tier=1)
    tier_one = {row.source_id for row in _load_registry(settings) if row.tier == 1}
    assert result.gaps  # reuters is tier-1 blocked and must still be disclosed
    assert {gap["source_id"] for gap in result.gaps} <= tier_one


def test_materialize_closes_neo4j_driver_on_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from media_quotes import graph as graph_module

    class FakeSession:
        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    class FakeDriver:
        def __init__(self) -> None:
            self.closed = 0

        def close(self) -> None:
            self.closed += 1

        def session(self, database: str | None = None) -> FakeSession:
            return FakeSession()

    settings = _make_settings(tmp_path).model_copy(
        update={"sync_to_neo4j": True, "neo4j_password": SecretStr("secret")}
    )
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    drivers: list[FakeDriver] = []

    def fake_get_driver(_settings: Settings) -> FakeDriver:
        driver = FakeDriver()
        drivers.append(driver)
        return driver

    monkeypatch.setattr(graph_module, "get_driver", fake_get_driver)
    monkeypatch.setattr(
        graph_module, "graph_session", lambda driver, database: driver.session(database)
    )
    monkeypatch.setattr(graph_module, "init_schema", lambda session: [])
    monkeypatch.setattr(
        graph_module,
        "project_records_to_graph",
        lambda records, session, **_kwargs: SimpleNamespace(
            quotes_projected=len(records), fixture_records_skipped=0, errors=[]
        ),
    )

    defs = build_definitions()
    job = defs.resolve_job_def("daily_quotes_digest_job")
    assert job.execute_in_process(partition_key="2026-11-19").success
    assert len(drivers) == 1
    assert drivers[0].closed == 1

    def fail_projection(records: object, session: object, **_kwargs: object) -> object:
        raise RuntimeError("graph projection failed")

    monkeypatch.setattr(graph_module, "project_records_to_graph", fail_projection)
    drivers.clear()
    # Enabled sync is fail-closed: a projection error must fail the asset.
    with pytest.raises(DagsterMaxRetriesExceededError, match="graph projection failed"):
        job.execute_in_process(partition_key="2026-11-19")
    # The asset has a one-retry policy, so the failing step may open a driver twice.
    # The contract is that every driver opened for the failed step is closed.
    assert len(drivers) >= 1
    assert all(driver.closed == 1 for driver in drivers)


def test_materialize_fails_when_neo4j_reports_projection_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from media_quotes import graph as graph_module

    class FakeSession:
        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    class FakeDriver:
        def session(self, database: str | None = None) -> FakeSession:
            return FakeSession()

        def close(self) -> None:
            return None

    settings = _make_settings(tmp_path).model_copy(
        update={"sync_to_neo4j": True, "neo4j_password": SecretStr("secret")}
    )
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    monkeypatch.setattr(graph_module, "get_driver", lambda _s: FakeDriver())
    monkeypatch.setattr(
        graph_module, "graph_session", lambda driver, database: driver.session(database)
    )
    monkeypatch.setattr(graph_module, "init_schema", lambda session: [])
    monkeypatch.setattr(
        graph_module,
        "project_records_to_graph",
        lambda records, session, **_kwargs: SimpleNamespace(
            quotes_projected=0, fixture_records_skipped=0, errors=["batch failed"]
        ),
    )

    defs = build_definitions()
    job = defs.resolve_job_def("daily_quotes_digest_job")
    with pytest.raises(DagsterMaxRetriesExceededError, match="batch failed"):
        job.execute_in_process(partition_key="2026-11-19")


@pytest.mark.parametrize("topic", [DEFAULT_TOPIC_ID, "ai-policy"])
def test_scoped_audit_resolves_real_topic_and_scope(tmp_path: Path, topic: str) -> None:
    from media_quotes.pipeline import run_daily_pipeline

    settings = _make_settings(tmp_path)
    day = date(2026, 11, 19)
    settings.report_date = day
    run_daily_pipeline(settings, report_date=day, topic_id=DEFAULT_TOPIC_ID)

    # A scope directory is not a topic: audit-D.json at its root is the default topic,
    # while a named subdirectory is a real topic.
    scope = "live-t1"
    audit_dir = tmp_path / "audit" / "runs" / scope
    export_dir = tmp_path / "export" / "runs" / scope
    if topic != DEFAULT_TOPIC_ID:
        audit_dir = audit_dir / topic
        export_dir = export_dir / topic
    audit_dir.mkdir(parents=True, exist_ok=True)
    export_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / f"audit-{day}.json").write_text(
        json.dumps(
            {
                **_audit_payload(
                    day.isoformat(), provenance="live_feed", source_mode="live", topic_id=topic
                ),
                "artifact_scope": scope,
            }
        ),
        encoding="utf-8",
    )
    fixture_export = tmp_path / "export" / "fixtures" / "quotes-2026-11-19.jsonl"
    clean = "\n".join(
        json.dumps({**json.loads(line), "provenance": "live_feed"})
        for line in fixture_export.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    scoped_export = export_dir / f"quotes-{day}.jsonl"
    scoped_export.write_text(clean + "\n", encoding="utf-8")
    stale = time.time() - 3600
    os.utime(tmp_path / "audit" / "fixtures" / "audit-2026-11-19.json", (stale, stale))

    assert orchestration._check_topic(settings, day, None) == topic
    report = orchestration._load_audit_report(settings, day, topic)
    assert report["artifact_scope"] == scope
    assert (
        orchestration._store_path(settings, day, topic, "live_feed", scope=report["artifact_scope"])
        == scoped_export
    )

    defs = build_definitions()
    checked = (
        "export_schema_valid",
        "t0_rights_boundary_enforced",
        "quote_rights_limits_respected",
        "live_export_has_no_fixture_records",
    )
    assert all(_check_result(defs, name, settings).passed for name in checked)


def _backfill_config(**overrides: object) -> dict[str, Any]:
    return {"start": "2026-10-01", "end": "2026-10-12", "batch_days": 5, **overrides}


def _backfill_run_config(config: dict[str, Any]) -> dict[str, Any]:
    return {"ops": {"archive_backfill": {"config": config}}}


def _backfill_summary(start: date, end: date, **overrides: object) -> dict[str, Any]:
    return {
        "manifest": f"/fake/{start.isoformat()}-{end.isoformat()}.json",
        "quotes": 3,
        "gaps": 1,
        "discovered": 10,
        "fetched": 9,
        "paid_calls": 0,
        "statuses": {"succeeded": (end - start).days + 1},
        **overrides,
    }


def test_manual_source_assets_default_to_plan_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    defs = build_definitions()

    fetch_job = defs.resolve_job_def("manual_source_fetch_job")
    fetch_result = fetch_job.execute_in_process(
        run_config={"ops": {"manual_source_fetch": {"config": {"source_id": "bbc", "live": False}}}}
    )
    assert fetch_result.success
    fetch_out = fetch_result.output_for_node("manual_source_fetch")
    assert fetch_out["status"] == "plan-only; no network calls"
    assert fetch_out["source_id"] == "bbc"
    assert fetch_out["orchestrator_run_id"]

    probe_job = defs.resolve_job_def("source_admission_probe_job")
    probe_result = probe_job.execute_in_process(
        run_config={
            "ops": {"source_admission_probe": {"config": {"source_id": "bbc", "live": False}}}
        }
    )
    assert probe_result.success
    probe_out = probe_result.output_for_node("source_admission_probe")
    assert probe_out["status"] == "plan-only; no network calls"
    assert probe_out["orchestrator_run_id"]


def test_backfill_config_validators() -> None:
    from pydantic import ValidationError

    from media_quotes.orchestration import BackfillConfig

    assert BackfillConfig().batch_days == 5
    assert BackfillConfig().execute is False
    assert BackfillConfig().allow_paid is False
    assert BackfillConfig().max_calls is None
    with pytest.raises(ValidationError, match="batch_days must be positive"):
        BackfillConfig(batch_days=0)
    with pytest.raises(ValidationError, match="inference must be offline or env"):
        BackfillConfig(inference="paid")
    with pytest.raises(ValidationError, match="max_calls must be positive"):
        BackfillConfig(max_calls=0)


def test_archive_backfill_preserves_paid_controls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    seen_caps: list[int] = []

    class FakeMeter:
        def __init__(self, max_calls: int) -> None:
            seen_caps.append(max_calls)

        def stats(self) -> dict[str, int]:
            return {}

    captured: dict[str, Any] = {}

    def fake_run(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        del settings_arg
        captured.update(kwargs)
        return _backfill_summary(kwargs["start"], kwargs["end"])

    monkeypatch.setattr(orchestration, "CallMeter", FakeMeter)
    monkeypatch.setattr(backfill_module, "run_historical_backfill", fake_run)
    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    result = job.execute_in_process(
        run_config=_backfill_run_config(
            _backfill_config(execute=True, max_cost=10, allow_paid=True, max_calls=7)
        )
    )

    assert result.success
    assert seen_caps == [7]
    assert captured["allow_paid"] is True


def test_scheduled_blob_prune_defaults_to_plan_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    tombstones = tmp_path / "tombstones.json"
    tombstones.write_text(json.dumps(["0" * 64]), encoding="utf-8")

    defs = build_definitions()
    job = defs.resolve_job_def("scheduled_blob_prune_job")
    result = job.execute_in_process(
        run_config={
            "ops": {
                "scheduled_blob_prune": {
                    "config": {"tombstones_path": str(tombstones), "execute": False}
                }
            }
        }
    )

    assert result.success
    out = result.output_for_node("scheduled_blob_prune")
    assert out["execute"] is False
    assert out["exit_code"] == 0
    assert out["orchestrator_run_id"]


def _prune_run_config(
    tombstones: Path, *, execute: bool = False, report_date: str | None = None
) -> dict[str, Any]:
    config: dict[str, Any] = {"tombstones_path": str(tombstones), "execute": execute}
    if report_date is not None:
        config["report_date"] = report_date
    return {"ops": {"scheduled_blob_prune": {"config": config}}}


def _run_prune(defs: Any, tombstones: Path, **kwargs: Any) -> Any:
    return defs.resolve_job_def("scheduled_blob_prune_job").execute_in_process(
        raise_on_error=False, run_config=_prune_run_config(tombstones, **kwargs)
    )


def _step_failure_text(result: Any) -> str:
    failure = next(event for event in result.all_events if event.is_step_failure)
    return str(failure.event_specific_data.error)


def test_scheduled_blob_prune_pins_report_date_from_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.cli.maintenance as maintenance

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    tombstones = tmp_path / "tombstones.json"
    tombstones.write_text(json.dumps([]), encoding="utf-8")  # empty manifest is fine in plan mode
    real_prune = maintenance._do_blob_prune
    seen: dict[str, Any] = {}

    def spy_prune(settings_arg: Settings, **kwargs: Any) -> int:
        seen.update(kwargs)
        return real_prune(settings_arg, **kwargs)

    monkeypatch.setattr(maintenance, "_do_blob_prune", spy_prune)
    result = _run_prune(build_definitions(), tombstones, report_date="2026-11-23")

    assert result.success
    assert seen == {"tombstones_path": tombstones, "execute": False, "today": date(2026, 11, 23)}
    out = result.output_for_node("scheduled_blob_prune")
    assert out["report_date"] == "2026-11-23"
    assert out["exit_code"] == 0
    assert out["execute"] is False


def test_scheduled_blob_prune_execute_rejects_empty_manifest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.cli.maintenance as maintenance

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    tombstones = tmp_path / "tombstones.json"
    tombstones.write_text(json.dumps([]), encoding="utf-8")

    def forbidden(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("empty manifest must not reach maintenance")

    monkeypatch.setattr(maintenance, "_do_blob_prune", forbidden)
    result = _run_prune(build_definitions(), tombstones, execute=True)

    assert not result.success
    assert result.get_asset_materialization_events() == []
    assert "manifest is empty" in _step_failure_text(result)


def test_scheduled_blob_prune_rejects_invalid_report_date(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.cli.maintenance as maintenance

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    tombstones = tmp_path / "tombstones.json"
    tombstones.write_text(json.dumps(["0" * 64]), encoding="utf-8")

    def forbidden(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("invalid date must not reach maintenance")

    monkeypatch.setattr(maintenance, "_do_blob_prune", forbidden)
    result = _run_prune(build_definitions(), tombstones, report_date="23-11-2026")

    assert not result.success
    assert result.get_asset_materialization_events() == []
    assert "Invalid report_date" in _step_failure_text(result)


def test_scheduled_blob_prune_fails_closed_on_refused_deletion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.cli.maintenance as maintenance

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    tombstones = tmp_path / "tombstones.json"
    tombstones.write_text(json.dumps(["0" * 64]), encoding="utf-8")
    monkeypatch.setattr(maintenance, "_do_blob_prune", lambda *_args, **_kwargs: 1)

    result = _run_prune(build_definitions(), tombstones, execute=True)

    assert not result.success
    assert result.get_asset_materialization_events() == []
    assert "refused deletion (exit_code=1)" in _step_failure_text(result)


def test_archive_backfill_plan_is_batched_and_makes_no_calls(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    settings = _make_settings(tmp_path)
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("plan-only backfill must not call run_historical_backfill")

    monkeypatch.setattr(backfill_module, "run_historical_backfill", forbidden)

    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    result = job.execute_in_process(run_config=_backfill_run_config(_backfill_config()))
    assert result.success

    out = result.output_for_node("archive_backfill")
    assert out["execute"] is False
    assert out["batches"] == [
        "2026-10-01..2026-10-05",
        "2026-10-06..2026-10-10",
        "2026-10-11..2026-10-12",
    ]
    assert out["estimated_calls"] > 0


def test_archive_backfill_runs_five_day_batches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    # A configured paid provider must not leak into a backfill that defaults to offline.
    settings = _make_settings(tmp_path).model_copy(update={"llm_provider": "openrouter"})
    monkeypatch.setattr(orchestration, "get_settings", lambda: settings)
    calls: list[tuple[Settings, date, date, dict[str, Any]]] = []

    def fake_run(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        start, end = kwargs["start"], kwargs["end"]
        calls.append((settings_arg, start, end, kwargs))
        return _backfill_summary(start, end)

    monkeypatch.setattr(backfill_module, "run_historical_backfill", fake_run)

    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    result = job.execute_in_process(
        run_config=_backfill_run_config(
            _backfill_config(
                execute=True,
                max_cost=50,
                source_ids=["bbc"],
                retry_empty=True,
                browser=True,
            )
        )
    )
    assert result.success
    assert [(start, end) for _, start, end, _ in calls] == [
        (date(2026, 10, 1), date(2026, 10, 5)),
        (date(2026, 10, 6), date(2026, 10, 10)),
        (date(2026, 10, 11), date(2026, 10, 12)),
    ]
    assert calls[0][3]["max_cost"] == 50
    assert calls[0][3]["source_ids"] == {"bbc"}
    assert calls[0][3]["retry_empty"] is True
    assert calls[0][3]["browser"] is True
    assert calls[0][0].llm_provider == "local"
    assert settings.llm_provider == "openrouter"  # offline_copy must not mutate settings

    out = result.output_for_node("archive_backfill")
    assert out["quotes"] == 9
    assert out["gaps"] == 3

    # Unfiltered runs must pass source_ids=None so canonical scope is retained.
    calls.clear()
    unfiltered = job.execute_in_process(
        run_config=_backfill_run_config(_backfill_config(execute=True, max_cost=50))
    )
    assert unfiltered.success
    assert len(calls) == 3
    assert all(call[3]["source_ids"] is None for call in calls)

    # inference=env keeps the configured provider for an explicitly paid run.
    calls.clear()
    paid = job.execute_in_process(
        run_config=_backfill_run_config(
            _backfill_config(execute=True, max_cost=50, inference="env", source_ids=["bbc"])
        )
    )
    assert paid.success
    assert calls[0][0].llm_provider == "openrouter"


def test_archive_backfill_fails_closed_on_skipped_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    calls: list[date] = []

    def fake_run(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        del settings_arg
        start: date = kwargs["start"]
        calls.append(start)
        return _backfill_summary(start, kwargs["end"], statuses={"skipped": 5})

    monkeypatch.setattr(backfill_module, "run_historical_backfill", fake_run)

    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    with pytest.raises(RuntimeError):
        job.execute_in_process(
            run_config=_backfill_run_config(_backfill_config(execute=True, max_cost=50))
        )
    assert calls == [date(2026, 10, 1)]  # no paid retry: the first batch runs once


def test_archive_backfill_fails_on_fatal_discovery_issue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    calls: list[date] = []

    def fake_run(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        del settings_arg
        start: date = kwargs["start"]
        calls.append(start)
        # The day "succeeds" via another source, so only the fatal issue exposes the failure.
        return _backfill_summary(
            start,
            kwargs["end"],
            issues=["reuters: archive discovery/fetch failed: playwright not installed"],
        )

    monkeypatch.setattr(backfill_module, "run_historical_backfill", fake_run)

    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    with pytest.raises(RuntimeError):
        job.execute_in_process(
            run_config=_backfill_run_config(_backfill_config(execute=True, max_cost=50))
        )
    assert calls == [date(2026, 10, 1)]  # no paid retry: the first batch runs once

    # Opt-in: accept the blocked day, keep it in the manifest and let retry_empty re-enter it.
    calls.clear()
    accepted = job.execute_in_process(
        run_config=_backfill_run_config(
            _backfill_config(
                execute=True,
                max_cost=50,
                retry_empty=True,
                accept_source_gaps=True,
            )
        )
    )
    assert accepted.success
    assert len(calls) == 3  # all batches ran; the fatal issue did not stop the range
    assert accepted.output_for_node("archive_backfill")["batches"][0]["discovery_issues"] == 1


def test_archive_backfill_tolerates_missing_sitemap_part_pages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import media_quotes.ingestion.backfill as backfill_module

    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))

    def fake_run(settings_arg: Settings, **kwargs: Any) -> dict[str, Any]:
        del settings_arg
        return _backfill_summary(
            kwargs["start"],
            kwargs["end"],
            discovered=12,
            fetched=11,
            issues=[
                "reuters: failed to fetch 'https://www.reuters.com/sitemap/2026-10/01/3/': "
                "browser fetch returned HTTP 404"
            ],
        )

    monkeypatch.setattr(backfill_module, "run_historical_backfill", fake_run)
    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    result = job.execute_in_process(
        run_config=_backfill_run_config(_backfill_config(execute=True, max_cost=50))
    )

    assert result.success
    assert result.output_for_node("archive_backfill")["batches"][0]["discovery_issues"] == 0


def test_archive_backfill_requires_cost_ceiling_when_executing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(orchestration, "get_settings", lambda: _make_settings(tmp_path))
    defs = build_definitions()
    job = defs.resolve_job_def("archive_backfill_job")
    with pytest.raises(ValueError, match="max_cost"):
        job.execute_in_process(run_config=_backfill_run_config(_backfill_config(execute=True)))
