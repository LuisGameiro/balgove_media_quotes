"""Deterministic projection of verified media quotes from Postgres / JSONL into Neo4j.

Postgres remains the authoritative single source of record. All graph writes are
idempotent Cypher MERGE projections. Fixture records are tagged in the graph and can
only be projected when explicitly allowed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from ..models import ExportQuoteRecord
from .protocol import (
    GraphSessionProtocol,
    GraphSyncStats,
    GraphWriteTransactionProtocol,
    consume_write,
)
from .queries import _normalize_speaker_key


def _get_val(obj: Any, key: str, default: Any = None) -> Any:
    val = obj.get(key, default) if isinstance(obj, Mapping) else getattr(obj, key, default)
    return default if val is None else val


_MERGE_QUOTE_CYPHER = """
MERGE (s:Source {source_id: $source_id})
SET s.source_name = $source_name,
    s.tier = $source_tier,
    s.country_region = $source_country_region,
    s.source_type = $source_type,
    s.claim_only = $claim_only,
    s.rights_status = $rights_status

MERGE (a:Article {canonical_url: $article_url})
SET a.title = $article_name,
    a.publication_date = $publication_date,
    a.content_hash = $content_hash,
    a.author = $article_author

MERGE (s)-[:PUBLISHED]->(a)

MERGE (q:Quote {canonical_quote_id: $quote_id})
SET q.quote_text_raw = $quote_text_raw,
    q.quote_text_en = $quote_text_en,
    q.quote_language = $quote_language,
    q.publication_date = $publication_date,
    q.is_obsolete = $is_obsolete,
    q.obsolete_reason = $obsolete_reason,
    q.topic_id = $topic_id,
    q.provenance = $provenance

MERGE (a)-[:CONTAINS]->(q)

MERGE (sec:Section {section_id: $section_id})
MERGE (q)-[:IN_SECTION]->(sec)

MERGE (t:Topic {topic_id: $topic_id})
MERGE (q)-[:ON_TOPIC]->(t)
"""

_MERGE_SPEAKER_CYPHER = """
MATCH (q:Quote {canonical_quote_id: $quote_id})
MERGE (sp:Speaker {speaker_key: $speaker_key})
ON CREATE SET sp.display_name = $speaker_name
SET sp.display_name = CASE
    WHEN coalesce($provenance, 'fixture') <> 'fixture' THEN $speaker_name
    ELSE sp.display_name
END
MERGE (sp)-[:SAID]->(q)
"""

_MERGE_TERM_CYPHER = """
MATCH (q:Quote {canonical_quote_id: $quote_id})
MERGE (tm:Term {term_key: $term_key})
MERGE (q)-[:MENTIONS]->(tm)
"""

# Endpoints can fall outside a date-scoped sync; MERGE keeps the cross-day edge by
# projecting a stub Quote with just its canonical id.
_MERGE_SUPERSESSION_CYPHER = """
MERGE (newer:Quote {canonical_quote_id: $newer_quote_id})
MERGE (older:Quote {canonical_quote_id: $older_quote_id})
MERGE (newer)-[sup:SUPERSEDES]->(older)
SET sup.reason = $reason
"""

# Bound memory for range sync and keep batch boundaries deterministic for offline tests.
_BATCH_SIZE = 100


def _unwind(cypher: str) -> str:
    """Turn a single-row MERGE template into an UNWIND batch over ``$rows``."""
    body = re.sub(r"\$(\w+)", lambda match: f"row.{match.group(1)}", cypher)
    return f"UNWIND $rows AS row\n{body}"


_MERGE_QUOTES_CYPHER = _unwind(_MERGE_QUOTE_CYPHER)
_MERGE_SPEAKERS_CYPHER = _unwind(_MERGE_SPEAKER_CYPHER)
_MERGE_TERMS_CYPHER = _unwind(_MERGE_TERM_CYPHER)
_MERGE_SUPERSESSIONS_CYPHER = _unwind(_MERGE_SUPERSESSION_CYPHER)

_WRITE_SYNC_METADATA_CYPHER = """
MERGE (m:ProjectionMetadata {key: $key})
SET m.scope = $scope,
    m.topic_id = $topic_id,
    m.provenance = $provenance,
    m.report_date = $report_date,
    m.run_id = $run_id,
    m.last_synced_at = $last_synced_at,
    m.quotes_projected = $quotes_projected,
    m.sources_projected = $sources_projected,
    m.articles_projected = $articles_projected,
    m.speakers_projected = $speakers_projected,
    m.fixture_records_skipped = $fixture_records_skipped,
    m.error_count = $error_count
