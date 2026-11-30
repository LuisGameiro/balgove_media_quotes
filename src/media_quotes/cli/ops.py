"""Operational CLI commands: backfill estimates, sources, topics, digests, exports, dashboard."""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, cast

from ..ai.llm import make_provider
from ..ai.metering import CallMeter, call_meter
from ..config import DEFAULT_TOPIC_ID, Settings
from ..enums import AcquisitionProvenance
from ..exceptions import ConfigError
from ..ingestion.admission import probe_source_live
from ..processing.digest import write_digest
from ..processing.export import atomic_write_text, local_store_path, read_jsonl, write_jsonl
from ..registry import SourceRegistryRow
from ..risk_controls import budget_gate, estimate_backfill
from ..source_configs import scaffold_source_config, sync_sources_to_csv
from ..topics import list_topic_packs, load_topic_pack, scaffold_topic_pack
from .common import (
    _ARTICLES_PER_HOUR,
    _ARTICLES_PER_SOURCE_DAY,
    _CALLS_PER_ARTICLE,
    _MAX_BACKFILL_DAYS,
    _NOTICE,
    _PRICE_PER_CALL,
    EXIT_FAILURE,
    EXIT_GAPS,
    EXIT_OK,
    _digest_path,
    _load_registry,
    _load_source_configs,
    _load_topic_pack,
    _read_json,
    _window,
)


def _resolve_backfill_rows(
    settings: Settings, source_ids: set[str] | None
) -> list[SourceRegistryRow]:
    """Resolve backfill rows: explicit ids win at any tier; otherwise exclude tier 4."""
    rows = _load_registry(settings)
    if source_ids is None:
        # Tiers are categories now, so backfill is gated on usability, not a tier number.
        return [row for row in rows if row.usable]
    by_id = {row.source_id: row for row in rows}
    unknown = source_ids - by_id.keys()
    if unknown:
        raise ConfigError(f"unknown --source-id: {', '.join(sorted(unknown))}")
    return [by_id[source_id] for source_id in sorted(source_ids)]


def _observed_cache_rate(
    settings: Settings,
    start: date,
    end: date,
    topic_id: str,
    source_ids: set[str] | None,
    base_calls: int,
) -> float | None:
    """Read a prior identical run's paid-call rate to calibrate the next estimate."""
    from ..ingestion.backfill import _load_manifest, _manifest_path

    path = _manifest_path(settings, start, end, topic_id, source_ids)
    manifest = _load_manifest(path)
    if not manifest or "paid_calls" not in manifest:
        return None
    attempted = int(manifest.get("attempted_calls", 0) or 0) or base_calls
    paid = int(manifest.get("paid_calls", 0) or 0)
    if attempted <= 0:
        return None
    return min(1.0, max(0.0, 1.0 - paid / attempted))


@dataclass(frozen=True, slots=True)
class _BackfillRequest:
    """Grouped keyword arguments for :func:`_do_backfill`."""

    start: date
    end: date
    dry_run: bool
    max_cost: float | None
    execute: bool = False
    topic_id: str | None = None
    source_mode: str = "fixtures"
    provenance: AcquisitionProvenance = "fixture"
    source_ids: set[str] | None = None
    retry_empty: bool = False
    retry_partial: bool = False
    allow_paid: bool = False
    max_calls: int | None = None
    browser: bool = False


