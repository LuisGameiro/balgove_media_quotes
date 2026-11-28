"""Database engine and session factory (schema setup lives in bootstrap)."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings


def create_db_engine_from_url(
    url: str,
    *,
    connect_timeout: int = 10,
    statement_timeout_ms: int = 0,
    pool_size: int = 5,
    max_overflow: int = 10,
) -> Engine:
    if url.startswith(("postgresql", "postgres")):
        connect_args: dict[str, object] = {"connect_timeout": connect_timeout}
        if statement_timeout_ms > 0:
            connect_args["options"] = f"-c statement_timeout={statement_timeout_ms}"
        return create_engine(
            url,
            pool_pre_ping=True,
            future=True,
            connect_args=connect_args,
            pool_size=pool_size,
            max_overflow=max_overflow,
        )
    return create_engine(url, pool_pre_ping=True, future=True)


def create_db_engine(settings: Settings, *, statement_timeout_ms: int | None = None) -> Engine:
    return create_db_engine_from_url(
        settings.database_url_value,
        connect_timeout=settings.postgres_connect_timeout,
        statement_timeout_ms=(
            settings.postgres_statement_timeout_ms
            if statement_timeout_ms is None
            else statement_timeout_ms
        ),
        pool_size=settings.postgres_pool_size,
        max_overflow=settings.postgres_pool_max_overflow,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(
    target: Engine | sessionmaker[Session] | Callable[[], Session],
) -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of database operations (Unit of Work)."""
    factory: Callable[[], Session] = (
        make_session_factory(target) if isinstance(target, Engine) else target
    )
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