"""

_DELETE_LEGACY_METADATA_CYPHER = """
MATCH (m:ProjectionMetadata {key: 'media_quotes'}) DETACH DELETE m
"""

_DELETE_QUOTE_IDS_CYPHER = (
    "MATCH (q:Quote) WHERE q.canonical_quote_id IN $quote_ids DETACH DELETE q"
)

_GET_GRAPH_QUOTE_IDS_CYPHER = """
MATCH (q:Quote)
WHERE q.topic_id = $topic_id
  AND ($include_fixtures = true OR q.provenance <> 'fixture')
  AND ($report_date IS NULL OR q.publication_date = $report_date)
RETURN q.canonical_quote_id AS quote_id
"""


def _run_write_batch(
    session: GraphSessionProtocol,
    cypher: str,
    parameters: Mapping[str, Any],
) -> None:
    """Run one Cypher statement as a managed Neo4j write transaction."""

    def work(tx: GraphWriteTransactionProtocol) -> None:
        consume_write(tx.run(cypher, parameters))

    session.execute_write(work)


def _metadata_key(*, topic_id: str, provenance: str, scope: str, report_date: str) -> str:
    return f"media_quotes:{topic_id}:{provenance}:{scope}:{report_date or 'all'}"


def delete_quote_ids_from_graph(session: GraphSessionProtocol, quote_ids: Sequence[str]) -> int:
    """Detach-delete stale or quarantined quotes so no old node or relationship survives."""
    ids = list(dict.fromkeys(quote_id for quote_id in quote_ids if quote_id))
    if not ids:
        return 0
    _run_write_batch(session, _DELETE_QUOTE_IDS_CYPHER, {"quote_ids": ids})
    return len(ids)


def project_records_to_graph(
    records: Iterable[ExportQuoteRecord | Mapping[str, Any]],
    session: GraphSessionProtocol,
    *,
    allow_fixtures: bool = True,
    topic_id: str = "ukraine-war",
    provenance: str = "mixed",
    scope: str = "adhoc",
    report_date: date | str | None = None,
    run_id: str | None = None,
) -> GraphSyncStats:
    """Project verified quote records with deterministic UNWIND MERGE batches."""
    quotes_count = 0
    fixtures_skipped = 0
    sources_seen: set[str] = set()
    articles_seen: set[str] = set()
    speakers_seen: set[str] = set()
    errors: list[str] = []
    quote_rows: list[dict[str, Any]] = []
    speaker_rows: list[dict[str, Any]] = []
    term_rows: list[dict[str, Any]] = []
    supersession_rows: list[dict[str, Any]] = []
    pending = 0

    def flush() -> None:
        nonlocal pending, quotes_count
        if not pending:
            return
        for cypher, rows in (
            (_MERGE_QUOTES_CYPHER, quote_rows),
            (_MERGE_SPEAKERS_CYPHER, speaker_rows),
            (_MERGE_TERMS_CYPHER, term_rows),
            (_MERGE_SUPERSESSIONS_CYPHER, supersession_rows),
        ):
            if not rows:
                continue
            try:
                _run_write_batch(session, cypher, {"rows": list(rows)})
            except Exception as exc:  # one batch failure must not abort the whole sync
                errors.append(f"Error projecting batch: {exc}")
            else:
                if cypher is _MERGE_QUOTES_CYPHER:
                    quotes_count += len(rows)
                    sources_seen.update(row["source_id"] for row in rows)
                    articles_seen.update(row["article_url"] for row in rows)
                elif cypher is _MERGE_SPEAKERS_CYPHER:
                    speakers_seen.update(row["speaker_key"] for row in rows)
            rows.clear()
        pending = 0

    for rec in records:
        try:
            raw_provenance = _get_val(rec, "provenance", "fixture")
            provenance_value = (
                raw_provenance.value if hasattr(raw_provenance, "value") else str(raw_provenance)
            ) or "fixture"
            if provenance_value == "fixture" and not allow_fixtures:
                fixtures_skipped += 1
                continue

            quote_id = str(_get_val(rec, "quote_id") or "")
            if not quote_id:
                continue

            source_id = str(_get_val(rec, "source_id") or "")
            article_url = str(_get_val(rec, "article_url") or "")
            pub_date = _get_val(rec, "publication_date")
            pub_date_str = (
                pub_date.isoformat() if hasattr(pub_date, "isoformat") else str(pub_date or "")
            )

            raw_source_type = _get_val(rec, "source_type", "independent")
            source_type_str = (
                raw_source_type.value if hasattr(raw_source_type, "value") else str(raw_source_type)
            )

            raw_rights = _get_val(rec, "rights_status", "license_held")
            rights_str = raw_rights.value if hasattr(raw_rights, "value") else str(raw_rights)

            quote_text_raw = str(
                _get_val(rec, "quote_text_original") or _get_val(rec, "quote_text_raw") or ""
            )

            quote_rows.append(
                {
                    "source_id": source_id,
                    "source_name": str(_get_val(rec, "source_name", source_id)),
                    "source_tier": int(_get_val(rec, "source_tier", 1)),
                    "source_country_region": str(
                        _get_val(rec, "source_country_region", "international")
                    ),
                    "source_type": source_type_str,
                    "claim_only": bool(_get_val(rec, "claim_only", False)),
                    "rights_status": rights_str,
                    "article_url": article_url,
                    "article_name": str(_get_val(rec, "article_name", "")),
                    "article_author": str(_get_val(rec, "article_author", "")),
                    "publication_date": pub_date_str,
                    "content_hash": str(_get_val(rec, "content_hash", "")),
                    "quote_id": quote_id,
                    "quote_text_raw": quote_text_raw,
                    "quote_text_en": str(_get_val(rec, "quote_text_en", "")),
                    "quote_language": str(_get_val(rec, "quote_language", "")),
                    "is_obsolete": bool(_get_val(rec, "is_obsolete", False)),
                    "obsolete_reason": str(_get_val(rec, "obsolete_reason", "")),
                    "topic_id": str(_get_val(rec, "topic_id", topic_id)),
                    "section_id": str(_get_val(rec, "section_id", "other")),
                    "provenance": provenance_value,
                }
            )
            speaker = str(_get_val(rec, "speaker") or "").strip()
            if speaker:
                speaker_key = _normalize_speaker_key(speaker)
                if speaker_key:
                    speaker_rows.append(
                        {
                            "quote_id": quote_id,
                            "speaker_key": speaker_key,
                            "speaker_name": speaker,
                            "provenance": provenance_value,
                        }
                    )

            for term in _get_val(rec, "matched_terms") or []:
                term_clean = re.sub(r"[^\w\s-]", "", str(term).strip().lower())
                term_key = re.sub(r"[-\s]+", "_", term_clean)
                if term_key:
                    term_rows.append({"quote_id": quote_id, "term_key": term_key})

            # `superseded_by` holds newer quotes: edges run newer -> older. The notes
            # fallback is the opposite direction for records without that list.
            superseded_ids = _get_val(rec, "superseded_by")
            newer_ids = (
                [str(item) for item in superseded_ids if item]
                if isinstance(superseded_ids, list)
                else []
            )
            reason = str(_get_val(rec, "obsolete_reason", "superseded"))
            for newer_id in newer_ids:
                supersession_rows.append(
                    {
                        "newer_quote_id": newer_id,
                        "older_quote_id": quote_id,
                        "reason": reason,
                    }
                )
            superseded_id = _get_val(rec, "superseded_id")
            if not superseded_id and not newer_ids:
                notes_text = str(_get_val(rec, "notes", ""))
                m = re.search(r"supersedes:?\s*(Q-\d{8}-\d{4})", notes_text, re.IGNORECASE)
                if m:
                    superseded_id = m.group(1)
            if superseded_id:
                supersession_rows.append(
                    {
                        "newer_quote_id": quote_id,
                        "older_quote_id": str(superseded_id),
                        "reason": reason,
                    }
                )

            pending += 1
            if pending >= _BATCH_SIZE:
                flush()
        except Exception as exc:
            errors.append(f"Error projecting quote {getattr(rec, 'quote_id', '?')}: {exc}")

    flush()
    stats = GraphSyncStats(
        quotes_projected=quotes_count,
        sources_projected=len(sources_seen),
        articles_projected=len(articles_seen),
        speakers_projected=len(speakers_seen),
        fixture_records_skipped=fixtures_skipped,
        errors=errors,
    )
    report_date_str = (
        report_date.isoformat() if isinstance(report_date, date) else str(report_date or "")
    )
    if not (quotes_count == 0 and errors):
        # A wholly failed projection must not publish fresh sync metadata.
        try:
            _run_write_batch(
                session,
                _WRITE_SYNC_METADATA_CYPHER,
                {
                    "key": _metadata_key(
                        topic_id=topic_id,
                        provenance=provenance,
                        scope=scope,
                        report_date=report_date_str,
                    ),
                    "scope": scope,
                    "topic_id": topic_id,
                    "provenance": provenance,
                    "report_date": report_date_str,
                    "run_id": run_id or f"adhoc-{uuid4()}",
                    "last_synced_at": datetime.now(UTC).isoformat(),
                    "quotes_projected": stats.quotes_projected,
                    "sources_projected": stats.sources_projected,
                    "articles_projected": stats.articles_projected,
                    "speakers_projected": stats.speakers_projected,
                    "fixture_records_skipped": stats.fixture_records_skipped,
                    "error_count": len(stats.errors),
                },
            )
        except Exception as exc:
            errors.append(f"Error writing sync metadata: {exc}")
    try:
        _run_write_batch(session, _DELETE_LEGACY_METADATA_CYPHER, {})
    except Exception as exc:
        errors.append(f"Error deleting legacy sync metadata: {exc}")
    return stats


def sync_postgres_to_graph(
    engine: Engine,
    session: GraphSessionProtocol,
    topic_id: str = "ukraine-war",
    report_date: date | None = None,
    *,
    include_fixtures: bool = False,
    run_id: str | None = None,
) -> GraphSyncStats:
    """Read verified quotes from Postgres and project them to Neo4j."""
    query = """
    SELECT q.canonical_quote_id AS quote_id,
           q.quote_text_raw,
           q.quote_text_en,
           q.quote_language,
           q.speaker,
           q.matched_terms,
           q.topic_id,
           q.provenance,
           qc.section AS section_id,
           coalesce(obs.is_obsolete, false) AS is_obsolete,
           obs.reason AS obsolete_reason,
           coalesce(obs.superseded_by, ARRAY[]::text[]) AS superseded_by,
           q.quote_metadata->>'notes' AS notes,
           a.canonical_url AS article_url,
           a.title AS article_name,
           a.publication_date,
           a.content_hash,
           coalesce(a.article_metadata->>'byline', '') AS article_author,
           s.source_id,
           s.source_name,
           s.tier AS source_tier,
           s.country_region AS source_country_region,
           s.source_type,
           s.claim_only,
           s.rights_status
    FROM quotes q
    JOIN articles a ON q.article_id = a.article_id
    JOIN sources s ON a.source_id = s.source_id
    LEFT JOIN LATERAL (
        SELECT section
        FROM quote_classifications
        WHERE quote_id = q.quote_id
        ORDER BY created_at DESC
        LIMIT 1
    ) qc ON true
    LEFT JOIN LATERAL (
        SELECT flag.is_obsolete,
               flag.reason,
               coalesce(
                   array_agg(cq.canonical_quote_id ORDER BY cq.canonical_quote_id)
                       FILTER (WHERE cq.quote_id IS NOT NULL),
                   ARRAY[]::text[]
               ) AS superseded_by
        FROM obsolescence_flags flag
        LEFT JOIN quotes cq ON cq.quote_id = ANY(flag.superseded_by)
        WHERE flag.quote_id = q.quote_id
        GROUP BY flag.quote_id, flag.is_obsolete, flag.reason, flag.created_at
        ORDER BY flag.created_at DESC
        LIMIT 1
    ) obs ON true
    WHERE q.verification_status = 'verified'
      AND q.topic_status = 'accepted'
      AND q.topic_id = :topic_id
      AND (CAST(:report_date AS DATE) IS NULL OR a.publication_date = CAST(:report_date AS DATE))
      AND (:include_fixtures = true OR q.provenance <> 'fixture')
    """
    params: dict[str, Any] = {
        "topic_id": topic_id,
        "report_date": report_date,
        "include_fixtures": include_fixtures,
    }
    with engine.connect() as conn:
        # Reuse the exact projection filter so the two sources cannot drift apart.
        # `query` is a fixed local literal; all operator input is bound via `params`.
        live_ids = {
            str(row[0])
            for row in conn.execute(
                text(f"SELECT quote_id FROM ({query}) AS projected"),  # noqa: S608
                params,
            )
        }
        report_date_param = (
            report_date.isoformat()
            if isinstance(report_date, date)
            else str(report_date or "") or None
        )
        try:
            graph_rows = session.run(
                _GET_GRAPH_QUOTE_IDS_CYPHER,
                {
                    "topic_id": topic_id,
                    "include_fixtures": include_fixtures,
                    "report_date": report_date_param,
                },
            ).data()
        except Exception as exc:
            raise RuntimeError(f"Neo4j stale-quote scan failed: {exc}") from exc
        stale_ids = sorted({str(row["quote_id"]) for row in graph_rows} - live_ids)
        if stale_ids:
            delete_quote_ids_from_graph(session, stale_ids)

        result = (
            conn.execution_options(stream_results=True)
            .execute(text(query), params)
            .yield_per(_BATCH_SIZE)
        )
        return project_records_to_graph(
            (dict(row) for row in result.mappings()),
            session,
            allow_fixtures=include_fixtures,
            topic_id=topic_id,
            provenance="mixed" if include_fixtures else "live_feed",
            scope="db",
            report_date=report_date,
            run_id=run_id,
        )
