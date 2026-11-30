"""Idempotent database writes for the source registry, articles, quotes, and governance tables."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING, Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import DEFAULT_TOPIC_ID
from ..enums import AcquisitionProvenance
from ..text_utils import normalise_text
from .engine import session_scope
from .tables import (
    articles_table,
    audit_events_table,
    decision_cache_table,
    digests_table,
    eval_runs_table,
    gold_set_labels_table,
    obsolescence_flags_table,
    pipeline_runs_table,
    quote_classifications_table,
    quotes_table,
    sources_table,
    storage_partitions_table,
)

if TYPE_CHECKING:
    from ..config import Settings
    from ..governance.gold_set import GoldSet
    from ..models import ExportQuoteRecord
    from ..registry import SourceRegistryRow
    from ..risk_controls.models import ObsolescenceFlag


def _jsonable(value: Any) -> Any:
    """Convert dates, UUIDs and models into JSONB-safe Python values."""
    return json.loads(json.dumps(value, default=str))


def _is_postgres_session(session: Session) -> bool:
    bind = getattr(session, "bind", None)
    return bind is not None and bind.dialect.name == "postgresql"


def record_eval_run(
    session: Session,
    *,
    gold_set_version: str,
    report_date: date,
    metrics: dict[str, Any],
    thresholds: dict[str, Any],
    passed: bool,
    trace_id: str | None = None,
    commit: bool = True,
) -> str:
    """Append one evaluation result; eval ids are stable per gold set + date."""
    from ..governance.evaluation import EVAL_CONTRACT_VERSION

    eval_split = str(metrics.get("evaluated_split") or "all")
    eval_id_seed = (
        f"eval:{EVAL_CONTRACT_VERSION}:{gold_set_version}:{report_date.isoformat()}"
        if eval_split == "all"
        else (
            f"eval:{EVAL_CONTRACT_VERSION}:{gold_set_version}:"
            f"{eval_split}:{report_date.isoformat()}"
        )
    )
    eval_id = _run_uuid(eval_id_seed)
    eval_id_str = str(eval_id)
    statement = pg_insert(eval_runs_table).values(
        eval_id=eval_id,
        gold_set_version=gold_set_version,
        run_id=f"eval-{gold_set_version}",
        report_date=report_date,
        metrics=_jsonable(metrics),
        thresholds=_jsonable(thresholds),
        passed=passed,
        trace_id=trace_id,
        created_at=datetime.now(UTC),
    )
    statement = statement.on_conflict_do_update(
        index_elements=["eval_id"],
        set_={
            "metrics": statement.excluded.metrics,
            "thresholds": statement.excluded.thresholds,
            "passed": statement.excluded.passed,
            "trace_id": statement.excluded.trace_id,
            "created_at": statement.excluded.created_at,
        },
    )
    session.execute(statement)
    if commit:
        session.commit()
    return eval_id_str


def sync_gold_set_labels(session: Session, gold_set: GoldSet, *, commit: bool = True) -> int:
    """Persist gold-set labels and negative candidates with their deterministic split."""
    from ..governance.gold_set import split_for

    rows: list[dict[str, Any]] = []
    for article in gold_set.articles:
        split = split_for(article.article_ref, gold_set.version)
        pub_date = date.fromisoformat(article.publication_date[:10])
        if not article.quotes:
            label_id = _run_uuid(f"gold-art:{gold_set.version}:{article.article_ref}")
            rows.append(
                {
                    "label_id": label_id,
                    "gold_set_version": gold_set.version,
                    "split": split,
                    "article_ref": article.article_ref,
                    "source_id": article.source_id,
                    "publication_date": pub_date,
                    "relevant": article.relevant,
                    "quote_text": None,
                    "section_id": None,
                    "human_label": False,
                    "is_negative_candidate": False,
                }
            )
        else:
            for idx, quote in enumerate(article.quotes):
                label_id = _run_uuid(f"gold-quote:{gold_set.version}:{article.article_ref}:{idx}")
                rows.append(
                    {
                        "label_id": label_id,
                        "gold_set_version": gold_set.version,
                        "split": split,
                        "article_ref": article.article_ref,
                        "source_id": article.source_id,
                        "publication_date": pub_date,
                        "relevant": article.relevant,
                        "quote_text": quote.quote_text,
                        "section_id": quote.section_id,
                        "human_label": quote.human_label,
                        "is_negative_candidate": False,
                    }
                )
    for idx, neg in enumerate(gold_set.negative_candidates):
        label_id = _run_uuid(f"gold-neg:{gold_set.version}:{idx}")
        rows.append(
            {
                "label_id": label_id,
                "gold_set_version": gold_set.version,
                "split": "test",
                "article_ref": "negative_candidate",
                "source_id": "negative",
                "publication_date": date(2026, 11, 19),
                "relevant": False,
                "quote_text": neg.quote_text,
                "section_id": None,
                "human_label": False,
                "is_negative_candidate": True,
            }
        )
    if not rows:
        return 0
    statement = pg_insert(gold_set_labels_table).values(rows)
    statement = statement.on_conflict_do_nothing(index_elements=["label_id"])
    result = session.execute(statement.returning(gold_set_labels_table.c.label_id))
    inserted = len(result.fetchall())
    if commit:
        session.commit()
    return inserted


# Bounded retry for concurrent backfills racing on the UNIQUE canonical_quote_id.
_QUOTE_ID_INSERT_ATTEMPTS = 5


def _assign_canonical_quote_ids(session: Session, quote_values: list[dict[str, Any]]) -> None:
    """Reuse stored display ids and remap in-batch collisions, in place."""
    # Reuse the stored display id when the same quote (business key) already exists:
    # an idempotent re-run must not treat its own row as a collision.
    # Only the date prefixes in this batch can collide with a remapped candidate.
    prefixes = sorted({str(item["canonical_quote_id"])[:10] for item in quote_values})
    existing_statement = select(
        quotes_table.c.canonical_quote_id,
        quotes_table.c.article_id,
        quotes_table.c.quote_text_normalised,
        quotes_table.c.char_start,
        quotes_table.c.char_end,
    ).where(or_(*(quotes_table.c.canonical_quote_id.like(f"{prefix}-%") for prefix in prefixes)))
    existing_by_key = {
        (str(row[1]), str(row[2] or ""), int(row[3]), int(row[4])): str(row[0])
        for row in session.execute(existing_statement)
    }
    assigned_ids = set(existing_by_key.values())
    for item in quote_values:
        key = (
            str(item["article_id"]),
            str(item["quote_text_normalised"] or ""),
            int(item["char_start"]),
            int(item["char_end"]),
        )
        stable_id = existing_by_key.get(key)
        if stable_id is not None:
            item["canonical_quote_id"] = stable_id
            continue
        quote_id = str(item["canonical_quote_id"])
        if quote_id not in assigned_ids:
            assigned_ids.add(quote_id)
            continue
        date_prefix, sequence = quote_id.rsplit("-", 1)
        next_sequence = (int(sequence) + 1) % 10000
        attempts = 0
        while f"{date_prefix}-{next_sequence:04d}" in assigned_ids:
            next_sequence = (next_sequence + 1) % 10000
            attempts += 1
            if attempts > 10000:
                raise RuntimeError(f"Exhausted quote id namespace for prefix {date_prefix}")
        remapped = f"{date_prefix}-{next_sequence:04d}"
        item["canonical_quote_id"] = remapped
        assigned_ids.add(remapped)


def persist_articles_and_quotes(
    session: Session,
    records: Sequence[ExportQuoteRecord],
    offsets: dict[str, dict[str, Any]],
    *,
    extractor_version: str = "fixture-replay-v1",
    commit: bool = True,
) -> tuple[int, int]:
    """Persist one run's verified quotes idempotently; returns (articles, quotes) inserted.

    `offsets` is keyed by canonical quote id and must carry char_start/char_end plus the
    article text hash; without it the quote row is skipped (never invent offsets).
    """
    article_values: dict[UUID, dict[str, Any]] = {}
    quote_values: list[dict[str, Any]] = []
    seen_spans: set[tuple[UUID, str, int, int]] = set()
    # Deterministic quote ids whose incoming record is a fixture; used to keep fixture
    # spans out of articles that are already live in Postgres.
    fixture_quote_ids: set[UUID] = set()
    existing_provenance: dict[UUID, str] = {}
    existing_hashes: dict[UUID, str] = {}

    for record in records:
        detail = offsets.get(record.quote_id)
        if not detail:
            continue
        article_id = _run_uuid(f"article:{record.article_url}")
        char_start = int(detail["char_start"])
        char_end = int(detail["char_end"])
        norm_text = normalise_text(record.quote_text_original)
        span_key = (article_id, norm_text, char_start, char_end)

        article_values[article_id] = {
            "article_id": article_id,
            "source_id": record.source_id,
            "canonical_url": record.article_url,
            "title": record.article_name,
            "publication_date": record.publication_date,
            "language": record.source_language,
            "raw_blob_ref": detail.get("raw_blob_ref"),
            "extracted_text": detail.get("extracted_text"),
            "extraction_method": detail.get("extraction_method") or "fixture_html_v1",
            "extractor_version": detail.get("extractor_version") or extractor_version,
            "content_hash": detail.get("content_hash", record.content_hash),
            "status": "verified",
            "provenance": record.provenance,
            "article_metadata": _jsonable(
                {
                    "byline": record.article_author,
                    "publication_name": record.publication_name,
                    "source_tier": record.source_tier,
                    "rights_status": record.rights_status,
                    "access_mode": record.access_mode,
                    "license_reference": record.license_reference,
                    "discovery_method": record.discovery_method,
                    "extraction_date": record.extraction_date,
                    **(detail.get("article_metadata") or {}),
                }
            ),
        }

        if span_key in seen_spans:
            continue
        seen_spans.add(span_key)

        quote_uuid = _run_uuid(f"quote:{article_id}:{char_start}:{char_end}")
        if record.provenance == "fixture":
            fixture_quote_ids.add(quote_uuid)
        quote_values.append(
            {
                "quote_id": quote_uuid,
                "canonical_quote_id": record.quote_id,
                "article_id": article_id,
                "provenance": record.provenance,
                "quote_text_raw": record.quote_text_original,
                "quote_text_normalised": norm_text,
                "char_start": char_start,
                "char_end": char_end,
                "dom_path": detail.get("dom_path"),
                "speaker": detail.get("speaker"),
                "speaker_resolved": bool(detail.get("speaker")),
                "attribution_span": detail.get("attribution_span"),
                "extraction_method": "nfc_exact_span_v1",
                "extractor_version": extractor_version,
                "verification_status": "verified",
                "verification_details": _jsonable(record.verification.model_dump(mode="json")),
                "quote_metadata": _jsonable(
                    {
                        "source_id": record.source_id,
                        "section_id": record.section_id,
                        "topic_id": record.topic_id,
                        "claim_only": record.claim_only,
                        "original_reporting_flag": record.original_reporting_flag,
                        "content_hash": record.content_hash,
                        "quote_html": record.quote_html,
                        "notes": record.notes,
                    }
                ),
                "topic_id": record.topic_id,
                "topic_status": record.topic_status,
                "topic_rule_version": record.topic_rule_version,
                "topic_score": record.topic_score,
                "matched_terms": _jsonable(record.matched_terms),
                "quote_language": record.quote_language,
                "language_confidence": record.language_confidence,
                "quote_text_en": record.quote_text_en,
                "translation_model_snapshot": record.translation_model_snapshot,
                "translation_prompt_version": record.translation_prompt_version,
                "translation_hash": record.translation_hash,
                "translation_status": record.translation_status,
            }
        )
    inserted_articles = 0
    if article_values:
        existing_rows = session.execute(
            select(
                articles_table.c.article_id,
                articles_table.c.provenance,
                articles_table.c.content_hash,
            ).where(articles_table.c.article_id.in_(list(article_values)))
        ).all()
        existing_provenance = {row[0]: row[1] for row in existing_rows}
        existing_hashes = {row[0]: str(row[2] or "") for row in existing_rows if len(row) > 2}
        inserted_articles = len(set(article_values) - set(existing_provenance))
        statement = pg_insert(articles_table).values(list(article_values.values()))
        # Text, hash, blob ref and extraction method stay immutable on conflict so stored
        # quote offsets keep pointing at the same bytes (quotes are append-only).
        statement = statement.on_conflict_do_update(
            index_elements=["article_id"],
            set_={
                "title": statement.excluded.title,
                "publication_date": statement.excluded.publication_date,
                "language": statement.excluded.language,
                "article_metadata": statement.excluded.article_metadata,
                "provenance": statement.excluded.provenance,
            },
            # Upgrade fixture -> live, but never overwrite live with a fixture replay.
            where=or_(
                articles_table.c.provenance == statement.excluded.provenance,
                (articles_table.c.provenance == "fixture")
                & (statement.excluded.provenance != "fixture"),
            ),
        )
        session.execute(statement)

    # The article upsert refuses live->fixture overwrites; refuse the matching quote spans
    # too, so a fixture replay cannot add text to an article that is already live.
    live_articles = {
        article_id
        for article_id, provenance in existing_provenance.items()
        if provenance != "fixture"
    }
    if live_articles and fixture_quote_ids:
        quote_values = [
            item
            for item in quote_values
            if not (item["quote_id"] in fixture_quote_ids and item["article_id"] in live_articles)
        ]
    # The article upsert keeps its stored text/hash immutable, so an incoming hash that
    # disagrees with the stored one would attach new offsets to the old bytes.
    stale_hash_articles = {
        article_id
        for article_id, stored_hash in existing_hashes.items()
        if stored_hash
        and str(article_values[article_id].get("content_hash") or "")
        and stored_hash != str(article_values[article_id]["content_hash"])
    }
    if stale_hash_articles:
        quote_values = [
            item for item in quote_values if item["article_id"] not in stale_hash_articles
        ]

    inserted_quotes = 0
    if quote_values:
        for attempt in range(_QUOTE_ID_INSERT_ATTEMPTS):
            _assign_canonical_quote_ids(session, quote_values)
            statement = cast(Any, pg_insert(quotes_table).values(quote_values))
            statement = statement.on_conflict_do_nothing(
                index_elements=["article_id", "quote_text_normalised", "char_start", "char_end"]
            ).returning(quotes_table.c.quote_id)
            try:
                # A savepoint keeps the outer transaction usable after an id collision on
                # PostgreSQL, where a failed statement otherwise aborts the whole transaction.
                with session.begin_nested():
                    result = session.execute(statement)
                    inserted_quotes = len(result.fetchall())
            except IntegrityError:
                if attempt == _QUOTE_ID_INSERT_ATTEMPTS - 1:
                    raise
                # Another backfill took an id we guessed; reload the taken ids and retry.
                continue
            break
    if commit:
        session.commit()
    return inserted_articles, inserted_quotes


def persist_quote_classifications(
    session: Session,
    records: Sequence[ExportQuoteRecord],
    offsets: dict[str, dict[str, Any]],
    *,
    assigned_by: str = "rule",
    commit: bool = True,
) -> int:
    """Idempotently persist section classifications for verified quotes."""
    if assigned_by not in {"llm", "human", "rule"}:
        raise ValueError(f"invalid assigned_by: {assigned_by}")

    existing_quote_ids: set[UUID] = set()
    expected_provenance: dict[UUID, AcquisitionProvenance] = {}
    rows: list[dict[str, Any]] = []
    seen_classifications: set[UUID] = set()

    for record in records:
        detail = offsets.get(record.quote_id)
        if not detail:
            continue
        article_id = _run_uuid(f"article:{record.article_url}")
        char_start = int(detail["char_start"])
        char_end = int(detail["char_end"])
        quote_uuid = _run_uuid(f"quote:{article_id}:{char_start}:{char_end}")
        existing_quote_ids.add(quote_uuid)
        expected_provenance[quote_uuid] = record.provenance

        classification_id = _run_uuid(
            f"classification:{quote_uuid}:{record.section_id}:{assigned_by}"
        )
        if classification_id in seen_classifications:
            continue
        seen_classifications.add(classification_id)
        rows.append(
            {
                "classification_id": classification_id,
                "quote_id": quote_uuid,
                "section": record.section_id,
                "rationale": f"Assigned to section '{record.section_id}' via {assigned_by}",
                "assigned_by": assigned_by,
            }
        )

    if not rows:
        return 0
    # Resolve which quote_ids exist; ON CONFLICT may have skipped duplicate spans. A
    # fixture replay must not re-classify a live quote that shares the same span.
    db_quotes = {
        row[0]: row[1]
        for row in session.execute(
            select(quotes_table.c.quote_id, quotes_table.c.provenance).where(
                quotes_table.c.quote_id.in_(existing_quote_ids)
            )
        ).all()
    }
    rows = [
        row
        for row in rows
        if db_quotes.get(row["quote_id"]) == expected_provenance[row["quote_id"]]
    ]
    if not rows:
        return 0

    statement = pg_insert(quote_classifications_table).values(rows)
    statement = statement.on_conflict_do_nothing(index_elements=["classification_id"])
    result = session.execute(statement.returning(quote_classifications_table.c.classification_id))
    inserted = len(result.fetchall())
    if commit:
        session.commit()
    return inserted


def persist_digest_manifest(
    session: Session,
    *,
    digest_date: date,
    window_start: date,
    window_end: date,
    md_path: str,
    records: Sequence[ExportQuoteRecord],
    topic_id: str = DEFAULT_TOPIC_ID,
    provenance: AcquisitionProvenance = "fixture",
    commit: bool = True,
) -> str:
    """Idempotently upsert the daily Markdown digest manifest into the `digests` table."""
    digest_seed = (
        f"digest:{digest_date.isoformat()}"
        if topic_id == DEFAULT_TOPIC_ID
        else f"digest:{topic_id}:{digest_date.isoformat()}"
    )
    if provenance != "fixture":
        digest_seed = f"{digest_seed}:{provenance}"
    digest_id = _run_uuid(digest_seed)
    sections: dict[str, list[str]] = {}
    for rec in records:
        sections.setdefault(rec.section_id, []).append(rec.quote_id)
    manifest = {
        "topic_id": topic_id,
        "provenance": provenance,
        "total_quotes": len(records),
        "quote_ids": [rec.quote_id for rec in records],
        "sections": sections,
    }
    statement = pg_insert(digests_table).values(
        digest_id=digest_id,
        digest_date=digest_date,
        window_start=window_start,
        window_end=window_end,
        md_path=md_path,
        manifest=_jsonable(manifest),
        topic_id=topic_id,
        provenance=provenance,
    )
    statement = statement.on_conflict_do_update(
        index_elements=["topic_id", "digest_date", "provenance"],
        set_={
            "window_start": statement.excluded.window_start,
            "window_end": statement.excluded.window_end,
            "md_path": statement.excluded.md_path,
            "manifest": statement.excluded.manifest,
        },
    )
    session.execute(statement)
    if commit:
        session.commit()
    return str(digest_id)


def persist_obsolescence_flags(
    session: Session,
    flags: list[ObsolescenceFlag],
    *,
    commit: bool = True,
    now: datetime | None = None,
) -> int:
    """Sync human-in-the-loop obsolescence flags to PostgreSQL when matching quotes exist."""
    if not flags:
        return 0
    canonical_ids = {flag.evidence.old_quote_id for flag in flags} | {
        flag.evidence.new_quote_id for flag in flags if flag.evidence.new_quote_id
    }
    mapping = dict(
        session.execute(
            select(quotes_table.c.canonical_quote_id, quotes_table.c.quote_id).where(
                quotes_table.c.canonical_quote_id.in_(canonical_ids)
            )
        ).all()
    )
    flag_ids = [
        _run_uuid(f"obs-flag:{flag.evidence.old_quote_id}:{flag.evidence.decision_id}:{flag.state}")
        for flag in flags
    ]
    existing_hidden = dict(
        session.execute(
            select(
                obsolescence_flags_table.c.flag_id, obsolescence_flags_table.c.is_obsolete
            ).where(obsolescence_flags_table.c.flag_id.in_(flag_ids))
        ).all()
    )
    rows: list[dict[str, Any]] = []
    for flag, flag_id in zip(flags, flag_ids, strict=True):
        quote_uuid = mapping.get(flag.evidence.old_quote_id)
        if not quote_uuid:
            continue
        superseded_list = (
            [mapping[flag.evidence.new_quote_id]]
            if flag.evidence.new_quote_id and flag.evidence.new_quote_id in mapping
            else []
        )
        rows.append(
            {
                "flag_id": flag_id,
                "quote_id": quote_uuid,
                # Never turn a hidden quote back on when re-running an older report date.
                "is_obsolete": bool(existing_hidden.get(flag_id))
                or flag.may_hide_quote(now=now or datetime.now(UTC)),
                "reason": f"[{flag.state}] {flag.reason_code or flag.evidence.rationale}",
                "superseded_by": superseded_list,
            }
        )
    if not rows:
        return 0
    statement = pg_insert(obsolescence_flags_table).values(rows)
    statement = statement.on_conflict_do_update(
        index_elements=["flag_id"],
        set_={
            "is_obsolete": statement.excluded.is_obsolete,
            "reason": statement.excluded.reason,
            "superseded_by": statement.excluded.superseded_by,
        },
    )
    result = session.execute(statement.returning(obsolescence_flags_table.c.flag_id))
    processed = len(result.fetchall())
    if commit:
        session.commit()
    return processed


def _run_uuid(run_id: str) -> UUID:
    """Derive a stable UUID from the string ids used by the CLI."""
    return uuid5(NAMESPACE_URL, run_id)


def start_pipeline_run(
    session: Session,
    *,
    run_id: str,
    pipeline: str,
    partition_date: date | None,
    topic_id: str = DEFAULT_TOPIC_ID,
    stats: dict[str, Any] | None = None,
    commit: bool = True,
) -> str:
    """Insert a run row in 'running' state; idempotent on re-run."""
    values = {
        "run_id": _run_uuid(run_id),
        "pipeline": pipeline,
        "partition_date": partition_date,
        "status": "running",
        "stats": _jsonable(stats or {}),
        "topic_id": topic_id,
    }
    statement = pg_insert(pipeline_runs_table).values(values)
    statement = statement.on_conflict_do_nothing(index_elements=["run_id"])
    session.execute(statement)
    if commit:
        session.commit()
    return str(values["run_id"])


def finish_pipeline_run(
    session: Session,
    *,
    run_id: str,
    status: str,
    stats: dict[str, Any],
    commit: bool = True,
    pipeline: str = "unknown",
) -> None:
    """Terminal run state (running→succeeded/failed/partial) with final stats."""
    if status not in {"succeeded", "failed", "partial"}:
        raise ValueError(f"invalid terminal run status: {status}")
    run_uuid = _run_uuid(run_id)
    finished_at = datetime.now(UTC)
    statement = (
        update(pipeline_runs_table)
        .where(pipeline_runs_table.c.run_id == run_uuid)
        .values(status=status, stats=_jsonable(stats), finished_at=finished_at)
    )
    result = session.execute(statement)
    if getattr(result, "rowcount", 0) == 0:
        # Recovery insert: a failed first run rolled back its 'running' row. pg_insert
        # emits ON CONFLICT supported by both PostgreSQL and SQLite.
        recovery = pg_insert(pipeline_runs_table).values(
            run_id=run_uuid,
            pipeline=pipeline,
            status=status,
            stats=_jsonable(stats),
            topic_id=DEFAULT_TOPIC_ID,
            finished_at=finished_at,
        )
        session.execute(recovery.on_conflict_do_nothing(index_elements=["run_id"]))
    if commit:
        session.commit()


def _event_details(event: dict[str, Any]) -> dict[str, Any]:
    reserved = {"run_id", "trace_id", "step", "entity_type", "entity_id", "status"}
    return {key: value for key, value in event.items() if key not in reserved}


def delete_audit_events_for_run(session: Session, run_id: str, *, commit: bool = False) -> int:
    """Drop a run's audit events so a retry re-appends them once, in the same transaction."""
    statement = audit_events_table.delete().where(audit_events_table.c.run_id == _run_uuid(run_id))
    result = session.execute(statement)
    if commit:
        session.commit()
    return getattr(result, "rowcount", 0) or 0


