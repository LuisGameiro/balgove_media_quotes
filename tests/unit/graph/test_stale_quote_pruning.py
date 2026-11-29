"""Postgres is authoritative: graph sync must detach-delete quotes it no longer publishes."""

from __future__ import annotations

from datetime import date
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from media_quotes.graph import sync
from media_quotes.graph.protocol import GraphSyncStats


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def __iter__(self) -> Any:
        return iter(self._rows)

    def mappings(self) -> _Rows:
        return self

    def yield_per(self, _count: int) -> _Rows:
        return self


class _Connection:
    def __init__(self, live_ids: list[str]) -> None:
        self.live_ids = live_ids

    def execute(self, statement: Any, params: Any = None) -> _Rows:
        if "SELECT quote_id FROM" in str(statement):
            return _Rows([(quote_id,) for quote_id in self.live_ids])
        return _Rows([])

    def execution_options(self, **_kwargs: Any) -> _Connection:
        return self

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None


class _Engine:
    def __init__(self, live_ids: list[str]) -> None:
        self.live_ids = live_ids

    def connect(self) -> _Connection:
        return _Connection(self.live_ids)


class _Transaction:
    def __init__(self, session: _Session) -> None:
        self.session = session

    def run(self, query: str, parameters: Any = None, **_kwargs: Any) -> MagicMock:
        self.session.deleted.extend((parameters or {}).get("quote_ids", []))
        result = MagicMock()
        result.consume.return_value = {}
        return result


class _Session:
    def __init__(self, graph_ids: list[str], *, fail_scan: bool = False) -> None:
        self.graph_ids = graph_ids
        self.fail_scan = fail_scan
        self.deleted: list[str] = []

    def run(self, query: str, parameters: Any = None, **_kwargs: Any) -> MagicMock:
        result = MagicMock()
        if self.fail_scan:
            result.data.side_effect = RuntimeError("bolt down")
        else:
            result.data.return_value = [{"quote_id": quote_id} for quote_id in self.graph_ids]
        return result

    def execute_write(self, transaction_function: Any) -> Any:
        return transaction_function(_Transaction(self))

    def close(self) -> None:
        return None


def test_sync_deletes_quotes_that_postgres_no_longer_publishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    projected: list[Any] = []
    monkeypatch.setattr(
        sync,
        "project_records_to_graph",
        lambda records, session, **_kwargs: projected.extend(records) or GraphSyncStats(),
    )
    session = _Session(
        ["Q-20261128-0001", "Q-20261128-0002", "Q-20261128-0003"],
    )
    engine = _Engine(["Q-20261128-0001"])

    sync.sync_postgres_to_graph(
        cast(Any, engine),
        cast(Any, session),
        topic_id="ukraine-war",
        report_date=date(2026, 11, 28),
    )

    assert session.deleted == ["Q-20261128-0002", "Q-20261128-0003"]
    assert projected == []


def test_sync_fails_closed_when_the_stale_quote_scan_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(
        sync,
        "project_records_to_graph",
        lambda records, session, **_kwargs: calls.append(records) or GraphSyncStats(),
    )
    session = _Session([], fail_scan=True)

    with pytest.raises(RuntimeError, match="stale-quote scan failed"):
        sync.sync_postgres_to_graph(cast(Any, _Engine([])), cast(Any, session))

    assert calls == []
    assert session.deleted == []
