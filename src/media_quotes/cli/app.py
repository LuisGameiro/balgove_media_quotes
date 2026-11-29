"""CLI parser, validation/bootstrap helpers and command dispatch."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError as PydanticValidationError

from ..config import Settings, get_settings, unknown_setting_env_vars
from ..enums import ACQUISITION_PROVENANCES, AcquisitionProvenance
from ..exceptions import BudgetExceededError, ConfigError, MediaQuotesError, ValidationError
from ..observability import configure_observability
from ..validation import validate_data_dir
from .common import (
    _MANDATORY,
    DATA_DIR,
    EXIT_CONFIG,
    EXIT_FAILURE,
    EXIT_OK,
    _load_registry,
    _parse_report_date,
    _translation_readiness_warning,
    _version_manifest,
    render_errors,
)


def _validate() -> int:
    return render_errors(validate_data_dir(DATA_DIR))


def _bootstrap(*, allow_legacy_retag: bool = False) -> int:
    from ..bootstrap import main as bootstrap_main

    try:
        bootstrap_main(allow_legacy_retag=allow_legacy_retag)
    except RuntimeError as exc:
        print(f"Error during bootstrap: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


def _recommend_dagster_for_live() -> None:
    print(
        "Recommendation: use Dagster for live collection so runs share concurrency limits "
        "and retain orchestration history (see `mq dagster`). Continuing with the CLI command.",
        file=sys.stderr,
    )


def _do_doctor(settings: Settings) -> int:  # pragma: no cover
    result = _validate()
    if result != EXIT_OK:
        return result
    rows = _load_registry(settings)
    blocked = sum(1 for row in rows if row.source_id in _MANDATORY and not row.usable)
    dagster_home = os.environ.get("DAGSTER_HOME", str(Path.home() / ".dagster"))
    print(f"T0 gate: {blocked} mandatory source(s) blocked; fixture replay available")
    print(
        f"Config: report_date={settings.report_date} window={settings.report_window_days}d "
        f"topic={settings.active_topic} llm_provider={settings.llm_provider} "
        f"persist_to_postgres={settings.persist_to_postgres} dagster_home={dagster_home}"
    )
    print(f"Version manifest: {json.dumps(_version_manifest(settings), sort_keys=True)}")
    warning = _translation_readiness_warning(settings)
    if warning:
        print(f"Warning: {warning}")
    unknown_env = unknown_setting_env_vars(dict(os.environ))
    if unknown_env:
        print(f"Warning: unrecognised setting env var(s): {', '.join(unknown_env)}")
    return EXIT_OK


def _add_date(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--date", dest="date", help="report date YYYY-MM-DD")


def _add_topic(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--topic", dest="topic", help="topic pack id from data/topics/")


def _add_provenance(
    parser: argparse.ArgumentParser, *, default: str, dest: str = "provenance"
) -> None:
    parser.add_argument(
        "--provenance",
        dest=dest,
        choices=ACQUISITION_PROVENANCES,
        default=default,
        help=f"acquisition provenance of the data to read (default: {default})",
    )


def _add_execution_safety(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--execute", action="store_true", help="actually perform writes")
    group.add_argument(
        "--dry-run", action="store_true", help="plan only; do not write (the default)"
    )


def _add_inference_flags(parser: argparse.ArgumentParser, *, default: str) -> None:
    """Uniform per-run provider choice: offline forces local, env uses .env settings."""
    parser.add_argument(
        "--inference",
        choices=("offline", "env"),
        default=default,
        help=(
            "offline forces local inference for this run; env uses the configured provider "
            f"(default: {default})"
        ),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mq", description="Media quotes utilities (offline)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    batch_parser = subparsers.add_parser("batch", help="cost-capped OpenRouter batch backfill")
    batch_parser.add_argument("--requests", dest="requests", required=False, type=Path)
    batch_parser.add_argument("--max-cost", dest="max_cost", type=float)
    batch_parser.add_argument("--execute", action="store_true")
    batch_parser.add_argument("--status", dest="status_id")
    batch_parser.add_argument("--apply", action="store_true")

    subparsers.add_parser("doctor", help="validate config, registry and schema")

    preflight_parser = subparsers.add_parser(
        "preflight", help="report readiness of optional services"
    )
    preflight_parser.add_argument(
        "--no-probe",
        action="store_true",
        help="report settings only; do not connect to services or OpenRouter",
    )
    preflight_parser.add_argument(
        "--llm-chat-probe",
        action="store_true",
        help="make one tiny OpenRouter completion to check model responsiveness",
    )

    bootstrap_parser = subparsers.add_parser(
        "bootstrap", help="initialise database and sync sources"
    )
    bootstrap_parser.add_argument(
        "--allow-legacy-retag",
        action="store_true",
        help="destructively retag legacy live_bing rows (off by default; fails closed otherwise)",
    )

    run_parser = subparsers.add_parser(
        "run", help="daily collection, verification, digest and audit pipeline"
    )
    run_parser.add_argument("--dry-run", action="store_true", help="plan only; do not write")
    _add_date(run_parser)
    _add_topic(run_parser)
    run_parser.add_argument("--run-id", dest="run_id")
    run_parser.add_argument("--verbose", action="store_true", help="print extra detail")
    run_parser.add_argument(
        "--from-blobs",
        dest="from_blobs",
        action="store_true",
        help="ingest T0-cleared live HTML blobs from BLOB_DIR instead of synthetic fixtures",
    )
    run_parser.add_argument(
        "--live",
        dest="live",
        action="store_true",
        help="collect articles from configured feeds before verification (official feed first)",
    )
    run_parser.add_argument(
        "--tier",
        dest="run_tier",
        type=int,
        choices=(1, 2, 3, 4, 5),
        help="optional source tier filter (1 mandatories, 5 non-usable)",
    )
    _add_inference_flags(run_parser, default="env")

    fetch_parser = subparsers.add_parser(
        "fetch", help="fetch a rights-cleared source feed and articles"
    )
    _add_date(fetch_parser)
    _add_topic(fetch_parser)
    fetch_parser.add_argument("--source-id", dest="fetch_source_id", required=True)
    fetch_parser.add_argument("--limit", dest="limit", type=int, default=2)
    fetch_parser.add_argument(
        "--live", action="store_true", help="actually fetch; without it the command only plans"
    )

    audit_parser = subparsers.add_parser("audit", help="deterministic and advisory audit reports")
    audit_sub = audit_parser.add_subparsers(dest="audit_action", required=True)

    audit_run = audit_sub.add_parser("run", help="deterministic audit report (JSON + MD)")
    _add_date(audit_run)
    _add_topic(audit_run)
    audit_run.add_argument("--run-id", dest="run_id")
    audit_run.add_argument("--out", dest="out", help="output path or directory")
    _add_provenance(audit_run, default="fixture")

    quotes = audit_sub.add_parser(
        "quotes", help="AI shadow audit for quotes the deterministic rules may have missed (paid)"
    )
    _add_date(quotes)
    _add_topic(quotes)
    quotes.add_argument(
        "--limit", dest="missed_limit", type=int, default=20, help="max articles to audit"
    )
    quotes.add_argument("--max-cost", dest="max_cost", type=float, help="required with --execute")
    quotes.add_argument(
        "--execute", action="store_true", help="make paid model calls (default: plan only)"
    )
    _add_provenance(quotes, default="live_feed")
    quotes.add_argument(
        "--source-id", dest="audit_source_id", help="restrict the audit to one registered source"
    )

    data = audit_sub.add_parser(
        "data", help="opt-in AI audit of stored quotes and speakers (--apply writes speakers)"
    )
    _add_date(data)
    _add_topic(data)
    data.add_argument(
        "--limit", dest="data_limit", type=int, default=20, help="max articles to audit"
    )
    data.add_argument("--max-cost", dest="data_max_cost", type=float)
    data.add_argument(
        "--execute", action="store_true", help="make paid model calls (default: plan only)"
    )
    _add_provenance(data, default="live_feed", dest="data_provenance")
    data.add_argument("--source-id", dest="data_source_id", help="restrict to one source")
    data.add_argument(
        "--apply", action="store_true", help="with --execute, write validated speakers to Postgres"
    )

    logs_parser = subparsers.add_parser("logs", help="correlated JSON logs for a run")
    logs_parser.add_argument("--run-id", dest="run_id")
    logs_parser.add_argument("--trace-id", dest="trace_id")

    eval_parser = subparsers.add_parser("eval", help="metrics on a synthetic gold set")
    _add_date(eval_parser)
    eval_parser.add_argument("--gold-set", dest="gold_set", help="gold set version")
    eval_parser.add_argument(
        "--split",
        dest="split",
        choices=("all", "train", "dev", "test"),
        default=None,
        help="optional split filter (all, train, dev, test)",
    )
    eval_parser.add_argument(
        "--full", action="store_true", help="require held-out labels and full thresholds"
    )

    sources = subparsers.add_parser("sources", help="registry and T0 state at a glance")
    sources.add_argument(
        "--action",
        choices=("list", "add", "sync-csv", "probe", "backfill"),
        default="list",
        help="list, scaffold, sync CSV, run an admission probe, or backfill a usable source",
    )
    sources.add_argument("--tier", dest="tier", type=int, choices=(1, 2, 3, 4, 5))
    sources.add_argument("--rights-status", dest="rights_status")
    sources.add_argument("--source-id", dest="source_id", help="source id for --action add")
    sources.add_argument("--name", dest="source_name", help="display name for --action add")
    sources.add_argument(
        "--homepage-url", dest="homepage_url", help="homepage URL for --action add"
    )
    sources.add_argument("--feed-url", dest="feed_url", help="discovery RSS/sitemap URL")
    sources.add_argument(
        "--language", dest="language", default="en", help="ISO 639-1 language code"
    )
    sources.add_argument("--country-region", dest="country_region", default="Global")
    sources.add_argument(
        "--probe", action="store_true", help="probe after scaffolding (with --live)"
    )
    sources.add_argument(
        "--live", action="store_true", help="allow network calls for an admission probe"
    )
    sources.add_argument("--max-cost", dest="max_cost", type=float)
    _add_topic(sources)

    topics = subparsers.add_parser("topics", help="list, inspect or scaffold topic packs")
    topics.add_argument(
        "--action",
        choices=("list", "init", "show"),
        default="list",
        help="list available topic packs, scaffold a new one, or print one as JSON",
    )
    _add_topic(topics)
    topics.add_argument(
        "--name", dest="topic_name", default="", help="topic name for --action init"
    )
    topics.add_argument("--description", dest="topic_description", default="", help="description")

    subparsers.add_parser("version", help="version manifest")

    backfill = subparsers.add_parser(
        "backfill", help="bounded historical backfill estimate and execution"
    )
    backfill.add_argument("--from", dest="from_date", help="period start YYYY-MM-DD")
    backfill.add_argument("--to", dest="to_date", help="period end YYYY-MM-DD")
    backfill.add_argument("--max-cost", dest="max_cost", type=float)
    backfill.add_argument(
        "--source-id",
        dest="source_ids",
        action="append",
        help="restrict backfill to this source (repeatable)",
    )
    _add_execution_safety(backfill)
    backfill.add_argument(
        "--from-blobs",
        dest="from_blobs",
        action="store_true",
        help="ingest live HTML blobs from BLOB_DIR instead of synthetic fixtures during execution",
    )
    backfill.add_argument(
        "--live", dest="live", action="store_true", help="collect articles from configured feeds"
    )
    backfill.add_argument(
        "--retry-empty",
        dest="retry_empty",
        action="store_true",
        help="re-enter days recorded as empty (no prefetched refs) on a resume",
    )
    backfill.add_argument(
        "--retry-partial",
        dest="retry_partial",
        action="store_true",
        help="re-enter days recorded as partial so disclosed gaps can be retried",
    )
    backfill.add_argument(
        "--browser",
        action="store_true",
        help="use a real Chrome session for Reuters pages (requires the render dependency group)",
    )
    _add_inference_flags(backfill, default="offline")
    backfill.add_argument(
        "--allow-paid",
        action="store_true",
        help="permit configured paid inference for this backfill; requires --max-calls",
    )
    backfill.add_argument(
        "--max-calls",
        dest="max_calls",
        type=int,
        help="hard cap on live model calls; required with --allow-paid",
    )
    _add_topic(backfill)

    digest_parser = subparsers.add_parser("digest", help="regenerate the Markdown digest")
    _add_date(digest_parser)
    _add_topic(digest_parser)
    digest_parser.add_argument("--out", dest="out", help="output path or directory")
    _add_provenance(digest_parser, default="fixture")

    export_parser = subparsers.add_parser("export", help="derived JSONL export")
    _add_date(export_parser)
    _add_topic(export_parser)
    export_parser.add_argument("--out", dest="out", help="output path or directory")
    _add_provenance(export_parser, default="fixture")
    export_parser.add_argument(
        "--from-db",
        action="store_true",
        help="build the export from Postgres instead of local files",
    )
    export_parser.add_argument(
        "--context", dest="context", help="write a bounded context pack to this JSON path"
    )
    export_parser.add_argument(
        "--max-tokens", dest="max_tokens", type=int, default=4000, help="context pack token budget"
    )

    subparsers.add_parser("dashboard", help="Streamlit dashboard guidance")
    subparsers.add_parser("dagster", help="Dagster asset/schedule guidance")

    maintenance = subparsers.add_parser(
        "maintenance", help="review, prune, purge, retention and restore drill"
    )
    maintenance_sub = maintenance.add_subparsers(dest="maintenance_action", required=True)

    review = maintenance_sub.add_parser("review", help="obsolescence review queue")
    review.add_argument("--action", choices=("list", "decide", "seed"), default="list")
    review.add_argument("--quote-id", dest="quote_id")
    review.add_argument("--verdict", choices=("confirmed", "rejected", "escalated"), dest="verdict")
    review.add_argument("--reason-code", dest="reason_code", default="human-review")
    _add_provenance(review, default="fixture")

    prune = maintenance_sub.add_parser("prune", help="prune old, tombstoned blobs")
    prune.add_argument("--tombstones", dest="tombstones", required=True, type=Path)
    prune.add_argument(
        "--ack-no-references",
        action="store_true",
        help="acknowledge pruning without referenced-digest verification (offline only)",
    )
    _add_execution_safety(prune)

    purge = maintenance_sub.add_parser(
        "purge-fixtures",
        help="plan or purge fixture rows from Postgres and Neo4j (irreversible)",
    )
    _add_execution_safety(purge)

    reverify = maintenance_sub.add_parser(
        "reverify", help="re-verify stored exports from stored evidence (dry-run by default)"
    )
    reverify.add_argument(
        "--execute", action="store_true", help="apply repairs and regenerate derived artifacts"
    )

    maintenance_sub.add_parser("retention", help="retention and lock readiness plan (read-only)")

    drill = maintenance_sub.add_parser("restore-drill", help="compare two derived exports")
    _add_date(drill)
    _add_topic(drill)
    _add_provenance(drill, default="fixture")
    drill.add_argument("--reference", dest="reference")
    drill.add_argument(
        "--from-db",
        action="store_true",
        help="compare restored Postgres records with the reference",
    )

    graph_parser = subparsers.add_parser("graph", help="manage derived Neo4j graph projection")
    graph_sub = graph_parser.add_subparsers(dest="graph_action", required=True)
    graph_sub.add_parser("init", help="apply Neo4j schema constraints and indexes")
    graph_sub.add_parser("status", help="check Neo4j connectivity and element counts")

    sync_p = graph_sub.add_parser("sync", help="project quotes into Neo4j")
    sync_p.add_argument(
        "--from-db", action="store_true", help="sync directly from Postgres quotes table"
    )
    _add_date(sync_p)
    _add_topic(sync_p)
    sync_p.add_argument(
        "--include-fixtures",
        action="store_true",
        help="allow fixture-stamped records from Postgres or JSONL in the derived graph",
    )

    lineage_p = graph_sub.add_parser("lineage", help="show supersession chain for a quote")
    lineage_p.add_argument("--quote-id", required=True, help="canonical quote id Q-YYYYMMDD-NNNN")

    speaker_p = graph_sub.add_parser("speaker", help="show quotes by speaker over time")
    speaker_p.add_argument("--name", required=True, help="speaker name")
    _add_topic(speaker_p)

    div_p = graph_sub.add_parser("divergence", help="show tier and regional distribution")
    div_p.add_argument("--section", dest="section_id", help="section id filter")
    _add_topic(div_p)

    ctx_p = graph_sub.add_parser("context", help="generate GraphRAG context pack")
    ctx_p.add_argument("--section", dest="section_id", help="section id filter")
    ctx_p.add_argument("--max-tokens", type=int, default=4000, help="max token budget")
    ctx_p.add_argument("--limit", type=int, default=25, help="max quotes to query")
    _add_topic(ctx_p)

    return parser


# Legacy spellings are rewritten before parsing so the parser only exposes canonical commands.
_LEGACY_COMMANDS: dict[str, tuple[str, str | None]] = {
    "validate": ("doctor", None),
    "audit-quotes": ("audit", "quotes"),
    "audit-data": ("audit", "data"),
    "review": ("maintenance", "review"),
    "blob-prune": ("maintenance", "prune"),
    "purge-fixtures": ("maintenance", "purge-fixtures"),
    "retention": ("maintenance", "retention"),
    "restore-drill": ("maintenance", "restore-drill"),
}


def _normalize_argv(argv: Sequence[str] | None) -> list[str]:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return args
    head = args[0]
    if head == "audit":
        # Bare `audit ...` is the deterministic audit run; keep group --help intact.
        if len(args) == 1 or (args[1].startswith("-") and args[1] not in {"--help", "-h"}):
            args.insert(1, "run")
        return args
    if head in _LEGACY_COMMANDS:
        command, action = _LEGACY_COMMANDS[head]
        return [command, *([action] if action else []), *args[1:]]
    return args


def _ensure_utf8_output() -> None:
    """Windows consoles default to cp1252; quotes contain Cyrillic and em dashes."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def cli_entry(argv: Sequence[str] | None = None) -> int:  # pragma: no cover
    """CLI-only entry point: fix the console encoding, then run main()."""
    _ensure_utf8_output()
    return main(argv)