def _do_backfill(  # pragma: no cover
    settings: Settings,
    request: _BackfillRequest | None = None,
    **legacy: Any,
) -> int:
    # shortcut: untyped legacy kwargs stay accepted, drop when every caller passes _BackfillRequest.
    if request is None:
        request = _BackfillRequest(**legacy)
    start = request.start
    end = request.end
    dry_run = request.dry_run
    max_cost = request.max_cost
    execute = request.execute
    topic_id = request.topic_id
    source_mode = request.source_mode
    provenance = request.provenance
    source_ids = request.source_ids
    retry_empty = request.retry_empty
    retry_partial = request.retry_partial
    allow_paid = request.allow_paid
    max_calls = request.max_calls
    browser = request.browser
    if end < start:
        raise ConfigError("--to must not precede --from")
    span = (end - start).days + 1
    if span > _MAX_BACKFILL_DAYS:
        raise ConfigError(f"backfill span exceeds the {_MAX_BACKFILL_DAYS}-day limit")
    if allow_paid and (max_calls is None or max_calls <= 0):
        raise ConfigError("--allow-paid requires a positive --max-calls")
    meter = CallMeter(max_calls) if allow_paid and max_calls is not None else None
    rows = _resolve_backfill_rows(settings, source_ids)
    resolved_ids = {row.source_id for row in rows}
    base = estimate_backfill(
        articles_per_source_day=_ARTICLES_PER_SOURCE_DAY,
        sources=max(1, len(rows)),
        days=span,
        calls_per_article=_CALLS_PER_ARTICLE,
        price_per_call=_PRICE_PER_CALL,
        articles_per_hour=_ARTICLES_PER_HOUR,
    )
    cached_hashes = 0
    for day in range(span):
        current = start + timedelta(days=day)
        path = local_store_path(
            settings.export_dir, current, topic_id=topic_id, provenance=provenance
        )
        if not path.is_file():
            continue
        # Only hashes are needed: never parse hundreds of full records into memory.
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict) and isinstance(payload.get("content_hash"), str):
                    cached_hashes += 1
    observed_rate = (
        _observed_cache_rate(
            settings,
            start,
            end,
            topic_id or DEFAULT_TOPIC_ID,
            source_ids,
            base.calls,
        )
        if source_mode == "live" and provenance == "live_feed"
        else None
    )
    cache_rate = (
        observed_rate if observed_rate is not None else min(1.0, cached_hashes / max(1, base.calls))
    )
    estimate = estimate_backfill(
        articles_per_source_day=_ARTICLES_PER_SOURCE_DAY,
        sources=max(1, len(rows)),
        days=span,
        calls_per_article=_CALLS_PER_ARTICLE,
        price_per_call=_PRICE_PER_CALL,
        articles_per_hour=_ARTICLES_PER_HOUR,
        expected_cache_hit_rate=cache_rate,
    )
    note = "budget not capped"
    if source_mode == "live":
        note = (
            f"paid inference is metered; hard cap {max_calls} live call(s)"
            if allow_paid
            else "paid inference is disabled; actual paid calls are zero (operator cap only)"
        )
        print(f"Archive backfill: {note}.")
        if max_cost is not None:
            budget_gate(estimate, max_cost)  # the cost ceiling applies to live runs too
    elif max_cost is not None:
        note = budget_gate(estimate, max_cost)
    print(
        f"Backfill {start}..{start + timedelta(days=span - 1)} ({span} day(s)): "
        f"~{estimate.articles} articles, {estimate.calls} billed calls, "
        f"${estimate.cost:.2f}, ~{estimate.duration_hours}h."
    )
    print(
        f"Cache-hit summary: {cached_hashes} stored content hash(es), "
        f"assumed hit rate {cache_rate:.2%}"
        + (" (calibrated from prior paid calls)" if observed_rate is not None else "")
        + "."
    )
    if execute and source_mode == "live" and (max_cost is None or max_cost <= 0):
        raise ConfigError("--max-cost must be present and positive for an archive backfill")
    if execute and max_cost is None:
        raise ConfigError("--max-cost is required to execute a backfill")
    if execute and not dry_run:
        with call_meter(meter):
            if source_mode == "live":
                from ..ingestion.backfill import run_historical_backfill

                if max_cost is None:
                    raise ConfigError("--max-cost is required to execute a backfill")
                print(f"Budget: {note}; executing bounded historical backfill (archive).")
                summary = run_historical_backfill(
                    settings,
                    start=start,
                    end=end,
                    max_cost=max_cost,
                    topic_id=topic_id,
                    # An unfiltered CLI backfill must stay canonical; resolved_ids is only
                    # for the estimate and row resolution above.
                    source_ids=source_ids,
                    retry_empty=retry_empty,
                    retry_partial=retry_partial,
                    allow_paid=allow_paid,
                    browser=browser,
                )
                summary["paid_calls"] = meter.calls if meter is not None else 0
                summary["call_stats"] = meter.stats() if meter is not None else {}
                print(f"Manifest: {summary['manifest']}")
                print(
                    f"Backfill summary: {json.dumps(summary, ensure_ascii=False, sort_keys=True)}"
                )
                return EXIT_GAPS if summary["gaps"] else EXIT_OK

            from ..pipeline import run_daily_pipeline

            print(f"Budget: {note}; executing bounded historical backfill ({source_mode}).")
            total_quotes = 0
            total_gaps = 0
            persisted_quotes = 0
            for day_offset in range(span):
                current = start + timedelta(days=day_offset)
                result = run_daily_pipeline(
                    settings,
                    report_date=current,
                    dry_run=False,
                    pipeline="mq-backfill",
                    topic_id=topic_id,
                    source_mode=source_mode,
                    provenance=provenance,
                    source_ids=resolved_ids,
                )
                total_quotes += len(result.records)
                total_gaps += len(result.gaps)
                persisted_quotes += int(result.persistence.get("stored_quotes", 0))
            print(
                f"Backfill executed: {span} day(s), {total_quotes} verified quote(s), "
                f"{total_gaps} coverage gap(s), "
                f"{persisted_quotes} Postgres quote row(s) persisted."
            )
            if meter is not None:
                print(f"Live model calls: {meter.calls} (cap {meter.max_calls}).")
            return EXIT_GAPS if total_gaps else EXIT_OK

    print(f"Budget: {note}; pass --execute to run daily partitions for this period.")
    if not dry_run:
        print("Estimate only (no --execute flag): no pipeline partitions were executed.")

    if settings.persist_to_postgres:
        from ..db.repository import finish_pipeline_run, start_pipeline_run
        from ..pipeline import default_session_context

        run_id = f"backfill-{start.isoformat()}-{end.isoformat()}"
        stats = {
            **asdict(estimate),
            "max_cost": max_cost,
            "budget_note": note,
            "span_days": span,
            "cached_hashes": cached_hashes,
        }
        with default_session_context(settings) as session:
            start_pipeline_run(
                session,
                run_id=run_id,
                pipeline="mq-backfill",
                partition_date=start,
                commit=False,
            )
            finish_pipeline_run(
                session, run_id=run_id, status="succeeded", stats=stats, commit=False
            )
            session.commit()
        print(f"Backfill estimate persisted to Postgres as run {run_id}.")
    return EXIT_OK