def append_audit_events(
    session: Session, events: list[dict[str, Any]], *, commit: bool = True
) -> int:
    """Append audit/coverage events; never updates existing rows."""
    if not events:
        return 0
    run_uuid = _run_uuid(str(events[0]["run_id"])) if events[0].get("run_id") else None
    existing: set[tuple[Any, ...]] = set()
    if run_uuid is not None:
        rows = session.execute(
            select(
                audit_events_table.c.step,
                audit_events_table.c.entity_type,
                audit_events_table.c.entity_id,
                audit_events_table.c.status,
                audit_events_table.c.details,
            ).where(audit_events_table.c.run_id == run_uuid)
        ).all()
        existing = {
            (
                row.step,
                row.entity_type,
                row.entity_id,
                row.status,
                json.dumps(row.details, sort_keys=True, default=str),
            )
            for row in rows
        }
    values = []
    for event in events:
        details = _jsonable(event.get("details") or _event_details(event))
        fingerprint = (
            str(event.get("step") or "unknown"),
            event.get("entity_type"),
            event.get("entity_id"),
            str(event.get("status") or "unknown"),
            json.dumps(details, sort_keys=True, default=str),
        )
        if fingerprint in existing:
            continue
        existing.add(fingerprint)
        values.append(
            {
                "run_id": run_uuid,
                "trace_id": event.get("trace_id"),
                "step": fingerprint[0],
                "entity_type": fingerprint[1],
                "entity_id": fingerprint[2],
                "status": fingerprint[3],
                "details": details,
            }
        )
    if not values:
        return 0
    session.execute(audit_events_table.insert().values(values))
    if commit:
        session.commit()
    return len(values)


