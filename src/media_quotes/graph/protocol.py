"""Protocols and dataclasses for graph database sessions and drivers.

Enables pure offline testing with deterministic mock sessions while adhering to
the Neo4j session/driver semantics.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class GraphSyncStats:
    """Summary of elements updated or projected during a graph sync."""

    quotes_projected: int = 0
    sources_projected: int = 0
    articles_projected: int = 0
    speakers_projected: int = 0
    fixture_records_skipped: int = 0
    errors: list[str] = field(default_factory=list)


class GraphRecordProtocol(Protocol):
    """Protocol representing a single Cypher query result row."""

    def data(self) -> dict[str, Any]:
        """Convert row to a standard python dictionary."""
        ...

    def get(self, key: str, default: Any = None) -> Any: ...


class GraphResultProtocol(Protocol):
    """Protocol representing the cursor/iterable returned by Cypher execution."""

    def __iter__(self) -> Any: ...

    def data(self) -> list[dict[str, Any]]: ...

    def consume(self) -> Any: ...


def consume_write(result: GraphResultProtocol) -> None:
    """Force a lazy Neo4j write to complete and raise on a server-reported failure."""
    summary = result.consume()
    if summary is None:
        raise RuntimeError("Neo4j write returned no summary")
    status_objects = list(getattr(summary, "gql_status_objects", None) or ())
    if not status_objects:
        # Older drivers expose only `notifications`, which mirrors gql_status_objects on v6.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            status_objects = list(getattr(summary, "notifications", ()) or ())
    for status_object in status_objects:
        severity = getattr(status_object, "severity", "")
        # Neo4j 6 exposes severity as an enum-like value; earlier drivers use a string.
        severity = getattr(severity, "value", severity)
        if str(severity).upper() == "ERROR":
            raise RuntimeError(f"Neo4j write failed: {status_object}")


class GraphWriteTransactionProtocol(Protocol):
    """Protocol for a managed Neo4j write transaction."""

    def run(
        self, query: str, parameters: Mapping[str, Any] | None = None, **kwargs: Any
    ) -> GraphResultProtocol: ...


class GraphSessionProtocol(Protocol):
    """Protocol for a Neo4j session."""

    def run(
        self, query: str, parameters: Mapping[str, Any] | None = None, **kwargs: Any
    ) -> GraphResultProtocol: ...

    def execute_write(
        self, transaction_function: Callable[[GraphWriteTransactionProtocol], Any]
    ) -> Any: ...

    def close(self) -> None: ...


class GraphDriverProtocol(Protocol):
    """Protocol for a Neo4j driver."""

    def session(self, **kwargs: Any) -> GraphSessionProtocol: ...

    def close(self) -> None: ...

    def verify_connectivity(self) -> None: ...
