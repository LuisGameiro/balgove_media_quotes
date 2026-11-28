"""High-signal analytical Cypher queries for the derived Neo4j projection.

Covers:
1. Multi-hop supersession/obsolescence lineage chains.
2. Speaker position & stance timelines.
3. Cross-tier and regional narrative divergence.
4. GraphRAG context pack subgraph retrieval.
"""

from __future__ import annotations

import re
from typing import Any

from .protocol import GraphSessionProtocol


def _normalize_speaker_key(name: str) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", name.strip().lower())
    return re.sub(r"[-\s]+", "_", cleaned)


def fetch_sync_metadata(session: GraphSessionProtocol) -> dict[str, Any]:
    """Read the most recent non-fixture projection sync summary."""
    res = session.run(
        "MATCH (m:ProjectionMetadata) "
        "WHERE m.key STARTS WITH 'media_quotes:' "
        "  AND coalesce(m.provenance, 'fixture') <> 'fixture' "
        "RETURN m.scope AS scope, "
        "       m.topic_id AS topic_id, "
        "       m.provenance AS provenance, "
        "       m.report_date AS report_date, "
        "       m.run_id AS run_id, "
        "       m.last_synced_at AS last_synced_at, "
        "       m.quotes_projected AS quotes_projected, "
        "       m.sources_projected AS sources_projected, "
        "       m.articles_projected AS articles_projected, "
        "       m.speakers_projected AS speakers_projected, "
        "       m.fixture_records_skipped AS fixture_records_skipped, "
        "       m.error_count AS error_count "
        "ORDER BY m.last_synced_at DESC LIMIT 1"
    )
    rows = res.data()
    return rows[0] if rows else {}


def fetch_supersession_lineage(session: GraphSessionProtocol, quote_id: str) -> dict[str, Any]:
    """Retrieve all immediate superseded and superseding links for a quote."""
    # Collect each side independently: two OPTIONAL MATCHes would emit a Cartesian
    # product, so rows[0] would hide every link but one.
    query = """
    MATCH (q:Quote {canonical_quote_id: $quote_id})
    WHERE coalesce(q.provenance, 'fixture') <> 'fixture'
    WITH q
    OPTIONAL MATCH (q)-[sup:SUPERSEDES]->(ancestor:Quote)
    WITH q, collect(CASE WHEN ancestor IS NULL THEN null ELSE {
        quote_id: ancestor.canonical_quote_id,
        quote_text: ancestor.quote_text_raw,
        reason: sup.reason
    } END) AS ancestors
    OPTIONAL MATCH (descendant:Quote)-[dsup:SUPERSEDES]->(q)
    WITH q, ancestors, collect(CASE WHEN descendant IS NULL THEN null ELSE {
        quote_id: descendant.canonical_quote_id,
        quote_text: descendant.quote_text_raw,
        reason: dsup.reason
    } END) AS descendants
    RETURN q.canonical_quote_id AS quote_id,
           q.quote_text_raw AS quote_text,
           q.publication_date AS publication_date,
           q.is_obsolete AS is_obsolete,
           [a IN ancestors WHERE a IS NOT NULL] AS superseded,
           [d IN descendants WHERE d IS NOT NULL] AS superseded_by
    """
    res = session.run(query, {"quote_id": quote_id})
    rows = res.data()
    if not rows:
        return {}
    row = rows[0]
    ancestors = row.get("superseded") or []
    descendants = row.get("superseded_by") or []
    return {
        "quote_id": row.get("quote_id"),
        "quote_text": row.get("quote_text"),
        "publication_date": row.get("publication_date"),
        "is_obsolete": row.get("is_obsolete"),
        "superseded": ancestors,
        "superseded_by": descendants,
        "superseded_id": ancestors[0].get("quote_id") if ancestors else None,
        "superseded_by_id": descendants[0].get("quote_id") if descendants else None,
    }


