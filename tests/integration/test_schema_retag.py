"""Real-Postgres opt-in coverage for retiring legacy digest provenance."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

from media_quotes import bootstrap

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "mq_schema_retag_test"


@pytest.mark.integration
def test_bootstrap_dedupes_live_digests_before_retagging() -> None:
    """Needs a real Postgres: set MQ_TEST_DATABASE_URL to run this test."""
    url = os.environ.get("MQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set MQ_TEST_DATABASE_URL to run the Postgres schema test")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def _scratch_schema(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET search_path TO {SCHEMA}")
        cursor.close()

    try:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
        schema_sql = ROOT / "migrations" / "schema.sql"
        bootstrap.initialize_database(engine, schema_sql)
        with engine.begin() as conn:
            # Reproduce a legacy database that still allows live_bing provenance.
            conn.execute(text("ALTER TABLE digests DROP CONSTRAINT digests_provenance_check"))
            conn.execute(
                text(
                    "INSERT INTO digests "
                    "(digest_date, window_start, window_end, md_path, topic_id, provenance) "
                    "VALUES "
                    "(DATE '2026-11-19', DATE '2026-11-19', DATE '2026-11-19', "
                    "'bing.md', 'ukraine-war', 'live_bing'), "
                    "(DATE '2026-11-19', DATE '2026-11-19', DATE '2026-11-19', "
                    "'feed.md', 'ukraine-war', 'live_feed')"
                )
            )
        # Default bootstrap must fail closed: live_bing rows violate the tightened check.
        with pytest.raises(IntegrityError):
            bootstrap.initialize_database(engine, schema_sql)

        # Only an explicit opt-in performs the destructive retag/dedupe.
        bootstrap.initialize_database(engine, schema_sql, allow_legacy_retag=True)
        bootstrap.initialize_database(engine, schema_sql)  # re-running is safe

        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT md_path, provenance FROM digests ORDER BY md_path")
            ).all()
            partitions = conn.execute(
                text(
                    "SELECT count(*) FROM pg_inherits "
                    "WHERE inhparent = 'mq_schema_retag_test.audit_events'::regclass"
                )
            ).scalar_one()
        assert [(row[0], row[1]) for row in rows] == [("feed.md", "live_feed")]
        assert partitions >= 1
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        engine.dispose()