class DecisionCacheEntry(BaseModel):
    """Immutable result of one cached LLM decision (DEC-05/B2)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    cache_key: str = Field(min_length=1)
    model_snapshot: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    schema_hash: str = Field(min_length=1)
    input_hash: str = Field(min_length=1)
    output: dict[str, Any]
    trace_id: str | None = None


def upsert_decision_cache(
    session: Session, entry: DecisionCacheEntry, *, commit: bool = True
) -> bool:
    """Idempotent insert; existing key is never overwritten.

    Cache writes commit independently of the enclosing pipeline transaction: a cache
    hit must survive a later pipeline rollback.
    """
    values = entry.model_dump(mode="json")
    statement = pg_insert(decision_cache_table).values(values)
    statement = statement.on_conflict_do_nothing(index_elements=["cache_key"])
    result = session.execute(statement)
    if commit:
        session.commit()
    rowcount = getattr(result, "rowcount", 0) or 0
    return rowcount > 0


def get_decision_cache(session: Session, cache_key: str) -> dict[str, Any] | None:
    """Look up an existing decision by unique cache key."""
    statement = select(decision_cache_table).where(decision_cache_table.c.cache_key == cache_key)
    row = session.execute(statement).mappings().first()
    return dict(row) if row else None


def read_audit_events(
    session: Session, run_id: str, *, trace_id: str | None = None
) -> list[dict[str, Any]]:
    """Read persisted audit events for one run, optionally filtered by trace id."""
    statement = select(
        audit_events_table.c.step,
        audit_events_table.c.status,
        audit_events_table.c.entity_type,
        audit_events_table.c.entity_id,
        audit_events_table.c.trace_id,
        audit_events_table.c.details,
    ).where(audit_events_table.c.run_id == _run_uuid(run_id))
    if trace_id is not None:
        statement = statement.where(audit_events_table.c.trace_id == trace_id)
    statement = statement.order_by(audit_events_table.c.event_id)
    return [dict(row) for row in session.execute(statement).mappings()]


def eval_recent_failures(session: Session, gold_set_version: str, *, limit: int = 2) -> int:
    """Count consecutive failed *full* eval runs for one gold set, newest first.

    Ordering is by creation time, not report date: a backfilled evaluation carries an
    older report_date but is still the latest decision. Dev-split runs are partial and
    never join the streak.
    """
    if limit < 1:
        raise ValueError("limit must be positive")
    split = eval_runs_table.c.metrics["evaluated_split"].as_string()
    rows = (
        session.execute(
            select(eval_runs_table.c.passed)
            .where(eval_runs_table.c.gold_set_version == gold_set_version)
            .where(or_(split.is_(None), split == "all"))
            .order_by(eval_runs_table.c.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    failures = 0
    for passed in rows:
        if passed:
            break
        failures += 1
    return failures


def read_export_records(
    session: Session,
    *,
    report_date: date,
    window_days: int,
    topic_id: str | None = None,
    provenance: AcquisitionProvenance | None = None,
) -> list[ExportQuoteRecord]:
    """Rebuild strict export records from persisted quotes for one report window."""
    from datetime import timedelta

    from ..models import ExportQuoteRecord, VerificationRecord

    window_start = report_date - timedelta(days=window_days - 1)
    active_topic = topic_id or DEFAULT_TOPIC_ID
    statement = (
        select(
            quotes_table.c.canonical_quote_id.label("q_id"),
            quotes_table.c.quote_text_raw.label("q_text"),
            quotes_table.c.speaker.label("q_speaker"),
            quotes_table.c.speaker_resolved.label("q_speaker_resolved"),
            quotes_table.c.quote_text_en.label("q_text_en"),
            quotes_table.c.char_start.label("q_char_start"),
            quotes_table.c.quote_metadata.label("q_meta"),
            quotes_table.c.verification_details.label("q_details"),
            quotes_table.c.extraction_method.label("q_method"),
            quotes_table.c.topic_id.label("q_topic"),
            quotes_table.c.topic_status.label("q_topic_status"),
            quotes_table.c.topic_rule_version.label("q_rule_version"),
            quotes_table.c.topic_score.label("q_score"),
            quotes_table.c.matched_terms.label("q_terms"),
            quotes_table.c.quote_language.label("q_language"),
            quotes_table.c.language_confidence.label("q_lang_conf"),
            quotes_table.c.translation_model_snapshot.label("q_t_model"),
            quotes_table.c.translation_prompt_version.label("q_t_prompt"),
            quotes_table.c.translation_hash.label("q_t_hash"),
            quotes_table.c.translation_status.label("q_t_status"),
            quotes_table.c.provenance.label("q_provenance"),
            articles_table.c.canonical_url.label("a_url"),
            articles_table.c.title.label("a_title"),
            articles_table.c.language.label("a_language"),
            articles_table.c.publication_date.label("a_date"),
            articles_table.c.article_metadata.label("a_meta"),
            articles_table.c.content_hash.label("a_hash"),
            articles_table.c.provenance.label("a_provenance"),
            sources_table.c.source_id.label("s_id"),
            sources_table.c.source_name.label("s_name"),
            sources_table.c.tier.label("s_tier"),
            sources_table.c.country_region.label("s_region"),
            sources_table.c.source_type.label("s_type"),
            sources_table.c.rights_status.label("s_rights"),
            sources_table.c.access_mode.label("s_access"),
            sources_table.c.license_reference.label("s_license"),
            sources_table.c.discovery_method.label("s_discovery"),
            sources_table.c.claim_only.label("s_claim"),
            sources_table.c.language.label("s_language"),
            obsolescence_flags_table.c.is_obsolete.label("o_obsolete"),
            obsolescence_flags_table.c.reason.label("o_reason"),
            obsolescence_flags_table.c.created_at.label("o_created_at"),
        )
        .select_from(
            quotes_table.join(
                articles_table, quotes_table.c.article_id == articles_table.c.article_id
            )
            .join(sources_table, articles_table.c.source_id == sources_table.c.source_id)
            .outerjoin(
                obsolescence_flags_table,
                quotes_table.c.quote_id == obsolescence_flags_table.c.quote_id,
            )
        )
        .where(
            quotes_table.c.topic_id == active_topic,
            articles_table.c.publication_date >= window_start,
            articles_table.c.publication_date <= report_date,
            quotes_table.c.verification_status == "verified",
            quotes_table.c.topic_status == "accepted",
        )
        .order_by(articles_table.c.publication_date, quotes_table.c.canonical_quote_id)
    )
    if provenance is not None:
        statement = statement.where(quotes_table.c.provenance == provenance)
    # A quote can carry several flags (one per review decision); keep the newest one.
    unique_rows: dict[Any, Mapping[str, Any]] = {}
    for raw_row in session.execute(statement).mappings():
        row = cast("Mapping[str, Any]", raw_row)
        previous = unique_rows.get(row["q_id"])
        if previous is None or (row.get("o_created_at") or datetime.min.replace(tzinfo=UTC)) > (
            previous.get("o_created_at") or datetime.min.replace(tzinfo=UTC)
        ):
            unique_rows[row["q_id"]] = row
    records: list[ExportQuoteRecord] = []
    for row in unique_rows.values():
        meta = row["q_meta"] or {}
        article_meta = row["a_meta"] or {}
        details = row["q_details"] or {}
        stored_verified_at = details.get("verified_at")
        if isinstance(stored_verified_at, str):
            verified_at = datetime.fromisoformat(stored_verified_at.replace("Z", "+00:00"))
        elif isinstance(stored_verified_at, datetime):
            verified_at = stored_verified_at
        else:
            verified_at = datetime.combine(row["a_date"], time(12, 0), tzinfo=UTC)
        verification = VerificationRecord(
            verbatim_match=bool(details.get("verbatim_match", True)),
            metadata_verified=bool(details.get("metadata_verified", True)),
            method=str(details.get("method") or row["q_method"] or "db-export"),
            verified_at=verified_at,
        )
        records.append(
            ExportQuoteRecord.model_validate(
                {
                    "provenance": row.get("q_provenance") or row.get("a_provenance") or "fixture",
                    "quote_id": row["q_id"],
                    "quote_text_original": row["q_text"],
                    "speaker": str(row.get("q_speaker") or ""),
                    "speaker_resolved": bool(row.get("q_speaker_resolved") or False),
                    "quote_html": str(meta.get("quote_html") or ""),
                    "quote_text_en": row["q_text_en"] or "",
                    "source_id": row["s_id"],
                    "source_name": row["s_name"],
                    "publication_name": str(article_meta.get("publication_name") or ""),
                    "source_tier": row["s_tier"],
                    "source_country_region": row["s_region"],
                    "source_type": row["s_type"],
                    "rights_status": row["s_rights"],
                    "access_mode": row["s_access"],
                    "license_reference": row["s_license"] or "",
                    "discovery_method": row["s_discovery"],
                    "claim_only": row["s_claim"],
                    "original_reporting_flag": meta.get("original_reporting_flag") or "unknown",
                    "source_language": row["a_language"] or row["s_language"],
                    "publication_date": row["a_date"].isoformat(),
                    "article_name": row["a_title"] or "",
                    "article_author": str(article_meta.get("byline") or ""),
                    "article_url": row["a_url"],
                    "extraction_date": str(
                        article_meta.get("extraction_date") or row["a_date"].isoformat()
                    ),
                    "section_id": meta.get("section_id") or "other",
                    "is_obsolete": bool(row.get("o_obsolete") or False),
                    "obsolete_reason": str(row.get("o_reason") or ""),
                    "content_hash": (
                        str(meta.get("content_hash") or "")
                        if len(str(meta.get("content_hash") or "")) == 64
                        else str((row["q_details"] or {}).get("content_hash") or "")
                        if len(str((row["q_details"] or {}).get("content_hash") or "")) == 64
                        else row["a_hash"]
                    ),
                    "verification": verification.model_dump(mode="json"),
                    "notes": str(meta.get("notes") or ""),
                    "topic_id": row["q_topic"] or active_topic,
                    "topic_status": row["q_topic_status"] or "accepted",
                    "topic_rule_version": row["q_rule_version"] or "",
                    "topic_score": row["q_score"] or 0.0,
                    "matched_terms": list(row["q_terms"] or []),
                    "quote_language": row["q_language"] or "",
                    "language_confidence": row["q_lang_conf"] or 0.0,
                    "translation_model_snapshot": row["q_t_model"] or "",
                    "translation_prompt_version": row["q_t_prompt"] or "",
                    "translation_hash": row["q_t_hash"] or "",
                    "translation_status": row["q_t_status"] or "",
                }
            )
        )
    return records


def observed_audit_months(session: Session) -> list[date]:
    """Return the distinct UTC months that actually have audit_event rows."""
    from sqlalchemy import func

    rows = (
        session.execute(
            select(
                func.date_trunc(
                    "month", audit_events_table.c.created_at.op("AT TIME ZONE")("UTC")
                ).label("month")
            ).distinct()
        )
        .scalars()
        .all()
    )
    return [month.date() for month in rows if month is not None]


def provision_audit_partitions(session: Session, *, months_ahead: int = 1) -> None:
    """Create missing audit partitions and move matching rows out of DEFAULT."""
    if not _is_postgres_session(session):
        return
    session.execute(
        text("SELECT provision_audit_partitions(:months_ahead)"),
        {"months_ahead": months_ahead},
    )


def audit_partition_months(session: Session) -> list[date]:
    """Read physical audit_events child partitions from PostgreSQL's catalog."""
    rows = session.execute(
        text(
            "SELECT c.relname "
            "FROM pg_inherits h "
            "JOIN pg_class c ON c.oid = h.inhrelid "
            "WHERE h.inhparent = 'audit_events'::regclass "
            "AND c.relname ~ '^audit_events_[0-9]{4}_[0-9]{2}$'"
        )
    ).scalars()
    months: list[date] = []
    for name in rows:
        if not re.fullmatch(r"audit_events_\d{4}_\d{2}", str(name)):
            continue
        _, year, month = str(name).rsplit("_", 2)
        months.append(date(int(year), int(month), 1))
    return sorted(set(months))