def main(argv: Sequence[str] | None = None) -> int:
    # Resolve handlers from their defining modules at call time so tests can patch them.
    from .audit import _do_audit
    from .batch import _do_batch
    from .eval import _do_eval
    from .fetch import _do_fetch
    from .logs import _do_logs
    from .maintenance import (
        _do_blob_prune,
        _do_purge_fixtures,
        _do_restore_drill,
        _do_retention,
        _do_reverify,
        _do_review,
    )
    from .ops import (
        _BackfillRequest,
        _do_audit_data,
        _do_audit_quotes,
        _do_backfill,
        _do_dashboard,
        _do_digest,
        _do_export,
        _do_sources,
        _do_topics,
    )
    from .orchestration_info import _do_dagster
    from .preflight import _do_preflight
    from .run import _do_run

    parser = _build_parser()
    args = parser.parse_args(_normalize_argv(argv))
    try:
        settings = get_settings()
        if str(getattr(args, "inference", "env")) == "offline":
            settings = settings.offline_copy()
        configure_observability(settings)  # once per CLI invocation, inside the error boundary
        command = str(args.command)
        sub_action = str(
            getattr(args, "audit_action", None) or getattr(args, "maintenance_action", None) or ""
        )
        topic_arg = getattr(args, "topic", None)
        if command == "batch":
            requests_arg = getattr(args, "requests", None)
            if requests_arg is None and (
                not getattr(args, "status_id", None) or getattr(args, "apply", False)
            ):
                raise ConfigError(
                    "batch requires --requests PATH (or --status BATCH_ID without --apply)"
                )
            dry_run = not bool(getattr(args, "execute", False))
            if getattr(args, "apply", False) and dry_run:
                raise ConfigError("batch --apply requires --execute (dry-run cannot write)")
            return _do_batch(
                settings,
                requests_path=Path(requests_arg) if requests_arg else Path("."),
                max_cost=getattr(args, "max_cost", None),
                execute=bool(getattr(args, "execute", False)),
                status_id=getattr(args, "status_id", None),
                dry_run=dry_run,
                apply=bool(getattr(args, "apply", False)),
            )
        if command == "doctor":
            return _do_doctor(settings)
        if command == "preflight":
            return _do_preflight(
                settings,
                probe=not bool(getattr(args, "no_probe", False)),
                chat_probe=bool(getattr(args, "llm_chat_probe", False)),
            )
        if command == "bootstrap":
            return _bootstrap(allow_legacy_retag=bool(getattr(args, "allow_legacy_retag", False)))
        if command == "version":
            print(
                json.dumps(
                    _version_manifest(settings), ensure_ascii=False, sort_keys=True, indent=2
                )
            )
            return EXIT_OK
        if command == "dashboard":
            return _do_dashboard(settings)
        if command == "dagster":
            return _do_dagster(settings)
        if command == "maintenance" and sub_action == "review":
            return _do_review(
                settings,
                action=str(args.action),
                quote_id=getattr(args, "quote_id", None),
                verdict=getattr(args, "verdict", None),
                reason_code=str(getattr(args, "reason_code", "human-review")),
                provenance=cast(AcquisitionProvenance, str(getattr(args, "provenance", "fixture"))),
            )
        if command == "maintenance" and sub_action == "prune":
            return _do_blob_prune(
                settings,
                tombstones_path=Path(str(args.tombstones)),
                execute=bool(getattr(args, "execute", False))
                and not bool(getattr(args, "dry_run", False)),
                acknowledge_unverified=bool(getattr(args, "ack_no_references", False)),
            )
        if command == "maintenance" and sub_action == "purge-fixtures":
            return _do_purge_fixtures(
                settings,
                execute=bool(getattr(args, "execute", False))
                and not bool(getattr(args, "dry_run", False)),
            )
        if command == "maintenance" and sub_action == "reverify":
            return _do_reverify(settings, execute=bool(getattr(args, "execute", False)))
        if command == "maintenance" and sub_action == "retention":
            return _do_retention(settings, dry_run=False)
        if command == "maintenance" and sub_action == "restore-drill":
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            reference = getattr(args, "reference", None)
            return _do_restore_drill(
                settings,
                report_date=report_date,
                reference=Path(reference) if reference else None,
                topic_id=topic_arg,
                provenance=cast(AcquisitionProvenance, str(getattr(args, "provenance", "fixture"))),
                from_db=bool(getattr(args, "from_db", False)),
            )
        if command == "sources":
            action = str(getattr(args, "action", "list"))
            live_source_action = (
                action == "backfill"
                or (action == "probe" and bool(getattr(args, "live", False)))
                or (
                    action == "add"
                    and bool(getattr(args, "probe", False))
                    and bool(getattr(args, "live", False))
                )
            )
            if live_source_action:
                _recommend_dagster_for_live()
            source_kwargs: dict[str, Any] = {
                "tier": int(args.tier) if getattr(args, "tier", None) else None,
                "rights_status": getattr(args, "rights_status", None),
                "probe": bool(getattr(args, "probe", False)),
                "live": bool(getattr(args, "live", False)),
                "max_cost": getattr(args, "max_cost", None),
            }
            if action == "list":
                return _do_sources(settings, **source_kwargs)
            return _do_sources(
                settings,
                action=action,
                source_id=getattr(args, "source_id", None),
                source_name=getattr(args, "source_name", None),
                homepage_url=getattr(args, "homepage_url", None),
                feed_url=getattr(args, "feed_url", None),
                language=str(getattr(args, "language", "en")),
                country_region=str(getattr(args, "country_region", "Global")),
                topic_id=topic_arg,
                **source_kwargs,
            )
        if command == "topics":
            return _do_topics(
                settings,
                action=str(getattr(args, "action", "list")),
                topic_id=topic_arg,
                name=str(getattr(args, "topic_name", "")),
                description=str(getattr(args, "topic_description", "")),
            )
        if command == "fetch":
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            if bool(args.live):
                _recommend_dagster_for_live()
            return _do_fetch(
                settings,
                source_id=str(args.fetch_source_id),
                report_date=report_date,
                limit=int(args.limit),
                dry_run=not bool(args.live),
                topic_id=topic_arg,
            )
        if command == "run" or command == "digest" or (command == "audit" and sub_action == "run"):
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            if command == "run":
                if bool(getattr(args, "live", False)):
                    _recommend_dagster_for_live()
                source_mode = (
                    "live"
                    if getattr(args, "live", False)
                    else "blobs"
                    if getattr(args, "from_blobs", False)
                    else "fixtures"
                )
                run_tier = getattr(args, "run_tier", None)
                run_kwargs: dict[str, Any] = {
                    "report_date": report_date,
                    "dry_run": args.dry_run,
                    "run_id": getattr(args, "run_id", None),
                    "verbose": args.verbose,
                }
                if topic_arg is not None:
                    run_kwargs["topic_id"] = topic_arg
                if source_mode != "fixtures":
                    run_kwargs["source_mode"] = source_mode
                if run_tier is not None:
                    run_kwargs["tier"] = int(run_tier)
                return _do_run(settings, **run_kwargs)
            provenance = cast(AcquisitionProvenance, str(getattr(args, "provenance", "fixture")))
            if command == "audit" and sub_action == "run":
                return _do_audit(
                    settings,
                    report_date=report_date,
                    run_id=getattr(args, "run_id", None),
                    out=getattr(args, "out", None),
                    topic_id=topic_arg,
                    provenance=provenance,
                )
            if topic_arg is not None:
                return _do_digest(
                    settings,
                    report_date=report_date,
                    out=getattr(args, "out", None),
                    topic_id=topic_arg,
                    provenance=provenance,
                )
            return _do_digest(
                settings,
                report_date=report_date,
                out=getattr(args, "out", None),
                provenance=provenance,
            )
        if command == "audit" and sub_action == "quotes":
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            return _do_audit_quotes(
                settings,
                report_date=report_date,
                topic_id=topic_arg,
                limit=int(getattr(args, "missed_limit", 20)),
                max_cost=getattr(args, "max_cost", None),
                execute=bool(getattr(args, "execute", False)),
                provenance=cast(
                    AcquisitionProvenance, str(getattr(args, "provenance", "live_feed"))
                ),
                source_id=getattr(args, "audit_source_id", None),
            )
        if command == "audit" and sub_action == "data":
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            return _do_audit_data(
                settings,
                report_date=report_date,
                topic_id=topic_arg,
                limit=int(getattr(args, "data_limit", 20)),
                max_cost=getattr(args, "data_max_cost", None),
                execute=bool(getattr(args, "execute", False)),
                apply=bool(getattr(args, "apply", False)),
                provenance=cast(
                    AcquisitionProvenance, str(getattr(args, "data_provenance", "live_feed"))
                ),
                source_id=getattr(args, "data_source_id", None),
            )
        if command == "logs":
            run_id = getattr(args, "run_id", None)
            if not run_id:
                raise ConfigError("logs requires --run-id")
            return _do_logs(settings, run_id=run_id, trace_id=getattr(args, "trace_id", None))
        if command == "eval":
            gold_set = getattr(args, "gold_set", None) or settings.gold_set_version
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            split = getattr(args, "split", None)
            if split is not None:
                return _do_eval(
                    settings,
                    gold_set=gold_set,
                    report_date=report_date,
                    split=split,
                    full=bool(getattr(args, "full", False)),
                )
            return _do_eval(
                settings,
                gold_set=gold_set,
                report_date=report_date,
                full=bool(getattr(args, "full", False)),
            )
        if command == "export":
            report_date = _parse_report_date(getattr(args, "date", None), settings)
            provenance = cast(AcquisitionProvenance, str(getattr(args, "provenance", "fixture")))
            export_kwargs: dict[str, Any] = {
                "report_date": report_date,
                "out": getattr(args, "out", None),
                "from_db": bool(getattr(args, "from_db", False)),
                "context": getattr(args, "context", None),
                "max_tokens": int(getattr(args, "max_tokens", 4000)),
                "provenance": provenance,
            }
            if topic_arg is not None:
                export_kwargs["topic_id"] = topic_arg
            return _do_export(settings, **export_kwargs)
        if command == "backfill":
            if bool(getattr(args, "live", False)):
                _recommend_dagster_for_live()
            start = (
                _parse_report_date(args.from_date, settings)
                if getattr(args, "from_date", None)
                else settings.backfill_start
            )
            end = (
                _parse_report_date(args.to_date, settings)
                if getattr(args, "to_date", None)
                else settings.report_date
            )
            backfill_kwargs: dict[str, Any] = {
                "start": start,
                "end": end,
                "dry_run": args.dry_run,
                "max_cost": getattr(args, "max_cost", None),
                "allow_paid": bool(getattr(args, "allow_paid", False)),
                "max_calls": getattr(args, "max_calls", None),
            }
            if getattr(args, "execute", False):
                backfill_kwargs["execute"] = True
            if topic_arg is not None:
                backfill_kwargs["topic_id"] = topic_arg
            if getattr(args, "source_ids", None):
                backfill_kwargs["source_ids"] = set(args.source_ids)
            if getattr(args, "retry_empty", False):
                backfill_kwargs["retry_empty"] = True
            if getattr(args, "retry_partial", False):
                backfill_kwargs["retry_partial"] = True
            if getattr(args, "browser", False):
                backfill_kwargs["browser"] = True
            if getattr(args, "live", False):
                backfill_kwargs["source_mode"] = "live"
                backfill_kwargs["provenance"] = "live_feed"
            elif getattr(args, "from_blobs", False):
                backfill_kwargs["source_mode"] = "blobs"
            return _do_backfill(settings, _BackfillRequest(**backfill_kwargs))
        if command == "graph":
            action = str(getattr(args, "graph_action", "") or "")
            from .graph import (
                _do_graph_context,
                _do_graph_divergence,
                _do_graph_init,
                _do_graph_lineage,
                _do_graph_speaker,
                _do_graph_status,
                _do_graph_sync,
            )

            if action == "init":
                return _do_graph_init(settings)
            if action == "status":
                return _do_graph_status(settings)
            if action == "sync":
                report_date = _parse_report_date(getattr(args, "date", None), settings)
                return _do_graph_sync(
                    settings,
                    from_db=bool(getattr(args, "from_db", False)),
                    report_date=report_date,
                    topic_id=topic_arg,
                    include_fixtures=bool(getattr(args, "include_fixtures", False)),
                )
            if action == "lineage":
                return _do_graph_lineage(settings, quote_id=str(args.quote_id))
            if action == "speaker":
                return _do_graph_speaker(settings, speaker=str(args.name), topic_id=topic_arg)
            if action == "divergence":
                return _do_graph_divergence(
                    settings, topic_id=topic_arg, section_id=getattr(args, "section_id", None)
                )
            if action == "context":
                return _do_graph_context(
                    settings,
                    topic_id=topic_arg,
                    section_id=getattr(args, "section_id", None),
                    max_tokens=int(getattr(args, "max_tokens", 4000)),
                    limit=int(getattr(args, "limit", 25)),
                )
    except (
        ValidationError,
        PydanticValidationError,
        MediaQuotesError,
        FileExistsError,
        FileNotFoundError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return (
            EXIT_CONFIG
            if isinstance(
                exc,
                (
                    ConfigError,
                    BudgetExceededError,
                    PydanticValidationError,
                    FileNotFoundError,
                ),
            )
            else EXIT_FAILURE
        )
    parser.error(f"unknown command: {args.command}")
    return EXIT_FAILURE
