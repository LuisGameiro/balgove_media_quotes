"""C4 — Dagster daily-partitioned orchestration wrapper (DEC-04).

The asset delegates domain work to the public ``run_daily_pipeline`` service, so the
CLI and Dagster use exactly the same T0-gated collection, verification, rendering and
audit path. Postgres persistence is opt-in via ``PERSIST_TO_POSTGRES=true`` or via the
asset run config.

Includes:
- Rich Dagster UI metadata (inline Markdown digest & audit previews, per-source coverage
  tables and artifact file links).
- Structured compute logging with secret redaction and trace correlation.
- Contract asset checks (`export_schema_valid`, `audit_gates_pass`, `coverage_gaps_disclosed`,
  `t0_rights_boundary_enforced`, `quote_rights_limits_respected`, `gold_set_thresholds_met`).
- Governance & evaluation assets (`gold_set_evaluation`, `retention_readiness_report`).
- Operational sensor (`review_queue_sla_sensor`).
"""

import hashlib
import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import dagster as dg

# define_asset_job returns this type; Dagster does not re-export it from the public namespace.
from dagster._core.definitions.unresolved_asset_job_definition import UnresolvedAssetJobDefinition
from pydantic import Field, field_validator

from .ai.metering import CallMeter, call_meter
from .config import DEFAULT_TOPIC_ID, Settings, get_settings
from .db.resources import DatabaseResourceHandle
from .enums import ACQUISITION_PROVENANCES, AcquisitionProvenance
from .observability import configure_observability, redact_sensitive, root_span
from .pipeline import DailyPipelineResult, run_daily_pipeline

PARTITION_START = "2026-10-01"
CODE_VERSION = "c4-daily-pipeline-v3"
COLLECTION_CODE_VERSION = "c4-collection-actions-v1"
GOVERNANCE_CODE_VERSION = "c4-governance-v1"
# Daily collection slots avoid the tier-1 six-hourly slots (00, 06, 12, 18).
# Tiered runs use scoped artifact paths, and the collection concurrency limit serializes them.
SCHEDULE_CRON = "0 7 * * *"
TIER1_SCHEDULE_CRON = "0 */6 * * *"
TIER2_SCHEDULE_CRON = "0 8 * * *"
TIER3_SCHEDULE_CRON = "0 9 * * *"
BLOB_PRUNE_PLAN_CRON = "30 4 * * *"
# Five-field Dagster equivalent of the owner's "0 5 * * * 1" shorthand (Monday 05:00 UTC).
BLOB_PRUNE_EXECUTE_CRON = "0 5 * * 1"
SCHEDULE_TIMEZONE = "UTC"

_OBSERVABILITY_CONFIGURED = False

_SOURCE_MODES = frozenset({"fixtures", "blobs", "live"})
_LIVE_PROVENANCES = frozenset({"live_feed", "manual_sample"})

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _clean_slug(val: str | None, default: str) -> str:
    candidate = str(val or default).strip()
    if not _SLUG_RE.match(candidate):
        raise ValueError(f"Invalid topic/gold-set slug: {candidate!r}")
    return candidate


def _context_run_key(context: dg.AssetExecutionContext) -> str:
    """Stable identity for this run; distinct across same-day tier-1 executions."""
    key = getattr(context, "run_key", None)
    if not key:
        try:  # real runs expose the Dagster run; direct invocation has none
            dagster_run = context.run
            key = getattr(dagster_run, "run_key", None) or dagster_run.run_id
        except Exception:
            key = ""
    return str(key or "")


def _dagster_run_id(context: dg.AssetExecutionContext) -> str:
    """Read the real Dagster run id without the deprecated context.run_id property."""
    try:
        return str(context.run.run_id)
    except Exception:  # direct asset invocation has no run
        return ""


def _pipeline_run_id(
    report_date: date, topic: str, source_mode: str, tier: int | None, run_key: str
) -> str:
    """Build a pipeline run id; tiered runs add a stable run-key hash to stay distinct."""
    base = f"dagster-{report_date.isoformat()}-{topic}-{source_mode}"
    if tier is None:
        return base
    suffix = hashlib.sha256(run_key.encode("utf-8")).hexdigest()[:8]
    return f"{base}-t{tier}-{suffix}"


class DailyPipelineConfig(dg.Config):
    """Run config exposed to Dagster; no source rights are changed by this config."""

    dry_run: bool = False
    persist_to_postgres: bool | None = None
    topic_id: str | None = None
    source_mode: str = "fixtures"
    tier: int | None = None

    @field_validator("tier")
    @classmethod
    def _validate_tier(cls, value: int | None) -> int | None:
        if value is not None and value not in {1, 2, 3, 4, 5}:
            raise ValueError("tier must be one of 1, 2, 3, 4, 5")
        return value

    @field_validator("source_mode")
    @classmethod
    def _validate_source_mode(cls, value: str) -> str:
        if value not in _SOURCE_MODES:
            raise ValueError(
                f"unsupported source_mode {value!r}; expected one of {sorted(_SOURCE_MODES)}"
            )
        return value