def audit_default_partition_summary(session: Session) -> dict[str, Any]:
    """Expose rows that still have no monthly partition so retention cannot hide them."""
    row = (
        session.execute(
            text(
                "SELECT count(*) AS rows, "
                "COALESCE(array_agg(DISTINCT "
                "date_trunc('month', created_at AT TIME ZONE 'UTC')::date), "
                "ARRAY[]::date[]) AS months "
                "FROM audit_events_default"
            )
        )
        .mappings()
        .one()
    )
    return {"rows": int(row["rows"]), "months": list(row["months"] or [])}


def audit_partition_health(session: Session) -> dict[str, Any]:
    """Return physical partition months plus any unpartitioned DEFAULT rows."""
    default = audit_default_partition_summary(session)
    return {
        "partition_months": audit_partition_months(session),
        "default_partition_rows": default["rows"],
        "default_partition_months": default["months"],
    }


def sync_storage_partitions(session: Session, *, commit: bool = True) -> int:
    """Register physical audit partitions in storage_partitions as hot."""
    months = audit_partition_months(session)
    if not months:
        return 0
    rows = [{"table_name": "audit_events", "month": month, "state": "hot"} for month in months]
    statement = pg_insert(storage_partitions_table).values(rows)
    statement = statement.on_conflict_do_nothing(index_elements=["table_name", "month"])
    result = session.execute(statement.returning(storage_partitions_table.c.table_name))
    inserted = len(result.fetchall())
    if commit:
        session.commit()
    return inserted


