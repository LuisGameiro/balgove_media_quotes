"""Pass 3 — bounded historical backfill over rights-gated archive discovery.

Discovery and download use the same host allowlist as live collection. Local inference is
the default; paid modes require --allow-paid with a hard --max-calls cap.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..adapters import BlobCache, FixtureSource, build_adapter
from ..ai.metering import current_meter
from ..cli.common import (
    _MAX_BACKFILL_DAYS,
    _load_registry,
    _load_source_configs,
    _load_topic_pack,
    _queue_lock,
)
from ..config import DEFAULT_TOPIC_ID, Settings
from ..exceptions import BudgetExceededError, ConfigError
from ..observability import observation_span
from ..pipeline import run_daily_pipeline
from ..processing.export import atomic_write_text
from .archive import discover_historical_articles
from .browser import BrowserPageFetcher
from .fetch import TokenBucket, fetch_policy_from
from .live import fetch_url_documents

_DONE_STATUSES = {"succeeded", "partial"}
# shortcut: bounded per-source parallelism; raise only if APIs allow more concurrent fetches.
_SOURCE_WORKERS = 4


class _SharedTokenBucket(TokenBucket):
    """One token bucket for every source worker, so the fetch rate stays global."""

    def __init__(self, rate_per_second: float) -> None:
        super().__init__(rate_per_second)
        self._lock = threading.Lock()

    def allow(self, now: float) -> bool:
        with self._lock:
            return super().allow(now)


def _manifest_path(
    settings: Settings,
    start: date,
    end: date,
    topic_id: str,
    source_ids: set[str] | None = None,
) -> Path:
    safe_topic = re.sub(r"[^a-z0-9_-]+", "-", topic_id.strip().lower()).strip("-") or "topic"
    if source_ids:
        digest = hashlib.sha256(",".join(sorted(source_ids)).encode()).hexdigest()[:10]
    else:
        digest = "all"
    return (
        settings.audit_dir
        / "backfills"
        / f"backfill-{start.isoformat()}-{end.isoformat()}-{safe_topic}-{digest}.json"
    )


def _load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"corrupt backfill manifest {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ConfigError(f"corrupt backfill manifest {path}: expected a JSON object")
    return payload


def _save_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    atomic_write_text(
        path, json.dumps(dict(manifest), ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    )


def _summarise(
    manifest_path: Path,
    manifest: Mapping[str, Any],
    days: list[date],
    *,
    discovered: int,
    fetched: int,
    max_cost: float,
    retry_empty: bool,
    retry_partial: bool = False,
    paid_calls: int = 0,
    call_stats: dict[str, int] | None = None,
    orchestrator_run_id: str | None = None,
) -> dict[str, Any]:
    completed = dict(manifest.get("completed", {}))
    statuses = [str(completed.get(day.isoformat(), {}).get("status", "pending")) for day in days]
    return {
        "manifest": str(manifest_path),
        "run_id": manifest.get("run_id", ""),
        "orchestrator_run_id": orchestrator_run_id or manifest.get("orchestrator_run_id", ""),
        "start": manifest.get("start", days[0].isoformat() if days else ""),
        "end": manifest.get("end", days[-1].isoformat() if days else ""),
        "topic_id": manifest.get("topic_id", ""),
        "days": len(days),
        "quotes": sum(int(state.get("quotes", 0)) for state in completed.values()),
        "gaps": sum(int(state.get("gaps", 0)) for state in completed.values()),
        "statuses": {status: statuses.count(status) for status in sorted(set(statuses))},
        "discovered": discovered,
        "fetched": fetched,
        "issues": list(manifest.get("issues", [])),
        "max_cost": max_cost,
        "retry_empty": retry_empty,
        "retry_partial": retry_partial,
        "paid_calls": paid_calls,
        "call_stats": dict(call_stats or {}),
        "completed": completed,
    }


def _collect_source(
    row: Any,
    *,
    settings: Settings,
    configs: Mapping[str, Any],
    cache: BlobCache,
    policy: Any,
    bucket: TokenBucket,
    topic_pack: Any,
    start: date,
    end: date,
    pending_dates: set[str],
    active_topic_id: str,
    browser: bool = False,
) -> tuple[str, dict[str, dict[str, list[str]]], int, int, list[str], bool]:
    """Discover and fetch one source; return private results for the caller to merge."""
    source_id = str(row.source_id)
    refs: dict[str, dict[str, list[str]]] = {}
    issues: list[str] = []
    discovered = 0
    fetched = 0
    page_fetcher: Callable[[str], bytes] | None = None
    browser_session: BrowserPageFetcher | None = None
    try:
        config = configs.get(source_id)
        if config is None:
            return (
                source_id,
                refs,
                0,
                0,
                [f"{source_id}: no source config for archive discovery"],
                False,
            )
        if browser and source_id == "reuters":
            profile_dir = settings.blob_dir.parent / "private" / "reuters-browser"
            profile_dir.mkdir(parents=True, exist_ok=True)
            browser_session = BrowserPageFetcher(
                row,
                profile_dir=profile_dir,
                extra_hosts=frozenset(config.content_hosts) | frozenset(config.redirect_hosts),
            )
            browser_session.__enter__()
            page_fetcher = browser_session.fetch
        archive_policy = policy.model_copy(
            update={"requests_per_second": settings.archive_requests_per_second}
        )
        result = discover_historical_articles(
            row,
            config,
            start=start,
            end=end,
            topic_id=active_topic_id,
            policy=archive_policy,
            limit=settings.archive_article_limit,
            topic_pack=topic_pack,
            page_fetcher=page_fetcher,
            bucket=bucket,
        )
        issues.extend(f"{source_id}: {error}" for error in result.errors)
        discovered += len(result.candidates)
        url_dates = cache.read_url_dates(source_id)
        verified: dict[str, str] = {}
        items = []
        for article in result.candidates:
            known = url_dates.get(article.url)
            if known is not None and known not in pending_dates:
                continue  # a previous run proved this URL is outside the window
            items.append(
                {"url": article.url, "title": article.title, "published": article.published}
            )
        if not items:
            return source_id, refs, discovered, fetched, issues, True
        articles = fetch_url_documents(
            row,
            items,
            policy=archive_policy,
            bucket=bucket,
            cache=cache,
            extra_hosts=frozenset([*config.content_hosts, *config.redirect_hosts]),
            redirect_hosts=frozenset(config.redirect_hosts),
            provenance="live_feed",
            discovered_via="archive",
            concurrency=settings.archive_fetch_concurrency,
            max_retries=2,
            page_fetcher=page_fetcher,
        )
        adapter = build_adapter(
            row,
            FixtureSource(settings.blob_dir),
            topic_pack=topic_pack,
            source_config=config,
            extraction_fallback=settings.extraction_fallback,
        )
        for fetched_article in articles:
            try:
                if fetched_article.error or not fetched_article.blob_path:
                    issues.append(
                        f"{source_id}: fetch failed for {fetched_article.url}: "
                        f"{fetched_article.error or 'no blob path'}"
                    )
                    continue
                raw = fetched_article.raw or Path(fetched_article.blob_path).read_bytes()
                metadata = adapter.parse_metadata(raw, source_url=fetched_article.url)
                published = str(metadata.get("publication_date") or "")[:10]
                try:
                    day = date.fromisoformat(published)
                except ValueError:
                    issues.append(f"{source_id}: undated article {fetched_article.url}")
                    continue
                if day.isoformat() not in pending_dates:
                    issues.append(
                        f"{source_id}: out-of-window or completed article "
                        f"{fetched_article.url} published {day}"
                    )
                    continue
                # Only cache a date after it agrees with the requested window. A transient
                # metadata error must not suppress the URL on every later backfill.
                verified[fetched_article.url] = day.isoformat()
                ref = f"fixture://{source_id}/{Path(fetched_article.blob_path).name}"
                refs.setdefault(day.isoformat(), {}).setdefault(source_id, []).append(ref)
                fetched += 1
            except ConfigError:
                raise
            except Exception as exc:
                issues.append(f"{source_id}: article {fetched_article.url} failed: {exc}")
                continue
        url_dates_path = cache.url_dates_path(source_id)
        if url_dates_path is None:
            issues.append(f"{source_id}: could not persist url dates: invalid source id")
        else:
            try:
                with _queue_lock(url_dates_path):
                    # Another backfill may have verified dates since our discovery read.
                    current = cache.read_url_dates(source_id)
                    cache.write_url_dates(source_id, {**current, **verified})
            except Exception as exc:
                issues.append(f"{source_id}: could not persist url dates: {exc}")
    except ConfigError:
        raise
    except Exception as exc:
        issues.append(f"{source_id}: archive discovery/fetch failed: {exc}")
    finally:
        if browser_session is not None:
            browser_session.__exit__(None, None, None)
            browser_session = None
    return source_id, refs, discovered, fetched, issues, True


def run_historical_backfill(
    settings: Settings,
    *,
    start: date,
    end: date,
    max_cost: float,
    topic_id: str | None = None,
    source_ids: set[str] | None = None,
    retry_empty: bool = False,
    retry_partial: bool = False,
    allow_paid: bool = False,
    browser: bool = False,
    orchestrator_run_id: str | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    """Run a backfill under an optional tracing span.

    No outer advisory lock: discovery spans days and the per-day ``run_daily_pipeline``
    takes the shared lock only while persisting, so the daemon is not starved.
    """
    with observation_span(
        settings,
        "mq.historical_backfill",
        {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "topic_id": str(
                topic_id or getattr(settings, "active_topic", DEFAULT_TOPIC_ID) or DEFAULT_TOPIC_ID
            ),
            "sources": str(len(source_ids)) if source_ids is not None else "all",
        },
    ):
        return _run_historical_backfill_impl(
            settings,
            start=start,
            end=end,
            max_cost=max_cost,
            topic_id=topic_id,
            source_ids=source_ids,
            retry_empty=retry_empty,
            retry_partial=retry_partial,
            allow_paid=allow_paid,
            browser=browser,
            orchestrator_run_id=orchestrator_run_id,
            cancel_check=cancel_check,
        )


def _run_historical_backfill_impl(
    settings: Settings,
    *,
    start: date,
    end: date,
    max_cost: float,
    topic_id: str | None = None,
    source_ids: set[str] | None = None,
    retry_empty: bool = False,
    retry_partial: bool = False,
    allow_paid: bool = False,
    browser: bool = False,
    orchestrator_run_id: str | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    """Discover, fetch and run the archive pipeline for every day in ``start..end``."""
    if end < start:
        raise ConfigError("--to must not precede --from")
    if (end - start).days + 1 > _MAX_BACKFILL_DAYS:
        raise ConfigError(f"backfill span exceeds the {_MAX_BACKFILL_DAYS}-day limit")
    if max_cost is None or max_cost <= 0:
        raise ConfigError("--max-cost must be present and positive to execute a backfill")
    llm_provider = str(settings.llm_provider).strip().lower()
    translation_mode = str(settings.translation_mode).strip().lower()
    ai_judge_mode = str(settings.ai_judge_mode).strip().lower()
    paid_modes = llm_provider != "local" or translation_mode != "off" or ai_judge_mode != "off"
    if paid_modes and not allow_paid:
        raise ConfigError(
            "historical backfill requires local inference by default; pass --inference offline "
            "to force it for this run, or configure --allow-paid with --max-calls"
        )
    if allow_paid:
        if not paid_modes:
            raise ConfigError("--allow-paid requires a paid provider in the effective settings")
        if current_meter() is None:
            raise ConfigError("--allow-paid requires a metered run (--max-calls)")

    active_topic_id = str(
        topic_id or getattr(settings, "active_topic", DEFAULT_TOPIC_ID) or DEFAULT_TOPIC_ID
    )
    manifest_path = _manifest_path(settings, start, end, active_topic_id, source_ids)
    manifest = _load_manifest(manifest_path)
    manifest.setdefault(
        "run_id", f"backfill-{start.isoformat()}-{end.isoformat()}-{active_topic_id}"
    )
    if orchestrator_run_id:
        manifest["orchestrator_run_id"] = orchestrator_run_id
    manifest.update(
        {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "topic_id": active_topic_id,
        }
    )
    completed: dict[str, Any] = manifest.setdefault("completed", {})
    issues: list[str] = manifest.setdefault("issues", [])
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    done_statuses = {"succeeded"}
    if not retry_empty:
        done_statuses.add("empty")
    if not retry_partial:
        done_statuses.add("partial")
    pending = [
        day for day in days if completed.get(day.isoformat(), {}).get("status") not in done_statuses
    ]
    meter = current_meter()
    if not pending:
        # Full resume: no discovery, no fetch, no pipeline calls.
        return _summarise(
            manifest_path,
            manifest,
            days,
            discovered=0,
            fetched=0,
            max_cost=max_cost,
            retry_empty=retry_empty,
            retry_partial=retry_partial,
            paid_calls=meter.calls if meter is not None else 0,
            call_stats=meter.stats() if meter is not None else {},
            orchestrator_run_id=orchestrator_run_id,
        )
    pending_dates = {day.isoformat() for day in pending}
    discover_start, discover_end = min(pending), max(pending)

    policy = fetch_policy_from(settings)
    bucket = _SharedTokenBucket(settings.archive_requests_per_second)
    topic_pack = _load_topic_pack(settings, active_topic_id, strict=topic_id is not None)
    configs = _load_source_configs(settings)
    cache = BlobCache(settings.blob_dir)
    refs_by_date: dict[str, dict[str, list[str]]] = {}
    discovered = 0
    fetched = 0

    rows = [
        row
        for row in _load_registry(settings)
        if (source_ids is None or row.source_id in source_ids) and row.usable
    ]

    # Discovery and fetch are I/O bound, so run sources in a bounded pool. Results are
    # merged in registry order, keeping issues and refs deterministic.
    def collect(
        row: Any,
    ) -> tuple[str, dict[str, dict[str, list[str]]], int, int, list[str], bool]:
        return _collect_source(
            row,
            settings=settings,
            configs=configs,
            cache=cache,
            policy=policy,
            bucket=bucket,
            topic_pack=topic_pack,
            start=discover_start,
            end=discover_end,
            pending_dates=pending_dates,
            active_topic_id=active_topic_id,
            browser=browser,
        )

    if len(rows) <= 1:
        results = [collect(row) for row in rows]
    else:
        with ThreadPoolExecutor(max_workers=min(_SOURCE_WORKERS, len(rows))) as pool:
            futures = {pool.submit(collect, row): index for index, row in enumerate(rows)}
            ordered: list[Any] = [None] * len(rows)
            for future in as_completed(futures):
                ordered[futures[future]] = future.result()
            results = ordered

    for _source_id, part, discovered_part, fetched_part, source_issues, _processed in results:
        for day_key, by_source in part.items():
            target = refs_by_date.setdefault(day_key, {})
            for part_source_id, urls in by_source.items():
                target.setdefault(part_source_id, []).extend(urls)
        discovered += discovered_part
        fetched += fetched_part
        issues.extend(source_issues)

    def save_manifest() -> None:
        with _queue_lock(manifest_path):
            # A finished day from another backfill must survive our stale local result.
            disk_manifest = _load_manifest(manifest_path)
            disk = disk_manifest.get("completed", {})
            for day_key, stored in disk.items():
                local_status = completed.get(day_key, {}).get("status")
                disk_status = stored.get("status")
                if (disk_status == "succeeded" and local_status != "succeeded") or (
                    disk_status in _DONE_STATUSES and local_status in {"empty", "pending"}
                ):
                    completed[day_key] = stored
                else:
                    completed.setdefault(day_key, stored)
            manifest["completed"] = completed
            # Issues from a concurrent writer must not be lost; merge and dedupe while
            # keeping the in-memory list identity so later appends still land in manifest.
            merged_issues: list[str] = []
            seen_issues: set[str] = set()
            for issue in [*disk_manifest.get("issues", []), *issues]:
                if issue not in seen_issues:
                    seen_issues.add(issue)
                    merged_issues.append(issue)
            issues[:] = merged_issues
            manifest["updated_at"] = datetime.now(UTC).isoformat()
            _save_manifest(manifest_path, manifest)

    for index, day in enumerate(days):
        key = day.isoformat()
        if cancel_check is not None and cancel_check():
            issues.append(f"{key}: cancelled by operator; remaining days skipped")
            for pending_day in days[index:]:
                completed[pending_day.isoformat()] = {
                    "status": "skipped",
                    "quotes": 0,
                    "gaps": 0,
                    "run_id": "",
                }
            save_manifest()
            break
        if completed.get(key, {}).get("status") in done_statuses:
            continue
        refs = refs_by_date.get(key, {})
        if not any(refs.values()):
            # No prefetched refs: record the day as empty without a pipeline run.
            completed[key] = {"status": "empty", "quotes": 0, "gaps": 0, "run_id": ""}
        else:
            try:
                outcome = run_daily_pipeline(
                    settings,
                    report_date=day,
                    pipeline="mq-backfill-archive",
                    topic_id=active_topic_id,
                    source_mode="archive",
                    provenance="live_feed",
                    prefetched_refs=refs,
                    source_ids=source_ids,
                )
            except BudgetExceededError as exc:
                issues.append(f"{key}: {exc}; remaining days skipped")
                for pending_day in days[index:]:
                    completed[pending_day.isoformat()] = {
                        "status": "skipped",
                        "quotes": 0,
                        "gaps": 0,
                        "run_id": "",
                    }
                save_manifest()
                break
            completed[key] = {
                "status": outcome.status,
                "quotes": len(outcome.records),
                "gaps": len(outcome.gaps),
                "run_id": outcome.run_id,
            }
        meter = current_meter()
        manifest.update(meter.stats() if meter is not None else {})
        save_manifest()

    meter = current_meter()
    return _summarise(
        manifest_path,
        manifest,
        days,
        discovered=discovered,
        fetched=fetched,
        max_cost=max_cost,
        retry_empty=retry_empty,
        retry_partial=retry_partial,
        paid_calls=meter.calls if meter is not None else 0,
        call_stats=meter.stats() if meter is not None else {},
        orchestrator_run_id=orchestrator_run_id,
    )
