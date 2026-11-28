"""Real-Postgres checks for the hardening changes; opt in with MQ_TEST_DATABASE_URL."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from media_quotes.db.engine import create_db_engine_from_url, make_session_factory
from media_quotes.db.repository import (
    persist_articles_and_quotes,
    record_eval_run,
    sync_gold_set_labels,
)
from media_quotes.db.tables import eval_runs_table
from media_quotes.governance.gold_set import GoldArticle, GoldSet
from media_quotes.processing.export import quote_record

pytestmark = pytest.mark.integration


def _engine():
    url = os.environ.get("MQ_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set MQ_TEST_DATABASE_URL to run the Postgres hardening tests")
    return create_db_engine_from_url(url, statement_timeout_ms=0)


def test_partition_provisioning_is_idempotent_and_catalogs_future_months() -> None:
    engine = _engine()
    try:
        with engine.begin() as connection:
            connection.execute(text("SELECT public.provision_audit_partitions(2)"))
            connection.execute(text("SELECT public.provision_audit_partitions(2)"))
            rows = connection.execute(
                text(
                    "SELECT c.relname FROM pg_inherits h "
                    "JOIN pg_class c ON c.oid = h.inhrelid "
                    "WHERE h.inhparent = 'public.audit_events'::regclass"
                )
            ).scalars()
            names = set(rows)
        today = datetime.now(UTC).date()
        current = f"audit_events_{today:%Y_%m}"
        next_month = date(
            today.year + (1 if today.month == 12 else 0),
            1 if today.month == 12 else today.month + 1,
            1,
        )
        assert current in names
        assert f"audit_events_{next_month:%Y_%m}" in names
        assert "audit_events_default" in names
    finally:
        engine.dispose()


def test_partition_provisioning_moves_matching_rows_out_of_default() -> None:
    engine = _engine()
    token = uuid4().hex
    connection = engine.connect()
    transaction = connection.begin()
    try:
        connection.execute(
            text(
                "INSERT INTO public.audit_events_default "
                "(trace_id, step, status, details, created_at) "
                "VALUES (:trace_id, 'hardening_test', 'ok', '{}'::jsonb, "
                "TIMESTAMPTZ '2099-01-15 00:00:00+00')"
            ),
            {"trace_id": token},
        )
        connection.execute(text("SELECT public.provision_audit_partitions(0)"))
        moved = connection.execute(
            text("SELECT count(*) FROM public.audit_events_2099_01 WHERE trace_id = :trace_id"),
            {"trace_id": token},
        ).scalar_one()
        remaining = connection.execute(
            text("SELECT count(*) FROM public.audit_events_default WHERE trace_id = :trace_id"),
            {"trace_id": token},
        ).scalar_one()
        assert moved == 1
        assert remaining == 0
    finally:
        transaction.rollback()
        connection.close()
        engine.dispose()


def test_eval_rerun_updates_the_same_date_and_clears_failure() -> None:
    engine = _engine()
    session = make_session_factory(engine)()
    version = f"hardening-{uuid4()}"
    try:
        eval_id = record_eval_run(
            session,
            gold_set_version=version,
            report_date=date(2026, 11, 28),
            metrics={"article_recall": 0.0},
            thresholds={"article_recall": 0.9},
            passed=False,
            commit=False,
        )
        rerun_id = record_eval_run(
            session,
            gold_set_version=version,
            report_date=date(2026, 11, 28),
            metrics={"article_recall": 1.0},
            thresholds={"article_recall": 0.9},
            passed=True,
            commit=False,
        )
        row = (
            session.execute(select(eval_runs_table).where(eval_runs_table.c.eval_id == eval_id))
            .mappings()
            .one()
        )
        assert rerun_id == eval_id
        assert row["passed"] is True
        assert row["metrics"]["article_recall"] == 1.0
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def test_gold_label_insert_count_is_zero_on_idempotent_replay() -> None:
    engine = _engine()
    session = make_session_factory(engine)()
    gold = GoldSet(
        version=f"hardening-{uuid4()}",
        articles=[
            GoldArticle(
                article_ref="blob://hardening/a",
                source_id="bbc",
                publication_date="2026-11-28",
                relevant=True,
            ),
            GoldArticle(
                article_ref="blob://hardening/b",
                source_id="bbc",
                publication_date="2026-11-28",
                relevant=False,
            ),
        ],
        negative_candidates=[],
    )
    try:
        assert sync_gold_set_labels(session, gold, commit=False) == 2
        assert sync_gold_set_labels(session, gold, commit=False) == 0
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def test_quote_insert_count_is_zero_on_idempotent_replay() -> None:
    engine = _engine()
    session = make_session_factory(engine)()
    token = uuid4().hex
    text_value = "A verified quote used only by the Postgres hardening test."
    record = quote_record(
        quote_id=f"Q-20261128-{int(token[:8], 16) % 10000:04d}",
        quote_text_original=text_value,
        source_id="bbc",
        source_name="BBC News",
        source_tier=1,
        source_country_region="UK",
        source_type="publicly funded",
        rights_status="license_held",
        access_mode="licensed_database",
        discovery_method="rss",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date="2026-11-28",
        article_name="Postgres hardening test",
        article_url=f"https://example.invalid/hardening/{token}",
        extraction_date="2026-11-28T00:00:00Z",
        section_id="other",
        is_obsolete=False,
        content_hash=token.ljust(64, "0")[:64],
        verification={
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "nfc_exact_span_v1",
            "verified_at": "2026-11-28T00:00:00Z",
        },
        provenance="live_feed",
    )
    offsets = {
        record.quote_id: {
            "char_start": 0,
            "char_end": len(text_value),
            "content_hash": record.content_hash,
            "extracted_text": text_value,
            "raw_blob_ref": f"blob://hardening/{token}",
        }
    }
    try:
        assert persist_articles_and_quotes(session, [record], offsets, commit=False) == (1, 1)
        assert persist_articles_and_quotes(session, [record], offsets, commit=False) == (0, 0)
    finally:
        session.rollback()
        session.close()
        engine.dispose()