def _do_audit_quotes(
    settings: Settings,
    *,
    report_date: date,
    topic_id: str | None,
    limit: int,
    max_cost: float | None,
    execute: bool,
    provenance: AcquisitionProvenance = "live_feed",
    source_id: str | None = None,
) -> int:  # pragma: no cover
    import json

    from ..ai.metering import CallMeter, call_meter
    from ..ai.quote_audit import audit_missed_quotes, write_report

    with call_meter(CallMeter(max_calls=limit)):
        report, path = audit_missed_quotes(
            settings,
            report_date=report_date,
            topic_id=topic_id,
            limit=limit,
            max_cost=max_cost,
            execute=execute,
            provenance=provenance,
            source_id=source_id,
        )
    if execute:
        write_report(report, path)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    if execute:
        print(f"Missed-quote report: {path}")
    return EXIT_OK


def _do_audit_data(
    settings: Settings,
    *,
    report_date: date,
    topic_id: str | None,
    limit: int,
    max_cost: float | None,
    execute: bool,
    apply: bool,
    provenance: AcquisitionProvenance = "live_feed",
    source_id: str | None = None,
) -> int:  # pragma: no cover
    import json

    from ..ai.data_audit import audit_data, write_report
    from ..ai.metering import CallMeter, call_meter

    with call_meter(CallMeter(max_calls=limit)):
        report, path = audit_data(
            settings,
            report_date=report_date,
            topic_id=topic_id,
            limit=limit,
            max_cost=max_cost,
            execute=execute,
            apply=apply,
            provenance=provenance,
            source_id=source_id,
        )
    if execute:
        write_report(report, path)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    if execute:
        print(f"Data audit report: {path}")
    return EXIT_OK


