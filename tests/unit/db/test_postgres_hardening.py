"""Correctness checks for partition lifecycle, measurements, and eval updates."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import ProgrammingError

from media_quotes.db import repository as repo


def test_record_eval_run_updates_existing_date_instead_of_ignoring_it() -> None:
    session = MagicMock()
    repo.record_eval_run(
        session,
        gold_set_version="synthetic-v1",
        report_date=date(2026, 11, 28),
        metrics={"pass": False},
        thresholds={"recall": 0.9},
        passed=False,
        commit=False,
    )

    statement = session.execute.call_args.args[0]
    compiled = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (eval_id) DO UPDATE" in compiled
    assert "created_at" in compiled


def test_partition_calls_use_the_active_schema() -> None:
    session = MagicMock()
    session.bind.dialect.name = "postgresql"

    repo.provision_audit_partitions(session, months_ahead=2)
    statement = session.execute.call_args.args[0]
    assert str(statement) == "SELECT provision_audit_partitions(:months_ahead)"

    session.reset_mock()
    repo.append_audit_events(
        session,
        [{"trace_id": "active-schema", "step": "test", "status": "ok"}],
        commit=False,
    )
    # Bootstrap provisions partitions; an append must not re-run DDL under the write lock.
    statements = [str(call.args[0]) for call in session.execute.call_args_list]
    assert not any("provision_audit_partitions" in sql for sql in statements)
    assert any(sql.startswith("INSERT INTO audit_events") for sql in statements)


def test_audit_partition_months_reads_only_physical_monthly_partitions() -> None:
    session = MagicMock()
    session.execute.return_value.scalars.return_value = [
        "audit_events_2026_10",
        "audit_events_2026_11",
        "audit_events_default",
        "unrelated_table",
    ]

    assert repo.audit_partition_months(session) == [date(2026, 10, 1), date(2026, 11, 1)]


def test_audit_default_partition_summary_exposes_unpartitioned_rows() -> None:
    session = MagicMock()
    session.execute.return_value.mappings.return_value.one.return_value = {
        "rows": 3,
        "months": [date(2026, 12, 1)],
    }

    assert repo.audit_default_partition_summary(session) == {
        "rows": 3,
        "months": [date(2026, 12, 1)],
    }


def test_audit_partition_health_combines_catalog_and_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(repo, "audit_partition_months", lambda _s: [date(2026, 11, 1)])
    monkeypatch.setattr(
        repo,
        "audit_default_partition_summary",
        lambda _s: {"rows": 0, "months": []},
    )

    assert repo.audit_partition_health(MagicMock()) == {
        "partition_months": [date(2026, 11, 1)],
        "default_partition_rows": 0,
        "default_partition_months": [],
    }


def test_measure_longest_transaction_seconds() -> None:
    session = MagicMock()
    session.execute.return_value.scalar_one.return_value = 12.5
    assert repo.measure_longest_transaction_seconds(session) == 12.5


def test_measure_index_bloat_ratio_returns_measured_value() -> None:
    session = MagicMock()
    session.begin_nested.return_value = nullcontext()
    session.execute.return_value.one.return_value = (0.42, 1)
    assert repo.measure_index_bloat_ratio(session) == 0.42


def test_measure_index_bloat_ratio_is_unknown_without_large_indexes() -> None:
    session = MagicMock()
    session.begin_nested.return_value = nullcontext()
    session.execute.return_value.one.return_value = (None, 0)
    assert repo.measure_index_bloat_ratio(session) is None


def test_measure_index_bloat_ratio_fails_closed_without_extension() -> None:
    session = MagicMock()
    session.begin_nested.return_value = nullcontext()
    session.execute.side_effect = ProgrammingError("SELECT", {}, Exception("undefined_function"))
    assert repo.measure_index_bloat_ratio(session) is None


def test_measure_index_bloat_prefilters_before_pgstatindex() -> None:
    session = MagicMock()
    session.begin_nested.return_value = nullcontext()
    session.execute.return_value.one.return_value = (None, 0)
    repo.measure_index_bloat_ratio(session)
    sql = session.execute.call_args.args[0].text
    assert sql.index("relpages >= 10") < sql.index("pgstatindex(")
    assert "CROSS JOIN LATERAL" in sql
    assert "s.leaf_pages >= 10" in sql