def fetch_speaker_timeline(
    session: GraphSessionProtocol,
    speaker: str,
    topic_id: str = "ukraine-war",
    *,
    fuzzy: bool = True,
) -> list[dict[str, Any]]:
    """Retrieve chronological statements by a speaker, preferring exact keys."""
    cleaned_speaker = speaker.strip()
    if not cleaned_speaker:
        return []
    speaker_key = _normalize_speaker_key(cleaned_speaker)
    params = {
        "speaker": cleaned_speaker,
        "speaker_key": speaker_key,
        "topic_id": topic_id,
    }
    exact_query = """
    MATCH (sp:Speaker)-[:SAID]->(q:Quote)-[:ON_TOPIC]->(t:Topic {topic_id: $topic_id})
    WHERE sp.speaker_key = $speaker_key
      AND coalesce(q.provenance, 'fixture') <> 'fixture'
    MATCH (q)-[:IN_SECTION]->(sec:Section)
    MATCH (a:Article)-[:CONTAINS]->(q)
    MATCH (s:Source)-[:PUBLISHED]->(a)
    RETURN sp.display_name AS speaker,
           t.topic_id AS topic_id,
           q.canonical_quote_id AS quote_id,
           q.quote_text_raw AS quote_text,
           q.publication_date AS publication_date,
           sec.section_id AS section_id,
           s.source_id AS source_id,
           s.tier AS source_tier,
           s.country_region AS country_region,
           q.is_obsolete AS is_obsolete
    ORDER BY q.publication_date ASC, q.canonical_quote_id ASC
    """
    rows = session.run(exact_query, params).data()
    if rows or not fuzzy:
        return rows

    fuzzy_query = exact_query.replace(
        "WHERE sp.speaker_key = $speaker_key",
        "WHERE toLower(sp.display_name) CONTAINS toLower($speaker)",
    )
    return session.run(fuzzy_query, params).data()


def fetch_cross_tier_divergence(
    session: GraphSessionProtocol,
    topic_id: str = "ukraine-war",
    section_id: str | None = None,
) -> list[dict[str, Any]]:
    """Aggregate quote volume and outlet distribution across source tiers and regions."""
    query = """
    MATCH (s:Source)-[:PUBLISHED]->(a:Article)
    MATCH (a)-[:CONTAINS]->(q:Quote)-[:ON_TOPIC]->(t:Topic {topic_id: $topic_id})
    MATCH (q)-[:IN_SECTION]->(sec:Section)
    WHERE ($section_id IS NULL OR sec.section_id = $section_id)
      AND coalesce(q.provenance, 'fixture') <> 'fixture'
    RETURN s.tier AS tier,
           s.country_region AS country_region,
           s.claim_only AS claim_only,
           sec.section_id AS section_id,
           count(q) AS quote_count,
           collect(DISTINCT s.source_id) AS sources
    ORDER BY s.tier ASC, quote_count DESC
    """
    res = session.run(query, {"topic_id": topic_id, "section_id": section_id})
    return res.data()


def fetch_graphrag_subgraph(
    session: GraphSessionProtocol,
    topic_id: str = "ukraine-war",
    section_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Retrieve active quotes enriched with speaker and supersession context."""
    query = """
    MATCH (s:Source)-[:PUBLISHED]->(a:Article)
    MATCH (a)-[:CONTAINS]->(q:Quote)-[:ON_TOPIC]->(t:Topic {topic_id: $topic_id})
    MATCH (q)-[:IN_SECTION]->(sec:Section)
    WHERE q.is_obsolete = false
      AND coalesce(q.provenance, 'fixture') <> 'fixture'
      AND ($section_id IS NULL OR sec.section_id = $section_id)
    WITH s, a, q, sec, t
    ORDER BY q.publication_date DESC, s.tier ASC
    LIMIT $limit
    OPTIONAL MATCH (sp:Speaker)-[:SAID]->(q)
    OPTIONAL MATCH (q)-[sup:SUPERSEDES]->(old_q:Quote)
    RETURN t.topic_id AS topic_id,
           q.canonical_quote_id AS quote_id,
           q.quote_text_raw AS quote_text,
           q.quote_text_en AS quote_text_en,
           q.quote_language AS quote_language,
           q.publication_date AS publication_date,
           a.canonical_url AS article_url,
           s.source_id AS source_id,
           s.tier AS tier,
           s.country_region AS country_region,
           s.claim_only AS claim_only,
           sec.section_id AS section_id,
           sp.display_name AS speaker,
           old_q.canonical_quote_id AS supersedes_quote_id,
           sup.reason AS supersession_reason
    ORDER BY q.publication_date DESC, s.tier ASC
    """
    res = session.run(
        query,
        {
            "topic_id": topic_id,
            "section_id": section_id,
            "limit": limit,
        },
    )
    return res.data()