def _do_sources(
    settings: Settings,
    *,
    tier: int | None,
    rights_status: str | None,
    action: str = "list",
    source_id: str | None = None,
    source_name: str | None = None,
    homepage_url: str | None = None,
    feed_url: str | None = None,
    language: str = "en",
    country_region: str = "Global",
    topic_id: str | None = None,
    probe: bool = False,
    live: bool = False,
    max_cost: float | None = None,
) -> int:  # pragma: no cover
    if action == "add":
        if not source_id or not homepage_url:
            raise ConfigError("sources --action add requires --source-id and --homepage-url")
        created = scaffold_source_config(
            source_id,
            source_name=source_name or source_id.upper(),
            homepage_url=homepage_url,
            feed_url=feed_url or "",
            tier=tier or 3,
            country_region=country_region,
            language=language,
            topic_id=topic_id or settings.active_topic,
            out_dir=settings.sources_dir,
        )
        print(f"Created source config: {created}")
        if probe and live:
            created_config = _load_source_configs(settings)[created.stem]
            report = probe_source_live(
                created_config, settings=settings, topic_id=topic_id or settings.active_topic
            )
            print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
            print(f"Admission report: {report['report_path']}")
        else:
            message = (
                "Admission probe requires fetched robots.txt/feed/article content; "
                "not run in offline mode (no network calls)."
            )
            if probe:
                message = "Admission probe requires --live; no network calls were made."
            print(message)
        print("Next: complete T0 rights review, then run `mq sources --action sync-csv`.")
        return EXIT_OK

    if action == "probe":
        if not source_id:
            raise ConfigError("sources --action probe requires --source-id")
        cleaned = source_id.strip().lower()
        if not live:
            print("Admission probe requires --live; no network calls were made.")
            return EXIT_OK
        config = _load_source_configs(settings).get(cleaned)
        if config is None:
            raise ConfigError(f"no source config for {cleaned!r} in {settings.sources_dir}")
        report = probe_source_live(
            config, settings=settings, topic_id=topic_id or settings.active_topic
        )
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
        print(f"Admission report: {report['report_path']}")
        return EXIT_OK

    if action == "backfill":
        if not source_id:
            raise ConfigError("sources --action backfill requires --source-id")
        if max_cost is None or max_cost <= 0:
            raise ConfigError("sources --action backfill requires a positive --max-cost")
        cleaned = source_id.strip().lower()
        registry_rows = {item.source_id: item for item in _load_registry(settings)}
        target_row = registry_rows.get(cleaned)
        if target_row is None or not target_row.usable:
            raise ConfigError(
                f"source {cleaned!r} is not usable for backfill; complete rights approval "
                "and run `mq sources --action sync-csv` before backfilling"
            )
        from ..ingestion.backfill import run_historical_backfill

        summary = run_historical_backfill(
            settings,
            start=settings.backfill_start,
            end=settings.report_date,
            max_cost=max_cost,
            topic_id=topic_id or settings.active_topic,
            source_ids={cleaned},
        )
        print(f"Backfill summary: {json.dumps(summary, ensure_ascii=False, sort_keys=True)}")
        return EXIT_GAPS if summary["gaps"] else EXIT_OK

    if action == "sync-csv":
        sources_n, routes_n = sync_sources_to_csv(
            settings.sources_dir,
            sources_csv=settings.sources_csv,
            routes_csv=settings.source_topics_csv,
        )
        print(
            f"Synced {sources_n} source(s) to {settings.sources_csv} and "
            f"{routes_n} route(s) to {settings.source_topics_csv}."
        )
        return EXIT_OK

    rows = _load_registry(settings)
    report_date = settings.report_date
    report = _read_json(settings.audit_dir / f"audit-{report_date.isoformat()}.json")
    if not report:
        from .audit import _audit_target_dir

        report = _read_json(
            _audit_target_dir(settings, settings.active_topic, provenance="fixture")
            / f"audit-{report_date.isoformat()}.json"
        )
    coverage = {
        str(item.get("source_id")): item
        for item in cast(list[dict[str, Any]], report.get("coverage", []))
    }
    printed = 0
    for row in rows:
        if tier is not None and row.tier != tier:
            continue
        if rights_status is not None and row.rights_status != rights_status:
            continue
        printed += 1
        cov = coverage.get(row.source_id, {})
        gate = "usable" if row.usable else "blocked"
        print(
            f"{row.source_id:<16} tier={row.tier} rights={row.rights_status:<20} "
            f"access={row.access_mode:<20} enabled={row.enabled!s:<5} gate={gate:<7} "
            f"coverage={cov.get('status', 'not-run')} quotes={cov.get('quotes', 0)}"
        )
    if not printed:
        print("No sources match the filters.")
    return EXIT_OK


