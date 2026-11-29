"""Unit tests for Track B Neo4j derived graph projection features.

Covers:
1. Schema initialization (uniqueness constraints and indexes).
2. Pure deterministic projection from ExportQuoteRecord sequences.
3. Graph analytical queries (lineage, speaker timeline, divergence, GraphRAG context).
4. Graph-aware bounded context pack builder.
5. CLI subcommands (`mq graph init`, `sync`, `status`, `lineage`, `speaker`, `divergence`,
   `context`).
6. Dashboard graph projection summary.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from media_quotes import cli
from media_quotes.config import Settings
from media_quotes.context_pack import build_graph_context_pack
from media_quotes.dashboard import graph_projection_summary
from media_quotes.graph import (
    CONSTRAINTS,
    INDEXES,
    GraphSyncStats,
    fetch_cross_tier_divergence,
    fetch_graphrag_subgraph,
    fetch_speaker_timeline,
    fetch_supersession_lineage,
    init_schema,
    project_records_to_graph,
)
from media_quotes.models import (
    ExportQuoteRecord,
    VerificationRecord,
)


class MockResult:
    """Mock result cursor for GraphSessionProtocol."""

    def __init__(
        self,
        data: list[dict[str, Any]] | None = None,
        *,
        consume_error: Exception | None = None,
        summary: Any = None,
    ) -> None:
        self._data = data or []
        self._consume_error = consume_error
        self._summary = summary if summary is not None else object()
        self.consume_calls = 0

    def data(self) -> list[dict[str, Any]]:
        # Match the real driver: data() returns the remainder and consumes it.
        rows, self._data = self._data, []
        return rows

    def consume(self) -> Any:
        self.consume_calls += 1
        self._data = []
        if self._consume_error is not None:
            raise self._consume_error
        return self._summary

    def __iter__(self) -> Any:
        return iter(self._data)


class MockSession:
    """Mock in-memory session for GraphSessionProtocol."""

    def __init__(self, query_responses: Mapping[str, list[dict[str, Any]]] | None = None) -> None:
        self.queries: list[tuple[str, Mapping[str, Any] | None]] = []
        self.results: list[MockResult] = []
        self._responses = dict(query_responses or {})

    def run(
        self, query: str, parameters: Mapping[str, Any] | None = None, **kwargs: Any
    ) -> MockResult:
        self.queries.append((query, parameters))
        for key, res in self._responses.items():
            if key in query:
                result = MockResult(res)
                self.results.append(result)
                return result
        result = MockResult([])
        self.results.append(result)
        return result

    def execute_write(self, transaction_function: Any) -> Any:
        return transaction_function(self)

    def close(self) -> None:
        pass


class MockDriver:
    """Mock in-memory driver for GraphDriverProtocol."""

    def __init__(self, session: MockSession | None = None) -> None:
        self._session = session or MockSession()
        self.connected = True

    def session(self, **kwargs: Any) -> MockSession:
        return self._session

    def verify_connectivity(self) -> None:
        if not self.connected:
            raise ConnectionError("Neo4j unreachable")

    def close(self) -> None:
        pass


def _make_sample_record(
    quote_id: str = "Q-20261123-0001",
    speaker: str = "Andrii Kovalenko",
    is_obsolete: bool = False,
    superseded_id: str | None = None,
) -> ExportQuoteRecord:
    rec = ExportQuoteRecord(
        quote_id=quote_id,
        quote_text_original="Air defence deliveries will accelerate this winter.",
        quote_text_en="Air defence deliveries will accelerate this winter.",
        source_id="guardian",
        source_name="The Guardian",
        source_tier=2,
        source_country_region="United Kingdom",
        source_type="independent",
        rights_status="license_held",
        access_mode="public_rss_permitted",
        discovery_method="rss",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date=date(2026, 11, 23),
        article_name="Ukraine air defence update",
        article_author="Jane Reporter",
        speaker=speaker,
        speaker_resolved=True,
        article_url="https://www.theguardian.com/world/2026/nov/23/ukraine-air-defence",
        extraction_date=datetime(2026, 11, 23, 10, 0, 0),
        section_id="war_intensity",
        is_obsolete=is_obsolete,
        obsolete_reason="Newer delivery announcement" if is_obsolete else "",
        content_hash="a" * 64,
        verification=VerificationRecord(
            verbatim_match=True,
            metadata_verified=True,
            method="sha256-exact",
            verified_at=datetime(2026, 11, 23, 10, 5, 0),
        ),
        matched_terms=["air defence", "nato aid"],
        notes=f"supersedes: {superseded_id}" if superseded_id else "",
    )
    return rec


def test_init_schema_executes_all_constraints_and_indexes() -> None:
    session = MockSession()
    applied = init_schema(session)
    assert len(applied) == len(CONSTRAINTS) + len(INDEXES)
    assert len(session.queries) == len(applied)
    assert any("source_id_unique" in q[0] for q in session.queries)
    assert any("quote_id_unique" in q[0] for q in session.queries)
    assert any("speaker_key_unique" in q[0] for q in session.queries)


def test_project_records_to_graph_creates_nodes_and_relationships() -> None:
    session = MockSession()
    rec1 = _make_sample_record("Q-20261123-0001", speaker="Andrii Kovalenko")
    rec2 = _make_sample_record(
        "Q-20261123-0002",
        speaker="Andrii Kovalenko",
        is_obsolete=True,
        superseded_id="Q-20261123-0001",
    )

    stats = project_records_to_graph([rec1, rec2], session)
    assert stats.quotes_projected == 2
    assert stats.sources_projected == 1
    assert stats.articles_projected == 1
    assert stats.speakers_projected == 1
    assert not stats.errors

    # Verify speaker MERGE and term MERGE were executed
    queries_text = [q[0] for q in session.queries]
    assert any("MERGE (sp:Speaker" in q for q in queries_text)
    assert any("MERGE (tm:Term" in q for q in queries_text)
    assert any("MERGE (newer)-[sup:SUPERSEDES]->(older)" in q for q in queries_text)
    assert any("ProjectionMetadata" in q for q in queries_text)
    metadata_params = next(
        params for query, params in session.queries if "ProjectionMetadata" in query
    )
    assert metadata_params is not None
    assert metadata_params["quotes_projected"] == 2
    assert metadata_params["error_count"] == 0


def test_supersession_edges_use_canonical_ids_and_newer_to_older_direction() -> None:
    session = MockSession()
    # The Postgres path yields the obsolete (older) quote with `superseded_by` holding
    # canonical ids of its newer replacements.
    obsolete = {
        "quote_id": "Q-20261120-0001",
        "source_id": "guardian",
        "article_url": "https://example.invalid/old",
        "publication_date": date(2026, 11, 20),
        "content_hash": "a" * 64,
        "is_obsolete": True,
        "obsolete_reason": "superseded",
        "superseded_by": ["Q-20261123-0001", "Q-20261124-0001"],
    }
    newer_by_notes = {
        "quote_id": "Q-20261125-0001",
        "source_id": "guardian",
        "article_url": "https://example.invalid/new",
        "publication_date": date(2026, 11, 25),
        "content_hash": "b" * 64,
        "notes": "supersedes: Q-20261120-0001",
    }
    stats = project_records_to_graph([obsolete, newer_by_notes], session)
    assert not stats.errors

    edges = [
        row
        for query, params in session.queries
        if "MERGE (newer)-[sup:SUPERSEDES]->(older)" in query
        for row in (params or {})["rows"]
    ]
    assert len(edges) == 3
    # List path: newer canonical ids -> the flagged (older) quote.
    assert {edge["newer_quote_id"] for edge in edges[:2]} == {
        "Q-20261123-0001",
        "Q-20261124-0001",
    }
    assert {edge["older_quote_id"] for edge in edges[:2]} == {"Q-20261120-0001"}
    # Notes-regex path keeps the current quote as the newer node.
    assert edges[2]["newer_quote_id"] == "Q-20261125-0001"
    assert edges[2]["older_quote_id"] == "Q-20261120-0001"
    assert all(edge["reason"] for edge in edges)


def test_projection_batches_rows_instead_of_one_call_per_record() -> None:
    from media_quotes.graph import sync as sync_module

    session = MockSession()
    records = [
        _make_sample_record(f"Q-20261123-{index:04d}", speaker="Andrii Kovalenko")
        for index in range(150)
    ]
    stats = project_records_to_graph(records, session)
    assert stats.quotes_projected == 150
    assert not stats.errors
    # 150 records would previously need 150 quote MERGE calls plus speaker/term calls.
    assert len(session.queries) < 20
    assert all(
        "rows" in (params or {})
        for query, params in session.queries
        if "ProjectionMetadata" not in query
    )
    assert sync_module._BATCH_SIZE == 100


def test_failed_quote_batch_is_not_counted_as_projected() -> None:
    class FailingQuotesSession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            if query.startswith("UNWIND $rows") and "MERGE (s:Source" in query:
                raise ConnectionError("Neo4j unavailable")
            return super().run(query, parameters, **kwargs)

    record = _make_sample_record("Q-20261123-0001", speaker="Andrii Kovalenko")
    session = FailingQuotesSession()
    stats = project_records_to_graph([record], session)
    assert stats.quotes_projected == 0
    assert stats.sources_projected == 0
    assert stats.articles_projected == 0
    assert stats.errors
    assert not any("MERGE (m:ProjectionMetadata" in query for query, _ in session.queries)


def test_wholly_failed_projection_skips_metadata_merge() -> None:
    class FailingAllSession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            raise ConnectionError("Neo4j unavailable")

    record = _make_sample_record("Q-20261123-0001", speaker="Andrii Kovalenko")
    session = FailingAllSession()
    stats = project_records_to_graph([record], session)
    assert stats.quotes_projected == 0
    assert stats.sources_projected == 0
    assert stats.articles_projected == 0
    assert stats.speakers_projected == 0
    assert stats.errors
    assert not any("MERGE (m:ProjectionMetadata" in query for query, _ in session.queries)


def test_init_schema_consumes_every_write_result() -> None:
    session = MockSession()
    init_schema(session)
    assert session.results
    assert all(result.consume_calls == 1 for result in session.results)


def test_schema_failing_result_is_not_silently_ignored() -> None:
    class Notification:
        severity = "ERROR"

    class Summary:
        notifications = (Notification(),)

    class BadSummarySession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run(query, parameters, **kwargs)
            result._summary = Summary()
            return result

    with pytest.raises(RuntimeError, match="Neo4j write failed"):
        init_schema(BadSummarySession())


def test_schema_uses_gql_status_objects_when_available() -> None:
    class Status:
        severity = "ERROR"

    class Summary:
        gql_status_objects = (Status(),)

    class BadSummarySession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run(query, parameters, **kwargs)
            result._summary = Summary()
            return result

    with pytest.raises(RuntimeError, match="Neo4j write failed"):
        init_schema(BadSummarySession())


def test_notifications_are_checked_when_gql_status_objects_is_empty() -> None:
    class Notification:
        severity = "ERROR"

    class Summary:
        gql_status_objects = ()
        notifications = (Notification(),)

    class BadSummarySession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run(query, parameters, **kwargs)
            result._summary = Summary()
            return result

    with pytest.raises(RuntimeError, match="Neo4j write failed"):
        init_schema(BadSummarySession())


def test_gql_status_enum_severity_is_detected() -> None:
    class Severity:
        value = "ERROR"

    class Status:
        severity = Severity()

    class Summary:
        gql_status_objects = (Status(),)

    class BadSummarySession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run(query, parameters, **kwargs)
            result._summary = Summary()
            return result

    with pytest.raises(RuntimeError, match="Neo4j write failed"):
        init_schema(BadSummarySession())


def test_projection_consumes_writes_and_reports_failing_result() -> None:
    class FailingConsumeSession(MockSession):
        def run(self, query, parameters=None, **kwargs):  # type: ignore[no-untyped-def]
            result = super().run(query, parameters, **kwargs)
            result._consume_error = ConnectionError("write failed on consume")
            return result

    session = FailingConsumeSession()
    stats = project_records_to_graph([_make_sample_record()], session)
    assert stats.quotes_projected == 0
    assert any("Error projecting batch" in error for error in stats.errors)
    # A wholly failed projection skips the metadata MERGE instead of claiming fresh sync.
    assert not any("Error writing sync metadata" in error for error in stats.errors)
    assert all(result.consume_calls == 1 for result in session.results)


def test_supersession_survives_when_older_quote_is_outside_sync_scope() -> None:
    session = MockSession()
    # Only the newer day is in scope; the older endpoint is never projected as a quote.
    newer = {
        "quote_id": "Q-20261123-0001",
        "source_id": "guardian",
        "article_url": "https://example.invalid/new",
        "publication_date": date(2026, 11, 23),
        "content_hash": "b" * 64,
        "notes": "supersedes: Q-20261120-0001",
    }
    stats = project_records_to_graph([newer], session)
    assert not stats.errors
    edge_query = next(query for query, _ in session.queries if "SUPERSEDES" in query)
    assert "MERGE (newer:Quote" in edge_query
    assert "MERGE (older:Quote" in edge_query
    assert "MATCH (newer:Quote" not in edge_query
    assert "MATCH (older:Quote" not in edge_query


def test_fixture_records_are_skipped_and_counted_explicitly() -> None:
    session = MockSession()
    record = _make_sample_record()

    stats = project_records_to_graph([record], session, allow_fixtures=False)

    assert stats.quotes_projected == 0
    assert stats.fixture_records_skipped == 1
    assert not any("MERGE (s:Source" in query for query, _ in session.queries)


def test_sync_metadata_is_scoped_and_legacy_singleton_is_removed() -> None:
    session = MockSession()
    record = _make_sample_record()

    project_records_to_graph(
        [record],
        session,
        allow_fixtures=True,
        topic_id="ukraine-war",
        provenance="live_feed",
        scope="db",
        report_date=date(2026, 11, 23),
        run_id="run-1",
    )

    metadata = next(
        (params for query, params in session.queries if "MERGE (m:ProjectionMetadata" in query),
        {},
    )
    assert metadata is not None
    assert metadata["key"] == "media_quotes:ukraine-war:live_feed:db:2026-11-23"
    assert metadata["run_id"] == "run-1"
    assert metadata["fixture_records_skipped"] == 0
    assert any("{key: 'media_quotes'}" in query for query, _ in session.queries)


def test_batches_use_managed_write_transactions() -> None:
    class RecordingSession(MockSession):
        def __init__(self) -> None:
            super().__init__()
            self.write_calls = 0

        def execute_write(self, transaction_function: Any) -> Any:
            self.write_calls += 1
            return transaction_function(self)

    session = RecordingSession()
    record = _make_sample_record()
    project_records_to_graph([record], session, allow_fixtures=True)

    assert session.write_calls >= 5
    assert len(session.queries) == session.write_calls


def test_speaker_timeline_prefers_exact_key_before_substring() -> None:
    exact = MockSession({"sp.speaker_key = $speaker_key": [{"quote_id": "Q-EXACT"}]})
    rows = fetch_speaker_timeline(exact, "Andrii Kovalenko")
    assert rows == [{"quote_id": "Q-EXACT"}]
    assert not any("CONTAINS toLower" in query for query, _ in exact.queries)

    fuzzy = MockSession({"toLower(sp.display_name) CONTAINS": [{"quote_id": "Q-FUZZY"}]})
    rows = fetch_speaker_timeline(fuzzy, "Kovalenko")
    assert rows == [{"quote_id": "Q-FUZZY"}]
    assert any("CONTAINS" in query for query, _ in fuzzy.queries)


def test_driver_uses_bounded_connection_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from media_quotes.graph import get_driver

    captured: dict[str, Any] = {}

    class FakeGraphDatabase:
        @staticmethod
        def driver(uri: str, **kwargs: Any) -> object:
            captured.update(kwargs)
            return object()

    monkeypatch.setattr("neo4j.GraphDatabase", FakeGraphDatabase)
    settings = Settings(
        _env_file=None,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("test-password"),
        neo4j_max_connection_pool_size=7,
        neo4j_connection_acquisition_timeout=12.5,
        neo4j_connection_timeout=3.5,
    )
    get_driver(settings)

    assert captured["max_connection_pool_size"] == 7
    assert captured["connection_acquisition_timeout"] == 12.5
    assert captured["connection_timeout"] == 3.5


def test_supersession_lineage_keeps_all_links_without_cartesian_product() -> None:
    row = {
        "quote_id": "Q-20261122-0001",
        "quote_text": "Middle quote",
        "publication_date": "2026-11-22",
        "is_obsolete": True,
        "superseded": [
            {"quote_id": "Q-20261120-0001", "quote_text": "Old A", "reason": "reason-a"},
            {"quote_id": "Q-20261120-0002", "quote_text": "Old B", "reason": "reason-b"},
        ],
        "superseded_by": [
            {"quote_id": "Q-20261124-0001", "quote_text": "New A", "reason": "reason-c"},
            {"quote_id": "Q-20261124-0002", "quote_text": "New B", "reason": "reason-d"},
        ],
    }
    session = MockSession({"canonical_quote_id: $quote_id": [row]})
    lineage = fetch_supersession_lineage(session, "Q-20261122-0001")
    assert len(lineage["superseded"]) == 2
    assert len(lineage["superseded_by"]) == 2
    assert {item["quote_id"] for item in lineage["superseded"]} == {
        "Q-20261120-0001",
        "Q-20261120-0002",
    }
    assert {item["quote_id"] for item in lineage["superseded_by"]} == {
        "Q-20261124-0001",
        "Q-20261124-0002",
    }
    assert len(session.results) == 1


def test_graph_analytical_queries() -> None:
    lineage_row = {
        "quote_id": "Q-20261123-0001",
        "quote_text": "Delivery will accelerate",
        "publication_date": "2026-11-23",
        "is_obsolete": False,
        "superseded": [
            {
                "quote_id": "Q-20261120-0001",
                "quote_text": "Talks are exploratory",
                "reason": "Contract signed",
            }
        ],
        "superseded_by": [],
    }
    speaker_rows = [
        {
            "speaker": "Andrii Kovalenko",
            "quote_id": "Q-20261123-0001",
            "quote_text": "Delivery will accelerate",
            "publication_date": "2026-11-23",
            "section_id": "war_intensity",
            "source_id": "guardian",
            "source_tier": 2,
            "country_region": "United Kingdom",
            "is_obsolete": False,
        }
    ]
    divergence_rows = [
        {
            "tier": 1,
            "country_region": "United Kingdom",
            "claim_only": False,
            "section_id": "war_intensity",
            "quote_count": 5,
            "sources": ["reuters", "bbc"],
        }
    ]
    subgraph_rows = [
        {
            "topic_id": "ukraine-war",
            "quote_id": "Q-20261123-0001",
            "quote_text": "Delivery will accelerate",
            "quote_text_en": "Delivery will accelerate",
            "quote_language": "en",
            "publication_date": "2026-11-23",
            "article_url": "https://example.com/art1",
            "source_id": "guardian",
            "tier": 2,
            "country_region": "United Kingdom",
            "claim_only": False,
            "section_id": "war_intensity",
            "speaker": "Andrii Kovalenko",
            "supersedes_quote_id": "Q-20261120-0001",
            "supersession_reason": "Contract signed",
        }
    ]

    session = MockSession(
        {
            "canonical_quote_id: $quote_id": [lineage_row],
            "sp.speaker_key = $speaker_key": speaker_rows,
            "count(q) AS quote_count": divergence_rows,
            "q.is_obsolete = false": subgraph_rows,
        }
    )

    lineage = fetch_supersession_lineage(session, "Q-20261123-0001")
    assert lineage["quote_id"] == "Q-20261123-0001"
    assert lineage["superseded_id"] == "Q-20261120-0001"

    timeline = fetch_speaker_timeline(session, "Andrii Kovalenko")
    assert len(timeline) == 1
    assert timeline[0]["speaker"] == "Andrii Kovalenko"

    divergence = fetch_cross_tier_divergence(session, topic_id="ukraine-war")
    assert len(divergence) == 1
    assert divergence[0]["tier"] == 1

    subgraph = fetch_graphrag_subgraph(session, topic_id="ukraine-war")
    assert len(subgraph) == 1
    assert subgraph[0]["speaker"] == "Andrii Kovalenko"


def test_build_graph_context_pack() -> None:
    subgraph_quotes = [
        {
            "topic_id": "ukraine-war",
            "quote_id": "Q-20261123-0001",
            "quote_text": "Delivery will accelerate",
            "quote_text_en": "Delivery will accelerate",
            "source_id": "guardian",
            "tier": 2,
            "country_region": "United Kingdom",
            "claim_only": False,
            "section_id": "war_intensity",
            "speaker": "Andrii Kovalenko",
            "supersedes_quote_id": "Q-20261120-0001",
            "supersession_reason": "Contract signed",
        }
    ]
    pack = build_graph_context_pack(subgraph_quotes, max_tokens=1000)
    assert pack["manifest"]["generator_version"] == "graph-context-pack-v1"
    assert pack["manifest"]["quote_count"] == 1
    assert pack["quotes"][0]["speaker"] == "Andrii Kovalenko"
    assert pack["quotes"][0]["supersedes"]["quote_id"] == "Q-20261120-0001"

    with pytest.raises(ValueError, match="max_tokens must be positive"):
        build_graph_context_pack(subgraph_quotes, max_tokens=0)


def test_graph_sync_uses_fixture_isolated_export(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys
) -> None:
    from media_quotes.cli.graph import _do_graph_sync

    mock_driver = MockDriver(MockSession({}))
    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: mock_driver)
    settings = Settings(_env_file=None, export_dir=tmp_path / "quotes")
    assert _do_graph_sync(settings, report_date=date(2026, 11, 19), topic_id="ukraine-war") == 1
    assert "fixtures" in capsys.readouterr().err


def test_graph_sync_forwards_include_fixtures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from unittest.mock import MagicMock

    from media_quotes.cli.graph import _do_graph_sync

    mock_driver = MockDriver(MockSession({}))
    engine = MagicMock()
    seen: dict[str, Any] = {}
    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: mock_driver)
    monkeypatch.setattr("media_quotes.cli.graph.create_db_engine", lambda _: engine)

    def fake_sync(_engine: object, _session: object, **kwargs: Any) -> GraphSyncStats:
        seen.update(kwargs)
        return GraphSyncStats()

    monkeypatch.setattr("media_quotes.cli.graph.sync_postgres_to_graph", fake_sync)
    settings = Settings(_env_file=None)
    assert _do_graph_sync(settings, from_db=True, include_fixtures=True) == 0
    assert seen["include_fixtures"] is True
    engine.dispose.assert_called_once()


def test_graph_status_reports_connectivity_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from media_quotes.cli.graph import _do_graph_status

    mock_driver = MockDriver(MockSession({}))
    mock_driver.connected = False
    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: mock_driver)

    assert _do_graph_status(Settings(_env_file=None)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "unreachable"
    assert report["error"] == "ConnectionError: Neo4j unreachable"


def test_graph_sync_forwards_generated_run_id_from_db(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from media_quotes.cli.graph import _do_graph_sync

    mock_driver = MockDriver(MockSession({}))
    engine = MagicMock()
    seen: dict[str, Any] = {}
    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: mock_driver)
    monkeypatch.setattr("media_quotes.cli.graph.create_db_engine", lambda _: engine)

    def fake_sync(_engine: object, _session: object, **kwargs: Any) -> GraphSyncStats:
        seen.update(kwargs)
        return GraphSyncStats()

    monkeypatch.setattr("media_quotes.cli.graph.sync_postgres_to_graph", fake_sync)
    assert _do_graph_sync(Settings(_env_file=None), from_db=True) == 0
    assert seen["run_id"].startswith("graph-cli-")
    engine.dispose.assert_called_once()


def test_graph_sync_jsonl_forwards_scope_and_reports_fixture_skips(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    from media_quotes.cli.graph import _do_graph_sync
    from media_quotes.processing.export import local_store_path

    report_date = date(2026, 11, 23)
    export_file = local_store_path(
        tmp_path / "exports", report_date, topic_id="ukraine-war", provenance="live_feed"
    )
    export_file.parent.mkdir(parents=True, exist_ok=True)
    export_file.write_text("", encoding="utf-8")

    seen: dict[str, Any] = {}

    def fake_project(records: object, session: object, **kwargs: Any) -> GraphSyncStats:
        seen.update(kwargs)
        return GraphSyncStats(fixture_records_skipped=2)

    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: MockDriver(MockSession({})))
    monkeypatch.setattr("media_quotes.cli.graph.project_records_to_graph", fake_project)

    settings = Settings(_env_file=None, export_dir=tmp_path / "exports")
    assert (
        _do_graph_sync(
            settings,
            report_date=report_date,
            topic_id="ukraine-war",
            provenance="live_feed",
            include_fixtures=True,
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["fixture_records_skipped"] == 2
    assert seen["allow_fixtures"] is True
    assert seen["topic_id"] == "ukraine-war"
    assert seen["provenance"] == "live_feed"
    assert seen["scope"] == "jsonl"
    assert seen["report_date"] == report_date
    assert seen["run_id"].startswith("graph-cli-")


def test_graph_sync_jsonl_requires_explicit_include_fixtures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from media_quotes.cli.graph import _do_graph_sync
    from media_quotes.processing.export import local_store_path

    report_date = date(2026, 11, 23)
    export_file = local_store_path(
        tmp_path / "exports", report_date, topic_id="ukraine-war", provenance="fixture"
    )
    export_file.parent.mkdir(parents=True, exist_ok=True)
    export_file.write_text("", encoding="utf-8")

    seen: dict[str, Any] = {}

    def fake_project(records: object, session: object, **kwargs: Any) -> GraphSyncStats:
        seen.update(kwargs)
        return GraphSyncStats()

    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: MockDriver(MockSession({})))
    monkeypatch.setattr("media_quotes.cli.graph.project_records_to_graph", fake_project)

    settings = Settings(_env_file=None, export_dir=tmp_path / "exports")
    assert _do_graph_sync(settings, report_date=report_date, topic_id="ukraine-war") == 0
    assert seen["allow_fixtures"] is False


def test_cli_graph_subcommands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    mock_session = MockSession(
        {
            "count(n) AS node_count": [{"node_count": 10}],
            "count(r) AS rel_count": [{"rel_count": 15}],
            "SUPERSEDES": [{"quote_id": "Q-1", "quote_text": "T", "is_obsolete": False}],
            "sp.speaker_key": [{"speaker": "S1", "quote_id": "Q-1"}],
            "count(q) AS quote_count": [{"tier": 1, "quote_count": 3}],
            "q.is_obsolete = false": [{"quote_id": "Q-1", "quote_text": "Active"}],
        }
    )
    mock_driver = MockDriver(mock_session)
    monkeypatch.setattr("media_quotes.cli.graph.get_driver", lambda _: mock_driver)

    settings = Settings(
        _env_file=None,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pass123"),
        export_dir=tmp_path / "quotes",
        audit_dir=tmp_path / "audit",
    )
    monkeypatch.setattr("media_quotes.cli.app.get_settings", lambda: settings)

    assert cli.main(["graph", "init"]) == 0
    assert cli.main(["graph", "status"]) == 0
    assert cli.main(["graph", "lineage", "--quote-id", "Q-1"]) == 0
    assert cli.main(["graph", "speaker", "--name", "S1"]) == 0
    assert cli.main(["graph", "divergence"]) == 0
    assert cli.main(["graph", "context", "--max-tokens", "2000"]) == 0


def test_dashboard_graph_projection_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. When sync_to_neo4j is False
    disabled_settings = Settings(_env_file=None, sync_to_neo4j=False)
    res_disabled = graph_projection_summary(disabled_settings)
    assert res_disabled["status"] == "disabled"

    # 2. When sync_to_neo4j is True and connected
    mock_session = MockSession(
        {
            "count(n) AS node_count": [{"node_count": 42}],
            "count(r) AS rel_count": [{"rel_count": 84}],
            "ProjectionMetadata": [
                {
                    "last_synced_at": "2026-11-24T09:00:00+00:00",
                    "quotes_projected": 40,
                    "error_count": 0,
                }
            ],
        }
    )
    mock_driver = MockDriver(mock_session)
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _: mock_driver)

    enabled_settings = Settings(
        _env_file=None,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("pass123"),
    )
    res_enabled = graph_projection_summary(enabled_settings)
    assert res_enabled["status"] == "connected"
    assert res_enabled["node_count"] == 42
    assert res_enabled["relationship_count"] == 84
    assert res_enabled["last_synced_at"] == "2026-11-24T09:00:00+00:00"
    assert res_enabled["quotes_projected"] == 40
