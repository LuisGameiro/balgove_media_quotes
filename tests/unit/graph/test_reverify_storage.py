"""Graph-side storage behavior for `mq maintenance reverify --execute`."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

from media_quotes.graph.sync import delete_quote_ids_from_graph

_EXACT_CYPHER = "MATCH (q:Quote) WHERE q.canonical_quote_id IN $quote_ids DETACH DELETE q"


class _RecordingTransaction:
    def __init__(self, calls: list[tuple[str, Mapping[str, Any] | None]]) -> None:
        self.calls = calls

    def run(self, query: str, parameters: Mapping[str, Any] | None = None, **kwargs: Any) -> object:
        self.calls.append((query, parameters))
        return SimpleNamespace(consume=lambda: SimpleNamespace())


class _RecordingSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Mapping[str, Any] | None]] = []
        self.write_count = 0

    def run(self, query: str, parameters: Mapping[str, Any] | None = None, **kwargs: Any) -> object:
        self.calls.append((query, parameters))
        return SimpleNamespace(consume=lambda: SimpleNamespace())

    def execute_write(self, transaction_function: Any) -> Any:
        self.write_count += 1
        return transaction_function(_RecordingTransaction(self.calls))

    def close(self) -> None:
        pass


def test_delete_quote_ids_dedupes_and_uses_exact_cypher() -> None:
    session = _RecordingSession()
    ids = ["Q-20261123-0001", "Q-20261123-0002", "Q-20261123-0001", "", "Q-20261123-0002"]

    deleted = delete_quote_ids_from_graph(session, ids)  # type: ignore[arg-type]

    assert deleted == 2
    assert session.write_count == 1
    assert session.calls == [
        (
            _EXACT_CYPHER,
            {"quote_ids": ["Q-20261123-0001", "Q-20261123-0002"]},
        )
    ]


def test_delete_quote_ids_empty_noop_does_not_open_transaction() -> None:
    session = _RecordingSession()

    assert delete_quote_ids_from_graph(session, []) == 0  # type: ignore[arg-type]
    assert delete_quote_ids_from_graph(session, ["", ""]) == 0  # type: ignore[arg-type]
    assert session.write_count == 0
    assert session.calls == []


def test_delete_quote_ids_returns_requested_count() -> None:
    session = _RecordingSession()

    assert delete_quote_ids_from_graph(session, ["Q-20261123-0001"]) == 1  # type: ignore[arg-type]
    assert session.calls[0][1] == {"quote_ids": ["Q-20261123-0001"]}