def _do_topics(
    settings: Settings,
    *,
    action: str = "list",
    topic_id: str | None = None,
    name: str = "",
    description: str = "",
) -> int:  # pragma: no cover
    if action == "init":
        if not topic_id:
            raise ConfigError("topics --action init requires --topic <topic_id>")
        created = scaffold_topic_pack(
            topic_id,
            name=name,
            description=description,
            out_dir=settings.topics_dir,
        )
        print(f"Created topic pack: {created}")
        return EXIT_OK

    if action == "show":
        target = topic_id or settings.active_topic
        try:
            pack = load_topic_pack(target, settings.topics_dir)
        except (FileNotFoundError, ValueError) as exc:
            raise ConfigError(str(exc)) from exc
        print(json.dumps(pack.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return EXIT_OK

    packs = list_topic_packs(settings.topics_dir)
    if not packs:
        print(f"No topic packs found in {settings.topics_dir}.")
        return EXIT_OK
    for pack in packs:
        marker = "*" if pack.topic_id == settings.active_topic else " "
        sections = ", ".join(pack.section_ids())
        print(
            f"{marker} {pack.topic_id:<18} v{pack.version:<6} "
            f"rule={pack.relevance.rule_id:<18} sections=[{sections}]"
        )
    return EXIT_OK


def _do_digest(
    settings: Settings,
    *,
    report_date: date,
    out: str | None,
    topic_id: str | None = None,
    provenance: AcquisitionProvenance = "fixture",
) -> int:  # pragma: no cover
    active_topic_id = str(
        topic_id or getattr(settings, "active_topic", DEFAULT_TOPIC_ID) or DEFAULT_TOPIC_ID
    )
    topic_pack = _load_topic_pack(settings, active_topic_id, strict=topic_id is not None)
    records = read_jsonl(
        local_store_path(
            settings.export_dir, report_date, topic_id=active_topic_id, provenance=provenance
        )
    )
    if not records:
        print(
            f"no verified local quote store for {report_date}; "
            f"run `mq run --date {report_date}` first",
            file=sys.stderr,
        )
        return EXIT_FAILURE
    from datetime import UTC, datetime, time

    from ..pipeline import _LIVE_NOTICE
    from ..processing.curation import review_badge
    from .common import load_review_flags

    review_flags = load_review_flags(settings, provenance)
    now = datetime.combine(report_date, time(12, 0), tzinfo=UTC)
    review_badges: dict[str, str] = {}
    for flag in review_flags:
        badge = review_badge(flag, now=now)
        if badge:
            review_badges[flag.evidence.old_quote_id] = badge

    path = write_digest(
        records,
        report_date=report_date,
        window_start=_window(report_date, settings)[0],
        window_end=report_date,
        out_path=Path(out)
        if out
        else _digest_path(settings, report_date, topic_id=active_topic_id, provenance=provenance),
        sections_csv=settings.sections_csv,
        topic_pack=topic_pack,
        provider=make_provider(settings, topic_pack=topic_pack),
        obsolescence_flags=review_flags,
        review_badges=review_badges,
        notice=_LIVE_NOTICE if provenance != "fixture" else _NOTICE,
        now=now,
    )
    print(f"Digest {len(records)} quote(s): {path}")
    return EXIT_OK


def _do_export(
    settings: Settings,
    *,
    report_date: date,
    out: str | None,
    topic_id: str | None = None,
    from_db: bool = False,
    context: str | None = None,
    max_tokens: int = 4000,
    provenance: AcquisitionProvenance = "fixture",
) -> int:  # pragma: no cover
    active_topic_id = str(
        topic_id or getattr(settings, "active_topic", DEFAULT_TOPIC_ID) or DEFAULT_TOPIC_ID
    )
    if from_db:
        from ..db.repository import read_export_records
        from ..pipeline import default_session_context

        with default_session_context(settings) as session:
            records = read_export_records(
                session,
                report_date=report_date,
                window_days=settings.report_window_days,
                topic_id=active_topic_id,
                provenance=provenance,
            )
    else:
        records = read_jsonl(
            local_store_path(
                settings.export_dir, report_date, topic_id=active_topic_id, provenance=provenance
            )
        )
    if not records:
        print(
            "no verified local quote store; run `mq run --date ...` first",
            file=sys.stderr,
        )
        return EXIT_FAILURE
    # Default to the dated store read_jsonl/graph sync use, not a bare quotes.jsonl mirror.
    default_export = local_store_path(
        settings.export_dir,
        report_date,
        topic_id=active_topic_id,
        provenance=provenance,
    )
    path = Path(out) if out else default_export
    count = write_jsonl(records, path)
    print(f"Exported {count} schema-valid quote(s) to {path}")
    if context:
        from ..context_pack import build_context_pack

        pack = build_context_pack(records, max_tokens=max_tokens, topic_id=active_topic_id)
        context_path = Path(context)
        context_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(context_path, json.dumps(pack, ensure_ascii=False, indent=2) + "\n")
        print(
            f"Context pack {pack['manifest']['quote_count']} quote(s), "
            f"{pack['manifest']['token_estimate']}/{max_tokens} tokens: {context_path}"
        )
    return EXIT_OK


def _do_dashboard(settings: Settings) -> int:  # pragma: no cover
    installed = importlib.util.find_spec("streamlit") is not None
    message = (
        "Dashboard not launched in blocked mode; run `streamlit run src/media_quotes/dashboard.py`."
    )
    if not installed:
        message += " Install the `dashboard` extra first."
    print(message)
    print(f"Digests: {settings.digest_dir}; logs: {settings.logs_dir}; audit: {settings.audit_dir}")
    return EXIT_OK
