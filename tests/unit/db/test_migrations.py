"""Consolidated schema contract: one idempotent SQL file, no migration chain."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy.dialects import postgresql

from media_quotes import bootstrap
from media_quotes.db.tables import articles_table, metadata

ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS = ROOT / "migrations"
SCHEMA = MIGRATIONS / "schema.sql"


def _sql() -> str:
    return SCHEMA.read_text(encoding="utf-8")


def test_migrations_folder_has_only_the_schema_file() -> None:
    assert sorted(path.name for path in MIGRATIONS.iterdir() if path.is_file()) == ["schema.sql"]


def test_schema_sql_and_sqlalchemy_tables_match() -> None:
    declared = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", _sql()))
    assert declared == set(metadata.tables), declared ^ set(metadata.tables)


def test_schema_declares_final_constraints_once() -> None:
    sql = _sql()
    assert sql.count("digests_topic_date_unique") == 1
    assert "UNIQUE (topic_id, digest_date, provenance)" in sql
    assert "tier <> 4 OR claim_only" not in sql
    assert "sources_tier_range CHECK (tier BETWEEN 1 AND 5)" in sql
    assert "availability_status IN ('live','partial_body','accessible_no_quotes'," in sql
    assert sql.count("provenance IN ('live_feed','manual_sample','fixture')") == 6
    assert "WHERE provenance = 'live_bing'" in sql
    assert "digests_digest_date_key" not in sql


def test_schema_dedupes_live_digests_before_retagging_provenance() -> None:
    sql = _sql()
    delete = sql.index("DELETE FROM digests AS b")
    update = sql.index("UPDATE digests SET provenance = 'live_feed' WHERE")
    assert delete < update
    assert "USING digests AS f" in sql
    assert "b.topic_id = f.topic_id" in sql
    assert "b.digest_date = f.digest_date" in sql


def test_schema_converts_audit_events_partitioning_idempotently() -> None:
    sql = _sql()
    assert "DO $schema$" in sql
    assert "pg_partitioned_table" in sql
    assert "IF NOT is_partitioned THEN" in sql
    assert "PARTITION BY RANGE (created_at)" in sql
    assert "audit_events_default PARTITION OF audit_events DEFAULT" in sql
    assert "DROP TABLE audit_events_legacy" in sql


def test_schema_provisions_future_partitions_without_losing_default_rows() -> None:
    sql = _sql()
    assert "CREATE OR REPLACE FUNCTION provision_audit_partitions" in sql
    assert "pg_advisory_xact_lock" in sql
    assert "FROM audit_events_default" in sql
    assert "ATTACH PARTITION %I" in sql
    assert "generate_series" in sql
    assert "SELECT provision_audit_partitions(1)" in sql
    start = sql.index("CREATE OR REPLACE FUNCTION provision_audit_partitions")
    insert = sql.index("INSERT INTO %I", start)
    attach = sql.index("ATTACH PARTITION %I", start)
    assert insert < attach


def test_speaker_backfill_only_runs_when_column_is_first_added() -> None:
    sql = _sql()
    assert "DO $speaker_resolved$" in sql
    assert "information_schema.columns" in sql
    assert "ALTER TABLE quotes ADD COLUMN speaker_resolved" in sql
    assert sql.count("UPDATE quotes SET speaker_resolved = true") == 1


def test_missing_nullable_timestamp_does_not_get_an_invalid_empty_default(
    monkeypatch,
) -> None:
    inspector = MagicMock()
    inspector.get_table_names.return_value = ["articles"]
    inspector.get_columns.return_value = []
    monkeypatch.setattr(bootstrap, "inspect", lambda _connection: inspector)
    monkeypatch.setattr(
        bootstrap,
        "metadata",
        SimpleNamespace(tables={"articles": articles_table}),
    )
    connection = MagicMock()
    connection.dialect = postgresql.dialect()

    bootstrap._add_missing_columns(connection)

    statements = [call.args[0] for call in connection.exec_driver_sql.call_args_list]
    created_at = next(sql for sql in statements if "created_at" in sql)
    assert "DEFAULT" not in created_at


def test_schema_allows_quarantined_quotes_and_upgrades_existing_constraint() -> None:
    sql = _sql()
    assert "'unverified','verified','rejected','quarantined'" in sql
    assert "DROP CONSTRAINT IF EXISTS quotes_verification_status_check" in sql
    assert "ADD CONSTRAINT quotes_verification_status_check" in sql


def test_schema_has_no_revision_or_alembic_markers() -> None:
    sql = _sql()
    assert "alembic" not in sql.lower()
    assert not re.search(r"^\s*revision\s*=", sql, re.MULTILINE)