def measure_longest_transaction_seconds(session: Session) -> float:
    """Measure the oldest active transaction in the current database."""
    value = session.execute(
        text(
            "SELECT COALESCE(MAX(EXTRACT(EPOCH FROM (now() - xact_start))), 0) "
            "FROM pg_stat_activity "
            "WHERE datname = current_database() AND xact_start IS NOT NULL"
        )
    ).scalar_one()
    return float(value or 0.0)


def measure_index_bloat_ratio(session: Session) -> float | None:
    """Measure leaf-index free/deleted-page ratio; None means pgstattuple is unavailable."""
    # shortcut: relpages is the cheap catalog estimate of leaf pages, so pgstatindex is
    # skipped for small indexes; the exact leaf_pages check still applies to survivors.
    statement = text(
        "SELECT MAX(bloat), COUNT(*) FROM ("
        "  SELECT LEAST(1.0, GREATEST(0.0, "
        "    (s.deleted_pages::numeric + s.empty_pages::numeric) "
        "      / NULLIF(s.leaf_pages::numeric, 0), "
        "    1.0 - s.avg_leaf_density::numeric / 100.0)) AS bloat "
        "  FROM ("
        "    SELECT i.indexrelid "
        "    FROM pg_stat_user_indexes i "
        "    JOIN pg_class idx ON idx.oid = i.indexrelid "
        "    JOIN pg_am am ON am.oid = idx.relam "
        "    WHERE i.schemaname = current_schema() AND am.amname = 'btree' "
        "      AND idx.relpages >= 10 "
        "      AND NOT EXISTS (SELECT 1 FROM pg_inherits h WHERE h.inhparent = i.indexrelid)"
        "  ) candidate "
        "  CROSS JOIN LATERAL pgstatindex(candidate.indexrelid) s "
        "  WHERE s.leaf_pages >= 10 AND s.avg_leaf_density IS NOT NULL "
        ") measured"
    )
    try:
        with session.begin_nested():
            row = session.execute(statement).one()
    except SQLAlchemyError:
        return None
    if int(row[1]) == 0:
        return None
    return min(1.0, max(0.0, float(row[0] or 0.0)))