class BackfillConfig(dg.Config):
    """Run config for the batched archive backfill; executing requires explicit opt-in."""

    start: str | None = None
    end: str | None = None
    batch_days: int = 5
    execute: bool = False
    max_cost: float | None = None
    topic_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)
    retry_empty: bool = False
    retry_partial: bool = False
    browser: bool = False
    inference: str = "offline"
    accept_source_gaps: bool = False
    allow_paid: bool = False
    max_calls: int | None = None

    @field_validator("batch_days")
    @classmethod
    def _validate_batch_days(cls, value: int) -> int:
        if value < 1:
            raise ValueError("batch_days must be positive")
        return value

    @field_validator("inference")
    @classmethod
    def _validate_inference(cls, value: str) -> str:
        if value not in {"offline", "env"}:
            raise ValueError("inference must be offline or env")
        return value

    @field_validator("max_calls")
    @classmethod
    def _validate_max_calls(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("max_calls must be positive when set")
        return value


class SourceActionConfig(dg.Config):
    """Operator action on one source; live network work requires ``live: true``."""

    source_id: str
    topic_id: str | None = None
    live: bool = False
    limit: int = Field(default=10, gt=0)


class BlobPruneConfig(dg.Config):
    """Tombstone-gated blob prune; deletions require ``execute: true``."""

    tombstones_path: str
    execute: bool = False
    report_date: str | None = None


class CheckConfig(dg.Config):
    """Topic used by the asset under check; mirrors DailyPipelineConfig.topic_id.

    Dagster does not expose the asset's materialization metadata to a check, so when a
    check is executed on its own it must be given the same topic as the asset run it
    validates. Without it the configured default topic is assumed.
    """

    topic_id: str | None = None


class GoldSetCheckConfig(dg.Config):
    """Gold set and report date whose evaluation report this check validates."""

    gold_set: str = "live-feed-v3"
    report_date: str | None = None


class GoldSetEvalConfig(dg.Config):
    """Run config for on-demand gold-set evaluation."""

    gold_set: str = "live-feed-v3"
    report_date: str | None = None
    full: bool = True


@dg.resource
def settings_resource(_: dg.InitResourceContext) -> Settings:
    """Injectable settings resource; avoids hidden module-level configuration calls."""
    return get_settings()


@dg.resource
def database_resource(_: dg.InitResourceContext) -> DatabaseResourceHandle:
    """Database session factory resource with engine disposal owned by the service."""
    from .pipeline import _default_session_context

    return DatabaseResourceHandle(_default_session_context)


def _audit_roots(
    settings: Settings, provenance: AcquisitionProvenance | None = None
) -> tuple[Path, ...]:
    """Audit roots: canonical live, fixtures, then each scoped runs tree."""
    fixture_root = settings.audit_dir / "fixtures"
    if provenance == "fixture":
        return (fixture_root,)
    runs_root = settings.audit_dir / "runs"
    scoped = (
        tuple(sorted(sub for sub in runs_root.iterdir() if sub.is_dir()))
        if runs_root.is_dir()
        else ()
    )
    return (settings.audit_dir, fixture_root, *scoped)


def _audit_candidates(
    settings: Settings,
    report_date: date,
    provenance: AcquisitionProvenance | None = None,
    *,
    scope: str | None = None,
) -> list[tuple[int, int, Path, str]]:
    """(priority, mtime_ns, path, topic) for every audit of a date; live beats fixture on a tie."""
    name = f"audit-{report_date.isoformat()}.json"
    found: list[tuple[int, int, Path, str]] = []
    roots = (settings.audit_dir / "runs" / scope,) if scope else _audit_roots(settings, provenance)
    for root in roots:
        if not root.is_dir():
            continue
        priority = (
            0
            if root == settings.audit_dir / "fixtures"
            else (2 if root == settings.audit_dir else 1)
        )
        candidates = [(root / name, DEFAULT_TOPIC_ID)]
        candidates.extend(
            (sub / name, sub.name)
            for sub in sorted(root.iterdir())
            if sub.is_dir() and sub.name not in {"fixtures", "runs"}
        )
        found.extend(
            (priority, path.stat().st_mtime_ns, path, topic)
            for path, topic in candidates
            if path.is_file()
        )
    return found


def _load_audit_report(
    settings: Settings,
    report_date: date,
    topic_id: str | None = None,
    provenance: AcquisitionProvenance | None = None,
    *,
    scope: str | None = None,
) -> dict[str, Any]:
    """Load the newest matching audit, preferring the given scope over priority/mtime."""
    safe_topic = _clean_slug(topic_id, settings.active_topic)

    def matching(only_scope: str | None) -> list[tuple[int, int, Path]]:
        return [
            (priority, mtime_ns, path)
            for priority, mtime_ns, path, topic in _audit_candidates(
                settings, report_date, provenance, scope=only_scope
            )
            if topic == safe_topic
        ]

    candidates = matching(scope)
    if not candidates and scope:
        candidates = matching(None)
    if not candidates:
        return {}
    newest = max(candidates, key=lambda item: (item[0], item[1]))[2]
    return cast(dict[str, Any], json.loads(newest.read_text(encoding="utf-8")))


def _provenance_from_report(report: dict[str, Any]) -> AcquisitionProvenance:
    """Derive acquisition provenance from the selected audit report."""
    value = report.get("provenance")
    return value if value in _LIVE_PROVENANCES else "fixture"


def _selected_audit(
    settings: Settings,
    report_date: date,
    topic_id: str | None,
    *,
    scope: str | None = None,
) -> tuple[dict[str, Any], AcquisitionProvenance]:
    """Return the selected audit report and its provenance (scope wins over priority)."""
    report = _load_audit_report(settings, report_date, topic_id, scope=scope)
    return report, _provenance_from_report(report)


def _empty_live_export_allowed(
    report: Mapping[str, Any], provenance: AcquisitionProvenance
) -> bool:
    checks = report.get("checks", {})
    return bool(
        report.get("source_mode") == "live"
        and provenance in _LIVE_PROVENANCES
        and report.get("coverage_gaps")
        and checks.get("gates_pass") is True
        and checks.get("coverage_gaps_disclosed") is True
    )


def _store_path(
    settings: Settings,
    report_date: date,
    topic_id: str | None = None,
    provenance: AcquisitionProvenance = "fixture",
    scope: str | None = None,
) -> Path:
    """Resolve the export path for the topic/scope the partition actually ran with."""
    from .processing.export import local_store_path

    safe_topic = _clean_slug(topic_id, settings.active_topic)
    return local_store_path(
        settings.export_dir,
        report_date,
        topic_id=safe_topic,
        provenance=provenance,
        scope=scope,
    )


def _check_topic(
    settings: Settings,
    report_date: date,
    requested: str | None,
    provenance: AcquisitionProvenance | None = None,
) -> str:
    """Pick the topic of the newest audit (including scoped runs) when unspecified."""
    if requested:
        return _clean_slug(requested, settings.active_topic)
    candidates = _audit_candidates(settings, report_date, provenance)
    if candidates:
        return max(candidates, key=lambda item: (item[0], item[1]))[3]
    return settings.active_topic


def _check_materialization_metadata(
    context: dg.AssetCheckExecutionContext,
) -> Iterator[Mapping[str, Any]]:
    """Yield metadata from the materialization this check accompanies, if any."""
    try:
        asset_key = next(iter(context.check_specs)).asset_key
        records = context.instance.get_asset_records([asset_key])
        run_id = str(getattr(getattr(context, "run", None), "run_id", "") or "")
        partition_key = getattr(context, "partition_key", None)
        for record in records:
            materialization = record.asset_entry.last_materialization_record
            if materialization is None:
                continue
            if run_id and str(materialization.run_id) != run_id:
                continue
            if partition_key and getattr(materialization, "partition_key", None) != partition_key:
                continue
            yield cast("Mapping[str, Any]", getattr(materialization, "metadata", {}))
    except Exception:
        return


def _check_topic_for_context(
    context: dg.AssetCheckExecutionContext,
    settings: Settings,
    report_date: date,
    requested: str | None,
) -> str:
    """Prefer the topic recorded by the materialization this check accompanies."""
    if requested:
        return _clean_slug(requested, settings.active_topic)
    for metadata in _check_materialization_metadata(context):
        topic_metadata = metadata.get("topic_id")
        topic_value = getattr(topic_metadata, "value", topic_metadata)
        if topic_value:
            return _clean_slug(str(topic_value), settings.active_topic)
    return _check_topic(settings, report_date, requested)


def _check_scope_for_context(context: dg.AssetCheckExecutionContext) -> str | None:
    """Prefer the artifact scope recorded by the materialization this check accompanies."""
    for metadata in _check_materialization_metadata(context):
        scope_metadata = metadata.get("artifact_scope")
        scope_value = getattr(scope_metadata, "value", scope_metadata)
        if scope_value:
            return str(scope_value)
    return None


def _context_partition_key(context: dg.AssetCheckExecutionContext) -> str | None:
    """Read the partition from any AssetCheckContext variant Dagster may expose."""
    for attribute in ("asset_partition_key", "partition_key"):
        try:
            value = getattr(context, attribute, None)
            if isinstance(value, str) and value:
                return value
        except (AttributeError, KeyError, IndexError, TypeError):
            continue
    try:
        keys = getattr(context, "asset_partition_keys", None)
        if keys:
            return next(iter(keys), None)
    except (AttributeError, KeyError, IndexError, TypeError):
        pass
    return None


def _check_date(
    context: dg.AssetCheckExecutionContext, settings: Settings, topic_id: str | None = None
) -> date:
    del topic_id
    partition_key = _context_partition_key(context)
    if partition_key:
        try:
            return date.fromisoformat(partition_key)
        except ValueError:
            pass
    return settings.report_date


def _build_coverage_table(coverage: Sequence[dict[str, Any]]) -> dg.TableMetadataValue:
    """Render per-source T0 & coverage rows as a rich Dagster UI table."""
    schema = dg.TableSchema(
        columns=[
            dg.TableColumn("source_id", "string", description="Source identifier"),
            dg.TableColumn("status", "string", description="ok | degraded | blocked"),
            dg.TableColumn("mandatory", "bool", description="Tier-1 mandatory source"),
            dg.TableColumn("discovered", "int", description="Discovered articles in window"),
            dg.TableColumn("quotes", "int", description="Verified quotes published"),
            dg.TableColumn("gap_reason", "string", description="T0 or operational gap reason"),
        ]
    )
    records = [
        dg.TableRecord(
            {
                "source_id": str(row.get("source_id", "")),
                "status": str(row.get("status", "")),
                "mandatory": bool(row.get("mandatory", False)),
                "discovered": int(row.get("discovered", 0)),
                "quotes": int(row.get("quotes", 0)),
                "gap_reason": str(row.get("gap_reason") or "none"),
            }
        )
        for row in coverage
    ]
    return dg.MetadataValue.table(records=records, schema=schema)


def _log_pipeline_events(context: dg.AssetExecutionContext, result: DailyPipelineResult) -> None:
    """Emit structured, secret-redacted stage summaries into Dagster compute logs."""
    blocked_mandatory = sorted(
        {str(gap.get("source_id")) for gap in result.gaps if gap.get("mandatory")}
    )
    summary_payload = redact_sensitive(
        None,
        "info",
        {
            "run_id": result.run_id,
            "topic_id": result.topic_id,
            "report_date": result.report_date.isoformat(),
            "status": result.status,
            "quotes_verified": len(result.records),
            "rejected_total": result.rejected_total,
            "coverage_sources": len(result.coverage),
            "coverage_gaps": len(result.gaps),
            "blocked_mandatory": blocked_mandatory,
            "persistence": dict(result.persistence),
        },
    )
    context.log.info(f"Daily pipeline summary: {json.dumps(summary_payload, sort_keys=True)}")
    if blocked_mandatory:
        sources_csv = ", ".join(blocked_mandatory)
        context.log.warning(
            f"T0 rights gate active for mandatory sources: {sources_csv} "
            "(replayed from synthetic fixtures or disclosed as coverage gaps)."
        )


def _retention_health(settings: Settings, database: DatabaseResourceHandle) -> dict[str, Any]:
    """Read physical partitions and live safety measurements from PostgreSQL."""
    if not settings.persist_to_postgres:
        return {
            "partition_months": [],
            "default_partition_rows": 0,
            "default_partition_months": [],
            "longest_txn_seconds": 0.0,
            "index_bloat_ratio": None,
        }
    from .db.repository import (
        audit_partition_health,
        measure_index_bloat_ratio,
        measure_longest_transaction_seconds,
    )

    with database.context()(settings) as session:
        return {
            **audit_partition_health(session),
            "longest_txn_seconds": measure_longest_transaction_seconds(session),
            "index_bloat_ratio": measure_index_bloat_ratio(session),
        }


def _observed_retention_months(settings: Settings, database: DatabaseResourceHandle) -> list[date]:
    """Compatibility helper returning physical partition months only."""
    return list(_retention_health(settings, database)["partition_months"])


@dataclass(frozen=True)
class _DefinitionsContext:
    """Shared inputs for the definition builders; keeps Dagster setup lazy."""

    runtime_settings: Settings
    partitions_def: dg.DailyPartitionsDefinition
    schedule_status: dg.DefaultScheduleStatus
    sensor_status: dg.DefaultSensorStatus
    job_resource_defs: Mapping[str, dg.ResourceDefinition]


@dataclass(frozen=True)
class _AssetsBundle:
    daily_quotes_digest: dg.AssetsDefinition
    archive_backfill: dg.AssetsDefinition
    manual_source_fetch: dg.AssetsDefinition
    source_admission_probe: dg.AssetsDefinition
    scheduled_blob_prune: dg.AssetsDefinition
    gold_set_evaluation: dg.AssetsDefinition
    retention_readiness_report: dg.AssetsDefinition

    def as_list(self) -> list[dg.AssetsDefinition]:
        return [
            self.daily_quotes_digest,
            self.archive_backfill,
            self.manual_source_fetch,
            self.source_admission_probe,
            self.scheduled_blob_prune,
            self.gold_set_evaluation,
            self.retention_readiness_report,
        ]


@dataclass(frozen=True)
class _JobsBundle:
    job: UnresolvedAssetJobDefinition
    backfill_job: UnresolvedAssetJobDefinition
    source_fetch_job: UnresolvedAssetJobDefinition
    source_probe_job: UnresolvedAssetJobDefinition
    prune_job: UnresolvedAssetJobDefinition
    governance_job: UnresolvedAssetJobDefinition

    def as_list(self) -> list[UnresolvedAssetJobDefinition]:
        return [
            self.job,
            self.backfill_job,
            self.source_fetch_job,
            self.source_probe_job,
            self.prune_job,
            self.governance_job,
        ]


def _build_assets(ctx: _DefinitionsContext) -> _AssetsBundle:
    """Build the seven domain assets; their names are part of the Dagster contract."""
    partitions_def = ctx.partitions_def

    @dg.asset(
        partitions_def=partitions_def,
        code_version=CODE_VERSION,
        name="daily_quotes_digest",
        group_name="media_quotes",
        owners=["team:Balgove Innovations"],
        tags={"domain": "media_quotes", "mode": "rights-gated"},
        description=(
            "Daily T0-gated quote collection, verification, digest and audit output. "
            "Supports fixture replay and rights-cleared live/blob collection; the source_mode "
            "is chosen per run and the schedules request live collection."
        ),
        retry_policy=dg.RetryPolicy(max_retries=1, delay=2),  # transient live fetch failures only
    )
    @root_span("media_quotes.dagster.daily_quotes_digest")
    def daily_quotes_digest(
        context: dg.AssetExecutionContext,
        config: DailyPipelineConfig,
        settings: dg.ResourceParam[Settings],
        database: dg.ResourceParam[DatabaseResourceHandle],
    ) -> dict[str, Any]:
        app_settings = settings
        report_date = date.fromisoformat(context.partition_key)
        active_topic = _clean_slug(config.topic_id, app_settings.active_topic)
        context.log.info(
            f"Starting daily_quotes_digest for partition {report_date.isoformat()} "
            f"(topic={active_topic}, dry_run={config.dry_run})"
        )
        result: DailyPipelineResult = run_daily_pipeline(
            app_settings,
            report_date=report_date,
            run_id=_pipeline_run_id(
                report_date,
                active_topic,
                config.source_mode,
                config.tier,
                _context_run_key(context),
            ),
            dry_run=config.dry_run,
            pipeline="dagster-tier1" if config.tier == 1 else "dagster-daily",
            topic_id=config.topic_id,
            persist_to_postgres=config.persist_to_postgres,
            session_context=database.context(),
            source_mode=config.source_mode,
            tier=config.tier,
        )
        _log_pipeline_events(context, result)
        if result.status == "failed":
            raise dg.Failure(
                f"Daily pipeline failed for {report_date.isoformat()} (topic={active_topic}): "
                f"run_id={result.run_id}",
                metadata={"status": result.status, "run_id": result.run_id},
            )
        if result.dry_run:
            summary = {
                "run_id": result.run_id,
                "topic_id": result.topic_id,
                "report_date": result.report_date.isoformat(),
                "dry_run": True,
                "quotes": len(result.records),
                "gaps": len(result.gaps),
                "status": "dry-run",
            }
            context.add_output_metadata(summary)
            return summary

        audit_report, _ = _selected_audit(
            app_settings, report_date, result.topic_id, scope=result.artifact_scope
        )
        checks: dict[str, Any] = audit_report.get("checks", {})
        digest_md = (
            result.digest_path.read_text(encoding="utf-8")
            if result.digest_path and result.digest_path.is_file()
            else ""
        )
        audit_md = (
            result.audit_md_path.read_text(encoding="utf-8")
            if result.audit_md_path and result.audit_md_path.is_file()
            else ""
        )

        metadata: dict[str, Any] = {
            "run_id": result.run_id,
            "topic_id": result.topic_id,
            "artifact_scope": result.artifact_scope,
            "report_date": result.report_date.isoformat(),
            "quotes": len(result.records),
            "coverage": len(result.coverage),
            "gaps": len(result.gaps),
            "rejected": result.rejected_total,
            "status": result.status,
            "gates_pass": bool(checks.get("gates_pass", False)),
            "digest_path": dg.MetadataValue.path(str(result.digest_path or "")),
            "export_path": dg.MetadataValue.path(str(result.store_path or "")),
            "logs_path": dg.MetadataValue.path(str(result.logs_path or "")),
            "audit_json_path": dg.MetadataValue.path(str(result.audit_json_path or "")),
            "audit_md_path": dg.MetadataValue.path(str(result.audit_md_path or "")),
            "coverage_table": _build_coverage_table(result.coverage),
            **checks,
        }
        if digest_md:
            metadata["digest_preview"] = dg.MetadataValue.md(digest_md)
        if audit_md:
            metadata["audit_report_preview"] = dg.MetadataValue.md(audit_md)

        if app_settings.sync_to_neo4j and not config.dry_run and result.records:
            g_driver = None
            try:
                from .graph import get_driver, graph_session, init_schema, project_records_to_graph

                g_driver = get_driver(app_settings)
                with graph_session(g_driver, app_settings.neo4j_database) as g_sess:
                    init_schema(g_sess)
                    g_stats = project_records_to_graph(
                        result.records,
                        g_sess,
                        allow_fixtures=False,
                        topic_id=result.topic_id,
                        provenance=str(result.provenance),
                        scope=f"dagster-{_context_run_key(context)}",
                        report_date=result.report_date,
                        run_id=str(getattr(getattr(context, "run", None), "run_id", "") or ""),
                    )
                if g_stats.errors:
                    raise RuntimeError("Neo4j sync failed: " + "; ".join(g_stats.errors))
                metadata["neo4j_quotes_projected"] = g_stats.quotes_projected
                metadata["neo4j_fixture_records_skipped"] = g_stats.fixture_records_skipped
            except Exception as g_err:
                # Enabled sync is mandatory: a projection failure must fail the asset.
                context.log.error(f"Neo4j sync failed: {g_err}")
                metadata["neo4j_sync_error"] = str(g_err)
                raise RuntimeError(f"Neo4j sync failed: {g_err}") from g_err
            finally:
                if g_driver is not None:
                    g_driver.close()

        context.add_output_metadata(metadata)
        return {
            "run_id": result.run_id,
            "topic_id": result.topic_id,
            "report_date": result.report_date.isoformat(),
            "quotes": len(result.records),
            "coverage": len(result.coverage),
            "gaps": len(result.gaps),
            "rejected": result.rejected_total,
            "status": result.status,
            "gates_pass": bool(checks.get("gates_pass", False)),
            "export_path": str(result.store_path or ""),
            "logs_path": str(result.logs_path or ""),
            "audit_json_path": str(result.audit_json_path or ""),
            **checks,
        }

    @dg.asset(
        code_version=CODE_VERSION,
        name="archive_backfill",
        group_name="media_quotes",
        owners=["team:Balgove Innovations"],
        tags={"domain": "media_quotes", "work": "archive_backfill", "mode": "rights-gated"},
        description=(
            "Batched archive backfill over an explicit date range. Every batch delegates to the "
            "same rights-gated historical backfill used by `mq backfill`. Off by default: "
            "execute=true and a positive max_cost are required to make network calls."
        ),
    )
    def archive_backfill(
        context: dg.AssetExecutionContext,
        config: BackfillConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dict[str, Any]:
        from .cli.common import (
            _ARTICLES_PER_HOUR,
            _ARTICLES_PER_SOURCE_DAY,
            _CALLS_PER_ARTICLE,
            _MAX_BACKFILL_DAYS,
            _PRICE_PER_CALL,
        )
        from .cli.ops import _resolve_backfill_rows
        from .ingestion.backfill import run_historical_backfill
        from .risk_controls import estimate_backfill

        app_settings = settings
        try:
            start = (
                date.fromisoformat(config.start) if config.start else app_settings.backfill_start
            )
            end = date.fromisoformat(config.end) if config.end else app_settings.report_date
        except ValueError as exc:
            raise ValueError("start and end must be YYYY-MM-DD") from exc
        if end < start:
            raise ValueError("end must not precede start")
        span_days = (end - start).days + 1
        if span_days > _MAX_BACKFILL_DAYS:
            raise ValueError(f"backfill span exceeds the {_MAX_BACKFILL_DAYS}-day limit")

        batch_ranges: list[tuple[date, date]] = []
        cursor = start
        while cursor <= end:
            batch_end = min(cursor + timedelta(days=config.batch_days - 1), end)
            batch_ranges.append((cursor, batch_end))
            cursor = batch_end + timedelta(days=1)
        range_labels = [f"{s.isoformat()}..{e.isoformat()}" for s, e in batch_ranges]
        source_ids = sorted({sid.strip() for sid in config.source_ids if sid.strip()}) or None
        requested_ids = set(source_ids) if source_ids else None
        rows = _resolve_backfill_rows(app_settings, requested_ids)

        if not config.execute:
            estimate = estimate_backfill(
                articles_per_source_day=_ARTICLES_PER_SOURCE_DAY,
                sources=max(1, len(rows)),
                days=span_days,
                calls_per_article=_CALLS_PER_ARTICLE,
                price_per_call=_PRICE_PER_CALL,
                articles_per_hour=_ARTICLES_PER_HOUR,
            )
            plan = {
                "execute": False,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "batch_days": config.batch_days,
                "batches": range_labels,
                "estimated_calls": estimate.calls,
                "estimated_cost": estimate.cost,
            }
            context.log.info(
                f"Archive backfill plan (no network): {json.dumps(plan, sort_keys=True)}"
            )
            context.add_output_metadata(
                {
                    "execute": False,
                    "status": "plan-only; no network calls",
                    "batches": len(range_labels),
                    "plan": dg.MetadataValue.json(plan),
                }
            )
            return plan

        if config.max_cost is None or config.max_cost <= 0 or not math.isfinite(config.max_cost):
            raise ValueError("max_cost must be positive and finite when execute=true")
        if config.allow_paid and not config.max_calls:
            raise ValueError("allow_paid requires a positive max_calls")
        meter = CallMeter(config.max_calls) if config.allow_paid and config.max_calls else None
        effective_settings = (
            app_settings.offline_copy() if config.inference == "offline" else app_settings
        )
        batches: list[dict[str, Any]] = []
        for batch_start, batch_end in batch_ranges:
            with call_meter(meter):
                summary = run_historical_backfill(
                    effective_settings,
                    start=batch_start,
                    end=batch_end,
                    max_cost=config.max_cost,
                    topic_id=config.topic_id,
                    # Unfiltered runs must keep canonical scope; resolved rows would narrow it.
                    source_ids=requested_ids,
                    retry_empty=config.retry_empty,
                    retry_partial=config.retry_partial,
                    browser=config.browser,
                    allow_paid=config.allow_paid,
                    orchestrator_run_id=_dagster_run_id(context),
                )
            statuses = {str(k): int(v) for k, v in summary.get("statuses", {}).items()}
            batch = {
                "range": f"{batch_start.isoformat()}..{batch_end.isoformat()}",
                "manifest": str(summary.get("manifest", "")),
                "quotes": int(summary.get("quotes", 0)),
                "gaps": int(summary.get("gaps", 0)),
                "discovered": int(summary.get("discovered", 0)),
                "fetched": int(summary.get("fetched", 0)),
                "paid_calls": int(summary.get("paid_calls", 0)),
                "call_stats": dict(summary.get("call_stats", {})),
                "orchestrator_run_id": str(summary.get("orchestrator_run_id", "")),
                "statuses": statuses,
            }
            batches.append(batch)
            counts = {k: batch[k] for k in ("quotes", "gaps", "discovered", "fetched")}
            context.log.info(
                f"Archive backfill batch {batch['range']}: {json.dumps(counts, sort_keys=True)}"
            )
            issues = [str(issue) for issue in summary.get("issues", [])]
            if issues:
                context.log.warning(
                    f"Archive backfill batch {batch['range']} issues: {'; '.join(issues[:5])}"
                )
            # A blocked or missing sitemap *page* is a normal gap: the manifest records it and
            # the day's status carries it. Only source-wide discovery breakdowns are fatal.
            fatal_markers = (
                "archive discovery/fetch failed",
                " rejected: ",
                "sitemap limit (",
            )
            fatal = [issue for issue in issues if any(marker in issue for marker in fatal_markers)]
            batch["discovery_issues"] = len(fatal)
            if fatal:
                message = f"Archive backfill batch {batch['range']} discovery failed: {fatal[0]}"
                if config.accept_source_gaps:
                    context.log.warning(
                        f"{message} (accepted; re-run with retry_empty=true to collect it later)"
                    )
                else:
                    raise RuntimeError(message)
            incomplete = {k: v for k, v in statuses.items() if k in {"pending", "skipped"}}
            if incomplete:
                raise RuntimeError(
                    f"Archive backfill batch {batch['range']} incomplete: {incomplete}"
                )

        totals: dict[str, Any] = {
            "quotes": sum(batch["quotes"] for batch in batches),
            "gaps": sum(batch["gaps"] for batch in batches),
            "discovered": sum(batch["discovered"] for batch in batches),
            "fetched": sum(batch["fetched"] for batch in batches),
            "paid_calls": sum(batch["paid_calls"] for batch in batches),
        }
        call_stats: dict[str, int] = {}
        for batch in batches:
            raw_stats = cast("dict[str, int]", batch.get("call_stats") or {})
            for key, value in raw_stats.items():
                call_stats[key] = call_stats.get(key, 0) + int(value)
        totals["call_stats"] = call_stats
        context.add_output_metadata(
            {
                "execute": True,
                "batches": len(batches),
                **totals,
                "per_batch": dg.MetadataValue.json(batches),
                "manifests": dg.MetadataValue.json([b["manifest"] for b in batches]),
            }
        )
        return {"execute": True, "batches": batches, **totals}

    @dg.asset(
        code_version=COLLECTION_CODE_VERSION,
        name="manual_source_fetch",
        group_name="media_quotes_collection",
        owners=["team:Balgove Innovations"],
        tags={
            "domain": "media_quotes",
            "work": "live_collection",
            "collection": "media_quotes",
        },
        description="One-source live fetch; defaults to a plan with no network calls.",
    )
    def manual_source_fetch(
        context: dg.AssetExecutionContext,
        config: SourceActionConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dict[str, Any]:
        from .adapters import BlobCache
        from .cli.common import _load_registry
        from .ingestion.fetch import fetch_policy_from
        from .ingestion.live import collect_live_source
        from .source_configs import load_source_config
        from .topics import load_topic_pack

        topic_id = config.topic_id or DEFAULT_TOPIC_ID
        row = next(
            (item for item in _load_registry(settings) if item.source_id == config.source_id),
            None,
        )
        if row is None:
            raise ValueError(f"unknown source_id {config.source_id!r}")
        source_config = load_source_config(config.source_id, settings.sources_dir)
        feed_url = source_config.discovery_feed_url(topic_id) or row.feed_url
        plan = {
            "source_id": config.source_id,
            "topic_id": topic_id,
            "feed_url": feed_url,
            "live": config.live,
            "orchestrator_run_id": _dagster_run_id(context),
        }
        context.add_output_metadata(plan)
        if not config.live:
            return {**plan, "status": "plan-only; no network calls", "articles": 0}
        result = collect_live_source(
            row,
            feed_url=feed_url,
            policy=fetch_policy_from(settings),
            topic_pack=load_topic_pack(topic_id, settings.topics_dir),
            cache=BlobCache(settings.blob_dir),
            source_config=source_config,
            limit=config.limit,
        )
        return {
            **plan,
            "status": result.route,
            "articles": len(result.articles),
            "errors": list(result.errors),
        }

    @dg.asset(
        code_version=COLLECTION_CODE_VERSION,
        name="source_admission_probe",
        group_name="media_quotes_collection",
        owners=["team:Balgove Innovations"],
        tags={
            "domain": "media_quotes",
            "work": "live_collection",
            "collection": "media_quotes",
        },
        description="Admission probe for one source; a probe never grants rights.",
    )
    def source_admission_probe(
        context: dg.AssetExecutionContext,
        config: SourceActionConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dict[str, Any]:
        from .ingestion.admission import probe_source_live
        from .source_configs import load_source_config

        topic_id = config.topic_id or DEFAULT_TOPIC_ID
        if not config.live:
            plan = {
                "source_id": config.source_id,
                "topic_id": topic_id,
                "live": False,
                "orchestrator_run_id": _dagster_run_id(context),
            }
            context.add_output_metadata(plan)
            return {**plan, "status": "plan-only; no network calls"}
        report = probe_source_live(
            load_source_config(config.source_id, settings.sources_dir),
            settings=settings,
            topic_id=topic_id,
        )
        metadata = {
            "source_id": config.source_id,
            "topic_id": topic_id,
            "live": True,
            "orchestrator_run_id": _dagster_run_id(context),
            "report_path": str(report.get("report_path", "")),
            "admission_ready": bool(report.get("admission_ready", False)),
        }
        context.add_output_metadata(metadata)
        return {**metadata, "probe_granted_rights": False}

    @dg.asset(
        code_version=CODE_VERSION,
        name="scheduled_blob_prune",
        group_name="media_quotes_maintenance",
        owners=["team:Balgove Innovations"],
        tags={"domain": "media_quotes", "contract": "RETENTION"},
        description=(
            "Tombstone-gated blob prune; plan-only by default, deletions require execute=true."
        ),
    )
    def scheduled_blob_prune(
        context: dg.AssetExecutionContext,
        config: BlobPruneConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dict[str, Any]:
        from .cli.maintenance import _do_blob_prune
        from .governance.blob_prune import load_tombstones

        tombstones = Path(config.tombstones_path)
        if not tombstones.is_file():
            raise ValueError(f"tombstone file not found: {config.tombstones_path}")
        if config.execute and not load_tombstones(tombstones):
            raise dg.Failure("Refusing blob prune: reviewed tombstone manifest is empty")
        if config.report_date is None:
            today = settings.report_date
        else:
            try:
                today = date.fromisoformat(config.report_date)
            except ValueError as exc:
                raise dg.Failure(
                    f"Invalid report_date {config.report_date!r}; expected YYYY-MM-DD"
                ) from exc
        exit_code = _do_blob_prune(
            settings, tombstones_path=tombstones, execute=config.execute, today=today
        )
        if exit_code != 0:
            raise dg.Failure(f"Blob prune refused deletion (exit_code={exit_code})")
        result = {
            "tombstones": str(tombstones),
            "execute": config.execute,
            "exit_code": exit_code,
            "report_date": today.isoformat(),
            "orchestrator_run_id": _dagster_run_id(context),
        }
        context.add_output_metadata(result)
        return result

    @dg.asset(
        code_version=GOVERNANCE_CODE_VERSION,
        name="gold_set_evaluation",
        group_name="media_quotes_governance",
        owners=["team:Balgove Innovations"],
        tags={"domain": "media_quotes", "contract": "CHK-03"},
        description=(
            "Versioned gold-set evaluation against acceptance thresholds. Defaults to the "
            "real live-feed candidate in full/fail-closed mode; synthetic-v1 remains available "
            "for deterministic regression checks."
        ),
    )
    def gold_set_evaluation(
        context: dg.AssetExecutionContext,
        config: GoldSetEvalConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dict[str, Any]:
        from .cli.eval import evaluate_gold_set_report

        app_settings = settings
        eval_date = (
            date.fromisoformat(config.report_date)
            if config.report_date
            else app_settings.report_date
        )
        safe_gold_set = _clean_slug(config.gold_set, "live-feed-v3")
        metrics = evaluate_gold_set_report(
            app_settings, gold_set=safe_gold_set, report_date=eval_date, full=config.full
        )
        splits = metrics.get("splits", {})
        version_str = metrics["gold_set_version"]
        date_str = metrics["report_date"]
        splits_str = (
            f"train={splits.get('train', 0)}, "
            f"dev={splits.get('dev', 0)}, "
            f"test={splits.get('test', 0)}"
        )
        md_lines = [
            f"### Gold Set Evaluation (`{version_str}` — `{date_str}`)",
            f"- **Provenance:** `{metrics.get('provenance', 'unknown')}`",
            f"- **Full Evaluation:** `{config.full}`",
            f"- **Overall Pass:** `{metrics['pass']}`",
            f"- **Splits:** {splits_str}",
            f"- **Article Recall:** `{metrics['article_recall']}`",
            f"- **Quote Recall:** `{metrics['quote_recall']}`",
            f"- **Span Exact Match:** `{metrics['span_exact_match']}`",
            f"- **Metadata Accuracy:** `{metrics['metadata_accuracy']}`",
            f"- **Section Accuracy:** `{metrics['section_accuracy']}`",
            f"- **False Quote Rate:** `{metrics['false_quote_rate']}`",
            f"- **Judge Kappa:** `{metrics['judge_kappa']}`",
        ]
        context.log.info(
            f"Gold set {safe_gold_set} evaluated: pass={metrics['pass']}, "
            f"quote_recall={metrics['quote_recall']}, "
            f"false_quote_rate={metrics['false_quote_rate']}"
        )
        context.add_output_metadata(
            {
                "gold_set_version": str(metrics["gold_set_version"]),
                "report_date": str(metrics["report_date"]),
                "full_evaluation": config.full,
                "provenance": str(metrics.get("provenance", "unknown")),
                "passed": bool(metrics["pass"]),
                "article_recall": float(metrics["article_recall"]),
                "quote_recall": float(metrics["quote_recall"]),
                "span_exact_match": float(metrics["span_exact_match"]),
                "metadata_accuracy": float(metrics["metadata_accuracy"]),
                "section_accuracy": float(metrics["section_accuracy"]),
                "false_quote_rate": float(metrics["false_quote_rate"]),
                "judge_kappa": float(metrics["judge_kappa"]),
                "judge_model_snapshot": str(metrics.get("judge_model_snapshot", "")),
                "judge_escalations": int(metrics.get("judge_escalations", 0)),
                "eval_report_path": dg.MetadataValue.path(
                    str(app_settings.audit_dir / f"eval-{safe_gold_set}.json")
                ),
                "summary_preview": dg.MetadataValue.md("\n".join(md_lines)),
            }
        )
        return metrics

    @dg.asset(
        code_version=GOVERNANCE_CODE_VERSION,
        name="retention_readiness_report",
        group_name="media_quotes_governance",
        owners=["team:Balgove Innovations"],
        tags={"domain": "media_quotes", "contract": "CHK-17"},
        description=(
            "RSK-11 monthly partition detach readiness, 180-day blob / 90-day log cutoffs, "
            "and transaction lock duration guardrails. Audit rows are never dropped."
        ),
    )
    def retention_readiness_report(
        context: dg.AssetExecutionContext,
        settings: dg.ResourceParam[Settings],
        database: dg.ResourceParam[DatabaseResourceHandle],
    ) -> dict[str, Any]:
        from .governance.restore_drill import retention_readiness
        from .risk_controls.retention import RetentionPolicy

        today = settings.report_date
        health = _retention_health(settings, database)
        months = list(health["partition_months"])
        ratio = health["index_bloat_ratio"]
        report = retention_readiness(
            RetentionPolicy(),
            today,
            months,
            longest_txn_seconds=float(health["longest_txn_seconds"]),
            measured_index_bloat_ratio=ratio,
        )
        if not settings.persist_to_postgres:
            report.pop("longest_txn_ok", None)
        report["partition_months_observed"] = bool(months)
        report["default_partition_rows"] = int(health["default_partition_rows"])
        report["default_partition_months"] = [
            month.isoformat() for month in health["default_partition_months"]
        ]
        hot_count = len(report["partitions_hot"])
        detach_count = len(report["partitions_to_detach"])
        context.log.info(
            f"Retention readiness check: hot={hot_count}, detach={detach_count}; "
            f"default_rows={report['default_partition_rows']}; "
            f"longest_txn_seconds={health['longest_txn_seconds']:.1f}; "
            f"index_bloat_measured={ratio is not None}"
        )
        context.add_output_metadata(
            {
                "blob_cutoff": str(report["blob_cutoff"]),
                "log_cutoff": str(report["log_cutoff"]),
                "audit_rows_dropped": bool(report["audit_rows_dropped"]),
                "hot_partition_count": hot_count,
                "detach_partition_count": detach_count,
                "default_partition_rows": report["default_partition_rows"],
                "max_index_bloat_ratio": float(report["max_index_bloat_ratio"]),
                "index_bloat_ratio": float(ratio) if ratio is not None else 0.0,
                "index_bloat_measured": ratio is not None,
                "index_bloat_ok": ratio is not None and report["index_bloat_ok"] is True,
                "plan_json": dg.MetadataValue.json(report),
            }
        )
        return report

    return _AssetsBundle(
        daily_quotes_digest=daily_quotes_digest,
        archive_backfill=archive_backfill,
        manual_source_fetch=manual_source_fetch,
        source_admission_probe=source_admission_probe,
        scheduled_blob_prune=scheduled_blob_prune,
        gold_set_evaluation=gold_set_evaluation,
        retention_readiness_report=retention_readiness_report,
    )


def _build_asset_checks(
    *,
    daily_quotes_digest: dg.AssetsDefinition,
    gold_set_evaluation: dg.AssetsDefinition,
    retention_readiness_report: dg.AssetsDefinition,
) -> list[dg.AssetChecksDefinition]:
    """Build the eight contract asset checks."""

    @dg.asset_check(
        blocking=True,
        asset=retention_readiness_report,
        name="retention_index_bloat_within_limit",
        description="Verify measured index bloat does not exceed the agreed threshold.",
    )
    def retention_index_bloat_within_limit(
        context: dg.AssetCheckExecutionContext,
        settings: dg.ResourceParam[Settings],
        database: dg.ResourceParam[DatabaseResourceHandle],
    ) -> dg.AssetCheckResult:
        del context
        from .governance.restore_drill import retention_readiness
        from .risk_controls.retention import RetentionPolicy

        today = settings.report_date
        health = _retention_health(settings, database)
        ratio = health["index_bloat_ratio"]
        report = retention_readiness(
            RetentionPolicy(),
            today,
            list(health["partition_months"]),
            longest_txn_seconds=float(health["longest_txn_seconds"]),
            measured_index_bloat_ratio=ratio,
        )
        bloat_ok = report["index_bloat_ok"] is True
        max_ratio = float(report["max_index_bloat_ratio"])
        return dg.AssetCheckResult(
            passed=bloat_ok,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={
                "index_bloat_ratio": float(ratio) if ratio is not None else 0.0,
                "index_bloat_measured": ratio is not None,
                "max_index_bloat_ratio": max_ratio,
            },
            description=(
                "Index bloat is not measured; install pgstattuple or provide a measurement backend"
                if ratio is None
                else f"Index bloat ratio {ratio:.2%} exceeds limit {max_ratio:.2%}"
                if not bloat_ok
                else None
            ),
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="export_schema_valid",
        description="The dated JSONL export reads back as strict ExportQuoteRecord values.",
    )
    def export_schema_valid(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        from .processing.export import read_jsonl

        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, provenance = _selected_audit(app_settings, report_date, topic, scope=scope)
        path = _store_path(
            app_settings,
            report_date,
            topic,
            provenance,
            scope=report.get("artifact_scope"),
        )
        records = read_jsonl(path)
        empty_allowed = path.is_file() and _empty_live_export_allowed(report, provenance)
        return dg.AssetCheckResult(
            passed=bool(records) or empty_allowed,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={"topic_id": topic, "quote_count": len(records)},
            description="No strict quote records were found for the partition"
            if not records and not empty_allowed
            else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="audit_gates_pass",
        description="The deterministic audit report reports gates_pass=true.",
    )
    def audit_gates_pass(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, _ = _selected_audit(app_settings, report_date, topic, scope=scope)
        gates_pass = bool(report.get("checks", {}).get("gates_pass", False))
        return dg.AssetCheckResult(
            passed=gates_pass,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={"topic_id": topic, "gates_pass": gates_pass},
            description="Audit report is missing or gates did not pass" if not gates_pass else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="coverage_gaps_disclosed",
        description="Blocked sources are disclosed as coverage gaps rather than silently skipped.",
    )
    def coverage_gaps_disclosed(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, _ = _selected_audit(app_settings, report_date, topic, scope=scope)
        if not report:
            return dg.AssetCheckResult(
                passed=False,
                severity=dg.AssetCheckSeverity.ERROR,
                description="Audit report is missing; cannot verify coverage disclosures",
            )
        gaps = report.get("coverage_gaps", [])
        disclosed = bool(report.get("checks", {}).get("coverage_gaps_disclosed"))
        passed = (not gaps) or disclosed
        return dg.AssetCheckResult(
            passed=passed,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={"topic_id": topic, "gaps": len(gaps), "disclosed": disclosed},
            description="Coverage gaps exist but were not disclosed" if not passed else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="t0_rights_boundary_enforced",
        description=(
            "CHK-01: Every exported quote comes from either an enabled, rights-cleared source "
            "or a synthetic fixture replay; zero live fetches occur for blocked sources."
        ),
    )
    def t0_rights_boundary_enforced(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        from .cli.common import _fixture_mode, _load_registry
        from .processing.export import read_jsonl

        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, provenance = _selected_audit(app_settings, report_date, topic, scope=scope)
        path = _store_path(
            app_settings, report_date, topic, provenance, scope=report.get("artifact_scope")
        )
        if not path.is_file():
            return dg.AssetCheckResult(
                passed=False,
                severity=dg.AssetCheckSeverity.ERROR,
                description=f"Store file missing: {path}",
            )
        records = read_jsonl(path)
        if not records:
            empty_allowed = _empty_live_export_allowed(report, provenance)
            return dg.AssetCheckResult(
                passed=empty_allowed,
                severity=dg.AssetCheckSeverity.ERROR,
                description="Store file contains zero records" if not empty_allowed else None,
            )
        registry = {row.source_id: row for row in _load_registry(app_settings)}
        violations: list[str] = []
        for record in records:
            row = registry.get(record.source_id)
            if row is None:
                violations.append(f"{record.quote_id}:unknown_source:{record.source_id}")
                continue
            if not row.usable and not _fixture_mode(row, app_settings):
                violations.append(f"{record.quote_id}:t0_violation:{record.source_id}")
        passed = not violations
        return dg.AssetCheckResult(
            passed=passed,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={
                "topic_id": topic,
                "checked_quotes": len(records),
                "violations": len(violations),
            },
            description=f"T0 rights violations detected: {', '.join(violations[:5])}"
            if violations
            else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="quote_rights_limits_respected",
        description=(
            "DEC-10 / CHK-19: Exported quotes never exceed max_quote_words (<=60 words) "
            "and always carry attribution."
        ),
    )
    def quote_rights_limits_respected(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        from .governance.rights_guard import apply_rights_limits
        from .processing.export import read_jsonl

        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, provenance = _selected_audit(app_settings, report_date, topic, scope=scope)
        path = _store_path(
            app_settings, report_date, topic, provenance, scope=report.get("artifact_scope")
        )
        if not path.is_file():
            return dg.AssetCheckResult(
                passed=False,
                severity=dg.AssetCheckSeverity.ERROR,
                description=f"Store file missing: {path}",
            )
        records = read_jsonl(path)
        if not records:
            empty_allowed = _empty_live_export_allowed(report, provenance)
            return dg.AssetCheckResult(
                passed=empty_allowed,
                severity=dg.AssetCheckSeverity.ERROR,
                description="Store file contains zero records" if not empty_allowed else None,
            )
        decision = apply_rights_limits(records, max_quote_words=app_settings.max_quote_words)
        passed = len(decision.rejected) == 0
        return dg.AssetCheckResult(
            passed=passed,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={
                "topic_id": topic,
                "checked_quotes": len(records),
                "over_limit_or_unattributed": len(decision.rejected),
                "max_quote_words": app_settings.max_quote_words,
            },
            description="One or more exported quotes breached word limit or attribution rules"
            if not passed
            else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=daily_quotes_digest,
        name="live_export_has_no_fixture_records",
        description=(
            "Live/blob runs never publish fixture-stamped records in the canonical export; "
            "fixture-replay runs report an informational skip."
        ),
    )
    def live_export_has_no_fixture_records(
        context: dg.AssetCheckExecutionContext,
        config: CheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        from .processing.export import read_jsonl

        app_settings = settings
        report_date = _check_date(context, app_settings, config.topic_id)
        topic = _check_topic_for_context(context, app_settings, report_date, config.topic_id)
        scope = _check_scope_for_context(context)
        report, provenance = _selected_audit(app_settings, report_date, topic, scope=scope)
        source_mode = str(report.get("source_mode", "fixtures"))
        is_live = source_mode in {"live", "blobs"} or provenance != "fixture"
        if not is_live:
            return dg.AssetCheckResult(
                passed=True,
                severity=dg.AssetCheckSeverity.WARN,
                metadata={
                    "topic_id": topic,
                    "source_mode": source_mode,
                    "provenance": provenance,
                },
                description="Fixture replay run; live-export provenance check not applicable.",
            )
        path = _store_path(
            app_settings, report_date, topic, provenance, scope=report.get("artifact_scope")
        )
        if not path.is_file():
            return dg.AssetCheckResult(
                passed=False,
                severity=dg.AssetCheckSeverity.ERROR,
                metadata={
                    "topic_id": topic,
                    "source_mode": source_mode,
                    "provenance": provenance,
                },
                description=f"Canonical live export missing: {path}",
            )
        offenders = [
            str(record.quote_id)
            for record in read_jsonl(path)
            if getattr(record, "provenance", None) == "fixture"
        ]
        return dg.AssetCheckResult(
            passed=not offenders,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={
                "topic_id": topic,
                "source_mode": source_mode,
                "provenance": provenance,
                "fixture_records": len(offenders),
            },
            description=f"Fixture-stamped records in live export: {', '.join(offenders[:5])}"
            if offenders
            else None,
        )

    @dg.asset_check(
        blocking=True,
        asset=gold_set_evaluation,
        name="gold_set_thresholds_met",
        description=(
            "CHK-03: Gold set evaluation passes all acceptance thresholds (0% false quotes)."
        ),
    )
    def gold_set_thresholds_met(
        context: dg.AssetCheckExecutionContext,
        config: GoldSetCheckConfig,
        settings: dg.ResourceParam[Settings],
    ) -> dg.AssetCheckResult:
        del context
        safe_gold_set = _clean_slug(config.gold_set, "live-feed-v3")
        expected_date = config.report_date or settings.report_date.isoformat()
        path = settings.audit_dir / f"eval-{safe_gold_set}.json"
        if not path.is_file():
            return dg.AssetCheckResult(
                passed=False,
                severity=dg.AssetCheckSeverity.ERROR,
                description="Gold set evaluation report not yet materialized",
            )
        payload = cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
        report_date = str(payload.get("report_date") or "")
        date_ok = report_date == expected_date
        passed = bool(payload.get("pass", False)) and date_ok
        failed_checks = payload.get("failed_checks", [])
        description = (
            "Evaluation report date does not match the requested date "
            f"({report_date or 'none'} != {expected_date})"
            if not date_ok
            else f"Failed thresholds: {', '.join(failed_checks)}"
            if failed_checks
            else None
        )
        return dg.AssetCheckResult(
            passed=passed,
            severity=dg.AssetCheckSeverity.ERROR,
            metadata={
                "passed": passed,
                "report_date": report_date,
                "expected_report_date": expected_date,
                "false_quote_rate": float(payload.get("false_quote_rate", 1.0)),
                "quote_recall": float(payload.get("quote_recall", 0.0)),
                "failed_checks": ", ".join(failed_checks) if failed_checks else "none",
            },
            description=description,
        )

    return [
        retention_index_bloat_within_limit,
        export_schema_valid,
        audit_gates_pass,
        coverage_gaps_disclosed,
        t0_rights_boundary_enforced,
        quote_rights_limits_respected,
        live_export_has_no_fixture_records,
        gold_set_thresholds_met,
    ]


def _build_jobs(
    *,
    daily_quotes_digest: dg.AssetsDefinition,
    archive_backfill: dg.AssetsDefinition,
    manual_source_fetch: dg.AssetsDefinition,
    source_admission_probe: dg.AssetsDefinition,
    scheduled_blob_prune: dg.AssetsDefinition,
    gold_set_evaluation: dg.AssetsDefinition,
    retention_readiness_report: dg.AssetsDefinition,
) -> _JobsBundle:
    """Build asset jobs from the assets already constructed."""
    job = dg.define_asset_job(
        name="daily_quotes_digest_job",
        selection=[daily_quotes_digest],
        tags={"domain": "media_quotes", "work": "live_collection", "collection": "media_quotes"},
    )

    backfill_job = dg.define_asset_job(
        name="archive_backfill_job",
        selection=[archive_backfill],
        tags={"domain": "media_quotes", "work": "archive_backfill", "collection": "media_quotes"},
    )

    source_fetch_job = dg.define_asset_job(
        name="manual_source_fetch_job",
        selection=[manual_source_fetch],
        tags={"domain": "media_quotes", "work": "live_collection", "collection": "media_quotes"},
    )
    source_probe_job = dg.define_asset_job(
        name="source_admission_probe_job",
        selection=[source_admission_probe],
        tags={"domain": "media_quotes", "work": "live_collection", "collection": "media_quotes"},
    )
    prune_job = dg.define_asset_job(
        name="scheduled_blob_prune_job",
        selection=[scheduled_blob_prune],
        tags={"domain": "media_quotes", "contract": "RETENTION", "collection": "media_quotes"},
    )

    governance_job = dg.define_asset_job(
        name="governance_audit_job",
        selection=[gold_set_evaluation, retention_readiness_report],
        tags={"domain": "media_quotes"},
    )

    return _JobsBundle(
        job=job,
        backfill_job=backfill_job,
        source_fetch_job=source_fetch_job,
        source_probe_job=source_probe_job,
        prune_job=prune_job,
        governance_job=governance_job,
    )


def _build_schedules(
    ctx: _DefinitionsContext,
    *,
    job: UnresolvedAssetJobDefinition,
    prune_job: UnresolvedAssetJobDefinition,
) -> list[dg.ScheduleDefinition]:
    """Build schedules; automation defaults to STOPPED in code."""
    schedule_status = ctx.schedule_status

    @dg.schedule(
        name="daily_digest_schedule",
        job=job,
        cron_schedule=SCHEDULE_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def daily_digest_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        partition = (
            scheduled.date().isoformat()
            if scheduled is not None
            else datetime.now(UTC).date().isoformat()
        )
        return dg.RunRequest(
            run_key=partition,
            partition_key=partition,
            run_config=dg.RunConfig(
                ops={"daily_quotes_digest": DailyPipelineConfig(source_mode="live")}
            ),
        )

    @dg.schedule(
        name="tier1_six_hourly_schedule",
        job=job,
        cron_schedule=TIER1_SCHEDULE_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def tier1_six_hourly_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        now_dt = scheduled if scheduled is not None else datetime.now(UTC)
        partition = now_dt.date().isoformat()
        run_key = f"{partition}-tier1-{now_dt.hour:02d}"
        return dg.RunRequest(
            run_key=run_key,
            partition_key=partition,
            run_config=dg.RunConfig(
                ops={"daily_quotes_digest": DailyPipelineConfig(tier=1, source_mode="live")}
            ),
        )

    @dg.schedule(
        name="tier2_daily_schedule",
        job=job,
        cron_schedule=TIER2_SCHEDULE_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def tier2_daily_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        partition = (
            scheduled.date().isoformat()
            if scheduled is not None
            else datetime.now(UTC).date().isoformat()
        )
        return dg.RunRequest(
            run_key=f"{partition}-tier2-daily",
            partition_key=partition,
            run_config=dg.RunConfig(
                ops={"daily_quotes_digest": DailyPipelineConfig(tier=2, source_mode="live")}
            ),
        )

    @dg.schedule(
        name="tier3_daily_schedule",
        job=job,
        cron_schedule=TIER3_SCHEDULE_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def tier3_daily_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        partition = (
            scheduled.date().isoformat()
            if scheduled is not None
            else datetime.now(UTC).date().isoformat()
        )
        return dg.RunRequest(
            run_key=f"{partition}-tier3-daily",
            partition_key=partition,
            run_config=dg.RunConfig(
                ops={"daily_quotes_digest": DailyPipelineConfig(tier=3, source_mode="live")}
            ),
        )

    @dg.schedule(
        name="daily_blob_prune_plan_schedule",
        job=prune_job,
        cron_schedule=BLOB_PRUNE_PLAN_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def daily_blob_prune_plan_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        report_date = (
            scheduled.date().isoformat()
            if scheduled is not None
            else datetime.now(UTC).date().isoformat()
        )
        tombstones = get_settings().output_dir / "tombstones.json"
        return dg.RunRequest(
            run_key=f"{report_date}-blob-prune-plan",
            run_config=dg.RunConfig(
                ops={
                    "scheduled_blob_prune": BlobPruneConfig(
                        tombstones_path=str(tombstones), execute=False, report_date=report_date
                    )
                }
            ),
        )

    @dg.schedule(
        name="weekly_blob_prune_execute_schedule",
        job=prune_job,
        cron_schedule=BLOB_PRUNE_EXECUTE_CRON,
        execution_timezone=SCHEDULE_TIMEZONE,
        default_status=schedule_status,
    )
    def weekly_blob_prune_execute_schedule(context: dg.ScheduleEvaluationContext) -> dg.RunRequest:
        scheduled = getattr(context, "scheduled_execution_time", None)
        report_date = (
            scheduled.date().isoformat()
            if scheduled is not None
            else datetime.now(UTC).date().isoformat()
        )
        tombstones = get_settings().output_dir / "tombstones.json"
        return dg.RunRequest(
            run_key=f"{report_date}-blob-prune-execute",
            run_config=dg.RunConfig(
                ops={
                    "scheduled_blob_prune": BlobPruneConfig(
                        tombstones_path=str(tombstones), execute=True, report_date=report_date
                    )
                }
            ),
        )

    return [
        daily_digest_schedule,
        tier1_six_hourly_schedule,
        tier2_daily_schedule,
        tier3_daily_schedule,
        daily_blob_prune_plan_schedule,
        weekly_blob_prune_execute_schedule,
    ]


def _build_sensor(ctx: _DefinitionsContext) -> dg.SensorDefinition:
    """Build the review-queue SLA sensor."""
    runtime_settings = ctx.runtime_settings
    sensor_status = ctx.sensor_status

    @dg.sensor(
        name="review_queue_sla_sensor",
        minimum_interval_seconds=300,
        default_status=sensor_status,
        description=(
            "RSK-07 / CHK-15: Monitors each acquisition-provenance obsolescence review queue "
            "for pending flags and 1-working-day SLA breaches without leaking "
            "license_reference."
        ),
    )
    def review_queue_sla_sensor(context: dg.SensorEvaluationContext) -> dg.SensorResult:
        from .cli.common import load_review_flags
        from .risk_controls.obsolescence import ReviewQueue

        # Use the settings captured when definitions were built; do not re-read the
        # environment at sensor execution time.
        app_settings = runtime_settings
        now = datetime.now(UTC)
        previous_queues: dict[str, Any] = {}
        if context.cursor:
            try:
                previous_queues = json.loads(context.cursor).get("queues", {})
            except (json.JSONDecodeError, AttributeError, TypeError):
                previous_queues = {}
        queues: dict[str, Any] = {}
        all_pending: set[str] = set()
        all_overdue: set[str] = set()
        alerts: list[str] = []
        for raw_provenance in ACQUISITION_PROVENANCES:
            provenance = cast(AcquisitionProvenance, raw_provenance)
            flags = load_review_flags(app_settings, provenance)
            # One ReviewQueue per provenance: duplicate IDs across queues must not collide.
            overdue = ReviewQueue(flags).overdue(now=now, sla_days=1)
            pending = sorted(
                flag.evidence.old_quote_id
                for flag in flags
                if flag.state in {"pending", "needs_evidence", "escalated"}
            )
            queues[provenance] = {
                "pending_count": len(pending),
                "overdue_count": len(overdue),
                "overdue_quote_ids": overdue,
            }
            all_pending.update(pending)
            all_overdue.update(overdue)
            previously_overdue = set(
                (previous_queues.get(provenance) or {}).get("overdue_quote_ids", [])
            )
            if overdue and set(overdue) != previously_overdue:
                alerts.append(f"{provenance}: {', '.join(overdue)}")
        cursor_payload = {
            "checked_at": now.isoformat(),
            "queues": queues,
            "pending_count": len(all_pending),
            "overdue_count": len(all_overdue),
            "overdue_quote_ids": sorted(all_overdue),
        }
        context.update_cursor(json.dumps(cursor_payload, sort_keys=True))
        if alerts:
            details = "; ".join(alerts)
            alert_path = app_settings.audit_dir / "sla-alerts.json"
            alert_path.parent.mkdir(parents=True, exist_ok=True)
            alert_path.write_text(
                json.dumps(
                    {
                        "checked_at": now.isoformat(),
                        "alerts": alerts,
                        "overdue_quote_ids": sorted(all_overdue),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            context.log.error(
                f"RSK-07 SLA breach: {len(all_overdue)} obsolescence review flag(s) overdue "
                f">24h by provenance: {details}; saved to {alert_path}"
            )
            return dg.SensorResult(
                skip_reason=dg.SkipReason(
                    f"ALERT: {len(all_overdue)} overdue review item(s): "
                    f"{', '.join(sorted(all_overdue))} (by provenance: {details}); "
                    f"saved to {alert_path}"
                )
            )
        if all_overdue:
            return dg.SensorResult(skip_reason=dg.SkipReason("Review SLA alert already sent."))
        return dg.SensorResult(
            skip_reason=dg.SkipReason(
                f"Review queue healthy ({len(all_pending)} pending, 0 overdue)."
            )
        )

    return review_queue_sla_sensor


def build_definitions() -> dg.Definitions:
    """Build Dagster definitions lazily so importing this module never starts a daemon."""
    runtime_settings = get_settings()
    global _OBSERVABILITY_CONFIGURED
    if not _OBSERVABILITY_CONFIGURED:
        # Dagster owns the root logging handlers; never reset them on definitions rebuild.
        configure_observability(runtime_settings, force=False)
        _OBSERVABILITY_CONFIGURED = True
    # Automation always starts STOPPED in code. Persisted Dagster state, the UI, or
    # scripts/ops/enable_automation.ps1 are the only activation paths.
    ctx = _DefinitionsContext(
        runtime_settings=runtime_settings,
        partitions_def=dg.DailyPartitionsDefinition(
            start_date=PARTITION_START, end_offset=1, timezone=SCHEDULE_TIMEZONE
        ),
        schedule_status=dg.DefaultScheduleStatus.STOPPED,
        sensor_status=dg.DefaultSensorStatus.STOPPED,
        job_resource_defs={"settings": settings_resource, "database": database_resource},
    )
    assets = _build_assets(ctx)
    checks = _build_asset_checks(
        daily_quotes_digest=assets.daily_quotes_digest,
        gold_set_evaluation=assets.gold_set_evaluation,
        retention_readiness_report=assets.retention_readiness_report,
    )
    jobs = _build_jobs(
        daily_quotes_digest=assets.daily_quotes_digest,
        archive_backfill=assets.archive_backfill,
        manual_source_fetch=assets.manual_source_fetch,
        source_admission_probe=assets.source_admission_probe,
        scheduled_blob_prune=assets.scheduled_blob_prune,
        gold_set_evaluation=assets.gold_set_evaluation,
        retention_readiness_report=assets.retention_readiness_report,
    )
    schedules = _build_schedules(ctx, job=jobs.job, prune_job=jobs.prune_job)
    sensor = _build_sensor(ctx)
    return dg.Definitions(
        assets=assets.as_list(),
        asset_checks=checks,
        jobs=jobs.as_list(),
        schedules=schedules,
        sensors=[sensor],
        resources=ctx.job_resource_defs,
    )


_defs: dg.Definitions | None = None


def __dir__() -> list[str]:
    """Expose only the lazy ``defs``; a cached ``_defs`` would look like a second Definitions."""
    return [name for name in globals() if name != "_defs"] + ["defs"]


def __getattr__(name: str) -> Any:
    """Build Dagster definitions only when a caller actually asks for ``defs``."""
    if name != "defs":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    global _defs
    if _defs is None:
        _defs = build_definitions()
    return _defs
