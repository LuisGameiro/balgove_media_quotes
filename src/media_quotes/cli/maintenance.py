"""Operator commands for review queue, retention planning and restore drills (offline)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from ..config import DEFAULT_TOPIC_ID, Settings
from ..db.locking import advisory_lock
from ..enums import AcquisitionProvenance
from ..exceptions import ConfigError
from ..governance.restore_drill import retention_readiness, verify_export_integrity
from ..pipeline import (
    JudgeDecisionSnapshot,
    JudgeProvider,
    ask_judge,
    make_judge,
    normalise_judge_decision,
)
from ..processing.export import local_store_path, read_jsonl
from ..risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag
from ..risk_controls.obsolescence import (
    VERDICTS,
    ReviewQueue,
    flag_with_judge_provenance,
    judge_obsolescence_verdict,
    obsolescence_judge_payload,
    pending_flags,
)
from ..risk_controls.retention import RetentionPolicy
from ..text_utils import require_safe_id
from .common import (
    EXIT_FAILURE,
    EXIT_OK,
    _queue_lock,  # compatibility alias: the lock now lives in cli.common
    _read_json,
    _write_json,
    load_review_flags,
    review_queue_path,
)


def _queue_path(settings: Settings, provenance: AcquisitionProvenance = "fixture") -> Path:
    return review_queue_path(settings, provenance)


def _load_queue(
    settings: Settings, provenance: AcquisitionProvenance = "fixture"
) -> dict[str, Any]:
    payload = _read_json(_queue_path(settings, provenance))
    return payload if isinstance(payload, dict) else {"flags": []}


@dataclass(frozen=True, slots=True)
class JudgeSuggestion:
    verdict: str
    decision: JudgeDecisionSnapshot

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "confidence": self.decision.confidence,
            "rationale": self.decision.rationale,
            "actor": self.decision.actor,
            "model_snapshot": self.decision.model_snapshot,
            "prompt_version": self.decision.prompt_version,
            "input_hash": self.decision.input_hash,
            "output_hash": self.decision.output_hash,
            "escalation_reason": self.decision.escalation_reason,
        }


def _judge_mode(settings: Settings) -> str:
    return str(getattr(settings, "ai_judge_mode", "off")).strip().lower()


def _review_judge(settings: Settings) -> JudgeProvider | None:
    if _judge_mode(settings) not in {"advisory", "decision"}:
        return None
    try:
        return make_judge(settings)
    except (ImportError, ValueError, KeyError, TypeError):
        return None


def _judge_suggestions(
    settings: Settings, judge: JudgeProvider, flags: list[ObsolescenceFlag]
) -> dict[str, JudgeSuggestion]:
    suggestions: dict[str, JudgeSuggestion] = {}
    for flag in pending_flags(flags):
        quote_id = flag.evidence.old_quote_id
        try:
            decision = normalise_judge_decision(
                ask_judge(
                    judge,
                    task="obsolescence_review",
                    payload=obsolescence_judge_payload(flag),
                )
            )
        except (TypeError, ValueError, RuntimeError) as exc:
            decision = JudgeDecisionSnapshot(
                task="obsolescence_review",
                verdict="escalated",
                confidence=0.0,
                rationale=f"judge unavailable: {exc}",
                actor="ai-judge",
                model_snapshot=str(getattr(settings, "ai_judge_model_snapshot", "") or ""),
                prompt_version=str(getattr(settings, "judge_prompt_version", "") or ""),
                input_hash="",
                output_hash="",
                escalation_reason=str(exc),
            )
        verdict = judge_obsolescence_verdict(decision)
        suggestions[quote_id] = JudgeSuggestion(verdict=verdict, decision=decision)
    return suggestions


def _do_review(
    settings: Settings,
    *,
    action: str,
    quote_id: str | None = None,
    verdict: str | None = None,
    reviewer: str = "Balgove Innovations",
    reason_code: str = "human-review",
    provenance: AcquisitionProvenance = "fixture",
) -> int:
    """List, seed, or decide pending obsolete flags using ReviewQueue (fail-closed)."""
    payload = _load_queue(settings, provenance)
    flags = load_review_flags(settings, provenance)
    mode = _judge_mode(settings)
    judge = _review_judge(settings) if action in {"list", "decide"} else None
    if judge is None:
        suggestions = {}
    elif action == "decide":
        # Only the flag being decided needs a judge call; the rest of the queue does not.
        selected = [flag for flag in flags if flag.evidence.old_quote_id == quote_id]
        suggestions = _judge_suggestions(settings, judge, selected)
    else:
        suggestions = _judge_suggestions(settings, judge, flags)

    if action == "list":
        pending = []
        for flag in pending_flags(flags):
            item = flag.model_dump(mode="json")
            suggestion = suggestions.get(flag.evidence.old_quote_id)
            if suggestion is not None:
                item["ai_judge"] = suggestion.as_json()
            pending.append(item)
        print(json.dumps(pending, ensure_ascii=False, sort_keys=True, indent=2))
        return EXIT_OK

    if action == "seed":
        with _queue_lock(_queue_path(settings, provenance)):
            payload = _load_queue(settings, provenance)
            flags = load_review_flags(settings, provenance)
            target_id = quote_id or "Q-20261119-0001"
            if any(flag.evidence.old_quote_id == target_id for flag in flags):
                print(f"review flag already exists: {target_id}")
                return EXIT_OK
            sample_flag = ObsolescenceFlag(
                evidence=ObsolescenceEvidence(
                    old_quote_id=target_id,
                    old_content_hash="a" * 64,
                    newer_article_id="art-2026-11-19-02",
                    newer_content_hash="b" * 64,
                    newer_is_first_hand=True,
                    newer_rights_cleared=True,
                    superseding_span="Negotiations have been paused pending security verification.",
                    decision_id="dec-seed-001",
                    rationale="Newer official statement supersedes earlier negotiation position.",
                ),
                confidence=0.95,
                raised_at=datetime.now(UTC),
                state="pending",
            )
            flags.append(sample_flag)
            payload["flags"] = [flag.model_dump(mode="json") for flag in flags]
            _write_json(_queue_path(settings, provenance), payload)
            print(f"review flag seeded: {target_id} -> pending")
            return EXIT_OK

    if action != "decide":
        raise ConfigError(f"unknown review action: {action}")
    if not quote_id:
        raise ConfigError("--quote-id is required for review decide")

    chosen_verdict = verdict or ("rejected" if reason_code == "reject" else "confirmed")
    if chosen_verdict not in VERDICTS:
        raise ConfigError(
            f"invalid verdict: {chosen_verdict!r}; expected one of {sorted(VERDICTS)}"
        )
    if mode == "advisory" and quote_id in suggestions:
        print(
            "ai-judge advisory: "
            + json.dumps(suggestions[quote_id].as_json(), ensure_ascii=False, sort_keys=True)
        )

    with _queue_lock(_queue_path(settings, provenance)):
        # Re-read under the lock so a second operator's verdict is not overwritten.
        payload = _load_queue(settings, provenance)
        flags = load_review_flags(settings, provenance)
        if mode == "decision" and quote_id in suggestions:
            suggestion = suggestions[quote_id]
            chosen_verdict = suggestion.verdict
            actor = suggestion.decision.actor or "ai-judge"
            reviewer = actor
            reason_code = "ai-judge"
            flags = [
                flag_with_judge_provenance(flag, suggestion.decision)
                if flag.evidence.old_quote_id == quote_id
                else flag
                for flag in flags
            ]

        queue = ReviewQueue(flags)
        now = datetime.now(UTC)
        try:
            decided_flag = queue.decide(
                quote_id,
                chosen_verdict,
                reviewer=reviewer,
                now=now,
                reason_code=reason_code,
            )
        except KeyError:
            print(f"no pending flag for {quote_id}", end="\n")
            return EXIT_FAILURE
        except ValueError as exc:
            already = next(
                (
                    flag
                    for flag in flags
                    if flag.evidence.old_quote_id == quote_id and flag.state == chosen_verdict
                ),
                None,
            )
            if already is not None:
                # The file was written before a failed DB write. Repair the DB on retry.
                if settings.persist_to_postgres:
                    from ..db.repository import persist_obsolescence_flags
                    from ..pipeline import default_session_context

                    with default_session_context(settings) as session:
                        persist_obsolescence_flags(session, [already])
                print(f"review already recorded: {quote_id} -> {chosen_verdict}")
                return EXIT_OK
            raise ConfigError(str(exc)) from exc

        updated_list = []
        for flag in flags:
            if flag.evidence.old_quote_id == quote_id:
                updated_list.append(decided_flag.model_dump(mode="json"))
            else:
                updated_list.append(flag.model_dump(mode="json"))
        payload["flags"] = updated_list
        _write_json(_queue_path(settings, provenance), payload)
        if settings.persist_to_postgres:
            from ..db.repository import persist_obsolescence_flags
            from ..pipeline import default_session_context

            with default_session_context(settings) as session:
                persist_obsolescence_flags(session, [decided_flag])
        print(f"review recorded: {quote_id} -> {chosen_verdict}")
        return EXIT_OK


@contextmanager
def _artifact_file_lock(settings: Settings) -> Iterator[None]:
    """Serialise offline artifact work when the Postgres advisory lock is a no-op."""
    if settings.persist_to_postgres:
        yield
        return
    with _queue_lock(settings.output_dir / "artifacts.lock"):
        yield


def _do_blob_prune(
    settings: Settings,
    *,
    tombstones_path: Path,
    execute: bool,
    acknowledge_unverified: bool = False,
    today: date | None = None,
) -> int:
    """Delete blobs past the cutoff only when their digest is in the tombstone manifest."""
    from ..governance.blob_prune import load_tombstones, prune_blobs

    # Hold the same lock as pipeline/backfill so reference snapshots cannot race a write.
    with advisory_lock(settings), _artifact_file_lock(settings):
        effective_date = today or settings.report_date
        referenced: frozenset[str] = frozenset()
        if settings.persist_to_postgres:
            try:
                from sqlalchemy import text

                from ..pipeline import default_session_context

                with default_session_context(settings) as session:
                    rows = (
                        session.execute(
                            text("SELECT raw_blob_ref FROM articles WHERE raw_blob_ref IS NOT NULL")
                        )
                        .scalars()
                        .all()
                    )
                referenced = frozenset(Path(str(value)).stem for value in rows if str(value))
            except Exception as exc:
                print(
                    f"error: cannot verify referenced blobs; refusing to prune: {exc}",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
        elif execute and not acknowledge_unverified:
            print(
                "error: persistence is disabled; pass --ack-no-references to prune without "
                "referenced-digest verification (use --dry-run to plan safely)",
                file=sys.stderr,
            )
            return EXIT_FAILURE
        report = prune_blobs(
            settings,
            today=effective_date,
            tombstones=load_tombstones(tombstones_path),
            dry_run=not execute,
            referenced=referenced,
        )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return EXIT_OK


def _do_retention(settings: Settings, *, dry_run: bool) -> int:
    """Print the retention/lock readiness plan; no DDL is executed."""
    today: date = settings.report_date
    live = bool(settings.persist_to_postgres and not dry_run)
    months: list[date] = []
    longest_txn_seconds = 0.0
    index_bloat_ratio: float | None = None
    default_partition_rows = 0
    default_partition_months: list[date] = []
    if live:
        from ..db.repository import (
            audit_partition_health,
            measure_index_bloat_ratio,
            measure_longest_transaction_seconds,
        )
        from ..pipeline import default_session_context

        with default_session_context(settings) as session:
            health = audit_partition_health(session)
            months = list(health["partition_months"])
            default_partition_rows = int(health["default_partition_rows"])
            default_partition_months = list(health["default_partition_months"])
            longest_txn_seconds = measure_longest_transaction_seconds(session)
            index_bloat_ratio = measure_index_bloat_ratio(session)
    report = retention_readiness(
        RetentionPolicy(),
        today,
        months,
        longest_txn_seconds=longest_txn_seconds,
        measured_index_bloat_ratio=index_bloat_ratio,
    )
    if not live:
        report.pop("longest_txn_ok", None)
    report["partition_months_observed"] = bool(months)
    report["default_partition_rows"] = default_partition_rows
    report["default_partition_months"] = [month.isoformat() for month in default_partition_months]
    if live:
        print(f"Observed {len(months)} physical audit partition(s) in Postgres.")
        print(f"Audit rows still in DEFAULT: {default_partition_rows}.")
    else:
        print(
            "Partition months are unobserved in offline/dry-run mode; no detach plan is fabricated."
        )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    print(
        "Lock duration is not measured in offline mode."
        if not live
        else f"Longest active transaction: {longest_txn_seconds:.1f}s."
    )
    if not dry_run:
        print("Live retention job is not available in blocked/degraded mode; no rows were touched.")
    return EXIT_OK


def _do_restore_drill(
    settings: Settings,
    *,
    report_date: date | None = None,
    reference: Path | None = None,
    topic_id: str | None = None,
    provenance: AcquisitionProvenance = "fixture",
    from_db: bool = False,
) -> int:
    """Compare restored records with a reference export (identity + content hash)."""
    today = report_date or settings.report_date
    active_topic = str(topic_id or getattr(settings, "active_topic", DEFAULT_TOPIC_ID))
    require_safe_id(active_topic, "topic_id")
    if from_db:
        if reference is None or not reference.is_file():
            print("restore drill --from-db requires an existing --reference export")
            return EXIT_FAILURE
        from ..db.repository import read_export_records
        from ..pipeline import default_session_context

        original = read_jsonl(reference)
        with default_session_context(settings) as session:
            records = read_export_records(
                session,
                report_date=today,
                window_days=settings.report_window_days,
                topic_id=active_topic,
                provenance=provenance,
            )
        reference_ids = {record.quote_id for record in original}
        restored = [record for record in records if record.quote_id in reference_ids]
        ok, reasons = verify_export_integrity(original, restored)
        print(f"restore drill: {'PASS' if ok else 'FAIL'} (Postgres vs {reference})")
        for reason in reasons:
            print(f"  {reason}")
        return EXIT_OK if ok else EXIT_FAILURE

    root = local_store_path(
        settings.export_dir, today, topic_id=active_topic, provenance=provenance
    ).parent
    current_path = local_store_path(
        settings.export_dir, today, topic_id=active_topic, provenance=provenance
    )
    files = sorted(root.glob("quotes-*.jsonl"), reverse=True)
    if reference is None:
        if len(files) < 2:
            print("restore drill requires two exports; pass --reference PATH")
            return EXIT_FAILURE
        # Keep the requested dated export when it exists; fall back to the two newest files.
        if not current_path.is_file():
            current_path = files[0]
        reference = files[1] if current_path == files[0] else files[0]
    elif not current_path.is_file() and files:
        current_path = files[0]
        if current_path.resolve() == reference.resolve():
            print(f"restore drill missing export: {current_path}")
            return EXIT_FAILURE

    if not current_path.is_file() or not reference.is_file():
        print(f"restore drill missing export: {current_path} or {reference}")
        return EXIT_FAILURE
    current = read_jsonl(current_path)
    restored = read_jsonl(reference)
    ok, reasons = verify_export_integrity(current, restored)
    print(f"restore drill: {'PASS' if ok else 'FAIL'} ({current_path} vs {reference})")
    for reason in reasons:
        print(f"  {reason}")
    return EXIT_OK if ok else EXIT_FAILURE


# Fixture purge: Postgres is authoritative; SQLAlchemy Core text() mirrors _do_blob_prune.
_FIXTURE_COUNT_SQL = {
    "quotes": "SELECT count(*) FROM quotes WHERE provenance = 'fixture'",
    "articles": "SELECT count(*) FROM articles WHERE provenance = 'fixture'",
    "quote_classifications": (
        "SELECT count(*) FROM quote_classifications AS qc "
        "JOIN quotes AS q ON qc.quote_id = q.quote_id WHERE q.provenance = 'fixture'"
    ),
    "obsolescence_flags": (
        "SELECT count(*) FROM obsolescence_flags AS f "
        "JOIN quotes AS q ON f.quote_id = q.quote_id WHERE q.provenance = 'fixture'"
    ),
    "digests": "SELECT count(*) FROM digests WHERE provenance = 'fixture'",
}
_FIXTURE_IDS_SQL = "SELECT canonical_quote_id FROM quotes WHERE provenance = 'fixture'"
# FK-safe order: child rows (classifications/flags) before quotes, then articles.
_FIXTURE_DELETE_SQL = (
    (
        "quote_classifications",
        "DELETE FROM quote_classifications WHERE quote_id IN "
        "(SELECT quote_id FROM quotes WHERE provenance = 'fixture')",
    ),
    (
        "obsolescence_flags",
        "DELETE FROM obsolescence_flags WHERE quote_id IN "
        "(SELECT quote_id FROM quotes WHERE provenance = 'fixture')",
    ),
    ("quotes", "DELETE FROM quotes WHERE provenance = 'fixture'"),
    ("articles", "DELETE FROM articles WHERE provenance = 'fixture'"),
    ("digests", "DELETE FROM digests WHERE provenance = 'fixture'"),
)
_PURGE_TABLES = (
    "quotes",
    "articles",
    "quote_classifications",
    "obsolescence_flags",
    "digests",
    "neo4j_quotes",
)
# Graph nodes carry no provenance, so the ids must come from Postgres fixture quotes.
_NEO4J_COUNT_CYPHER = "MATCH (q:Quote) WHERE q.canonical_quote_id IN $ids RETURN count(q) AS count"
_NEO4J_DELETE_CYPHER = "MATCH (q:Quote) WHERE q.canonical_quote_id IN $ids DETACH DELETE q"

_NEO4J_ORPHAN_CYPHERS = (
    "MATCH (a:Article) WHERE NOT (a)--() DETACH DELETE a",
    "MATCH (sp:Speaker) WHERE NOT (sp)--() DETACH DELETE sp",
    "MATCH (tm:Term) WHERE NOT (tm)--() DETACH DELETE tm",
    "MATCH (sec:Section) WHERE NOT (sec)--() DETACH DELETE sec",
    "MATCH (s:Source) WHERE NOT (s)--() DETACH DELETE s",
)


def _do_reverify(settings: Settings, *, execute: bool) -> int:
    """Plan or apply stored-evidence reverification; print one JSON summary."""
    from ..processing.reverify import reverify

    # No-op offline/single-host; serialize destructive execute across hosts.
    with advisory_lock(settings):
        result = reverify(settings, execute=execute)
    print(json.dumps(result.as_dict(), ensure_ascii=False, sort_keys=True, indent=2))
    return EXIT_FAILURE if not result.ok else EXIT_OK


def _do_purge_fixtures(settings: Settings, *, execute: bool) -> int:
    """Plan by default; with --execute irreversibly delete fixture rows and Quote nodes."""
    with advisory_lock(settings):
        return _purge_fixtures_impl(settings, execute=execute)


def _purge_fixtures_impl(settings: Settings, *, execute: bool) -> int:
    from sqlalchemy import text

    from ..pipeline import default_session_context

    planned = {name: 0 for name in _PURGE_TABLES}
    deleted = {name: 0 for name in _PURGE_TABLES}
    issues: list[str] = []
    postgres = "unavailable"
    neo4j = "unavailable"
    fixture_ids: list[str] = []

    # Read the plan and the authoritative id list first; no irreversible write yet.
    if settings.persist_to_postgres:
        try:
            with default_session_context(settings) as session:
                for name, sql in _FIXTURE_COUNT_SQL.items():
                    planned[name] = int(session.execute(text(sql)).scalar() or 0)
                fixture_ids = [
                    str(value) for value in session.execute(text(_FIXTURE_IDS_SQL)).scalars().all()
                ]
            postgres = "ok"
        except Exception as exc:
            issues.append(f"postgres unavailable: {exc}")
            fixture_ids = []  # never touch graph nodes when the authoritative store failed
    else:
        issues.append("postgres unavailable: persistence is disabled")

    # Postgres is authoritative: delete there first so a graph failure cannot leave the
    # database claiming rows that have already gone from the graph.
    graph_deletion_required = execute and settings.sync_to_neo4j and bool(fixture_ids)
    if execute and postgres == "ok":
        try:
            with default_session_context(settings) as session:
                for name, sql in _FIXTURE_DELETE_SQL:
                    deleted[name] = max(int(session.execute(text(sql)).rowcount), 0)
                session.commit()
        except Exception as exc:
            issues.append(f"postgres delete failed: {exc}")
            postgres = "unavailable"
            for name, _sql in _FIXTURE_DELETE_SQL:
                deleted[name] = 0

    if not settings.sync_to_neo4j:
        issues.append("neo4j unavailable: SYNC_TO_NEO4J is false")
    elif not fixture_ids:
        issues.append("neo4j unavailable: no fixture canonical_quote_id list from Postgres")
    elif not (graph_deletion_required and postgres == "unavailable"):
        from ..graph import consume_write, get_driver, graph_session

        driver = None
        try:
            driver = get_driver(settings)
            with graph_session(driver, settings.neo4j_database) as graph:
                rows = graph.run(_NEO4J_COUNT_CYPHER, ids=fixture_ids).data()
                planned["neo4j_quotes"] = int(rows[0]["count"]) if rows else 0
                if execute:
                    consume_write(graph.run(_NEO4J_DELETE_CYPHER, ids=fixture_ids))
                    deleted["neo4j_quotes"] = planned["neo4j_quotes"]
                    for orphan_cypher in _NEO4J_ORPHAN_CYPHERS:
                        consume_write(graph.run(orphan_cypher))
            neo4j = "ok"
        except Exception as exc:
            issues.append(f"neo4j unavailable: {exc}")
        finally:
            if driver is not None:
                driver.close()

    report = {
        "command": "maintenance purge-fixtures",
        "dry_run": not execute,
        "executed": execute,
        "postgres": postgres,
        "neo4j": neo4j,
        "planned": planned,
        "deleted": deleted,
        "issues": issues,
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    # Postgres is authoritative, but a required graph deletion that failed leaves stale
    # Quote nodes behind: that is a partial failure and must not report success.
    failed = (execute and postgres == "unavailable") or (
        graph_deletion_required and neo4j == "unavailable"
    )
    return EXIT_FAILURE if failed else EXIT_OK