def sync_sources(session: Session, rows: list[SourceRegistryRow], *, commit: bool = True) -> int:
    """Upsert registry rows into Postgres. No network access."""
    if not rows:
        return 0

    values = [row.model_dump(mode="python") for row in rows]
    # Single column definition lives in tables.py; keep upserts in sync with it.
    columns = [c.name for c in sources_table.columns if c.name not in ("created_at", "updated_at")]
    statement = pg_insert(sources_table).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=["source_id"],
        set_={
            **{name: getattr(statement.excluded, name) for name in columns},
            "updated_at": datetime.now(UTC),
        },
    )
    session.execute(statement)
    if commit:
        session.commit()
    return len(values)


def apply_reverification_to_postgres(
    settings: Settings,
    *,
    repaired: Sequence[ExportQuoteRecord],
    quarantined: Mapping[str, str],
    run_id: str,
    partition_date: date | None = None,
) -> None:
    """Repair speaker attribution on quotes and quarantine reverification failures.

    Quote id, text, offsets, content hash and provenance are never rewritten; only
    speaker fields and verification details may change. Failures are quarantined, not
    deleted, so the rows stay auditable and cannot be re-projected as verified.
    """
    if not settings.persist_to_postgres:
        return
    if not repaired and not quarantined:
        return

    from ..pipeline import default_session_context
    from .locking import advisory_lock

    events: list[dict[str, Any]] = []
    # Shared engine and shared write lock; session_scope keeps one commit/rollback boundary.
    with (
        advisory_lock(settings),
        default_session_context(settings) as session,
        session_scope(lambda: session),
    ):
        start_pipeline_run(
            session,
            run_id=run_id,
            pipeline="reverify",
            partition_date=partition_date,
            commit=False,
        )
        for record in repaired:
            session.execute(
                update(quotes_table)
                .where(quotes_table.c.canonical_quote_id == record.quote_id)
                .values(
                    speaker=record.speaker,
                    speaker_resolved=bool(record.speaker_resolved),
                    verification_status="verified",
                    verification_details=_jsonable(record.verification.model_dump(mode="json")),
                )
            )
            events.append(
                {
                    "run_id": run_id,
                    "step": "reverify",
                    "entity_type": "quote",
                    "entity_id": record.quote_id,
                    "status": "repaired",
                    "reason": "reverify_v1: speaker attribution repaired",
                }
            )
        for quote_id, reason in quarantined.items():
            session.execute(
                update(quotes_table)
                .where(quotes_table.c.canonical_quote_id == quote_id)
                .values(
                    verification_status="quarantined",
                    verification_details={
                        "method": "reverify_v1",
                        "status": "quarantined",
                        "reason": reason,
                    },
                )
            )
            events.append(
                {
                    "run_id": run_id,
                    "step": "reverify",
                    "entity_type": "quote",
                    "entity_id": quote_id,
                    "status": "quarantined",
                    "reason": reason,
                }
            )
        append_audit_events(session, events, commit=False)
        finish_pipeline_run(
            session,
            run_id=run_id,
            status="succeeded",
            stats={"repaired": len(repaired), "quarantined": len(quarantined)},
            commit=False,
            pipeline="reverify",
        )
