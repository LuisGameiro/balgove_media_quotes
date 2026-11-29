"""Connection management for Neo4j graph driver and sessions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from ..config import Settings
from .protocol import GraphDriverProtocol, GraphSessionProtocol

# Graph is an optional extra; only a real driver can raise Neo4jError when it is installed.
try:
    from neo4j.exceptions import Neo4jError as _Neo4jError

    _CONNECTIVITY_ERRORS: tuple[type[BaseException], ...] = (_Neo4jError, OSError)
except ImportError:  # pragma: no cover - graph extra not installed
    _CONNECTIVITY_ERRORS = (OSError,)


def get_driver(settings: Settings) -> GraphDriverProtocol:
    """Instantiate a Neo4j driver using the configured settings.

    Raises RuntimeError if the 'neo4j' package is not installed.
    """
    try:
        from neo4j import GraphDatabase
    except ImportError as err:
        raise RuntimeError(
            "The 'neo4j' library is required for graph projection features. "
            "Install with 'uv sync --extra graph'."
        ) from err

    driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password_value),
        max_connection_pool_size=settings.neo4j_max_connection_pool_size,
        connection_acquisition_timeout=settings.neo4j_connection_acquisition_timeout,
        connection_timeout=settings.neo4j_connection_timeout,
    )
    return cast(GraphDriverProtocol, driver)


def graph_connectivity_error(driver: GraphDriverProtocol) -> str | None:
    """Return a redacted connectivity failure detail, or None when connected."""
    try:
        driver.verify_connectivity()
        return None
    except _CONNECTIVITY_ERRORS as exc:
        return f"{type(exc).__name__}: {exc}"


def check_graph_connectivity(driver: GraphDriverProtocol) -> bool:
    """Verify that the driver can connect to the Neo4j cluster/instance."""
    return graph_connectivity_error(driver) is None


@contextmanager
def graph_session(
    driver: GraphDriverProtocol, database: str = "neo4j"
) -> Iterator[GraphSessionProtocol]:
    """Context manager yielding a GraphSessionProtocol."""
    session = driver.session(database=database)
    try:
        yield session
    finally:
        session.close()
