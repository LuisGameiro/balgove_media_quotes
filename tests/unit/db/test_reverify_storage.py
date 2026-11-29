"""Storage behavior for `mq maintenance reverify --execute` on Postgres."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from conftest import settings_for
from media_quotes.db import repository as repo
from media_quotes.models import ExportQuoteRecord, VerificationRecord

RUN_ID = "reverify-2026-11-28"


class _RecordingSession:
    """Minimal Session stand-in that records SQLAlchemy statements and commits."""

    def __init__(self) -> None:
        self.statements: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.error: Exception | None = None

    def execute(self, statement: Any, params: Any = None) -> MagicMock:
        self.statements.append(statement)
        if self.error is not None:
            raise self.error
        return MagicMock()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def env(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    session = _RecordingSession()
    create = MagicMock(return_value=lambda: session)
    started: list[dict[str, Any]] = []
    audited: list[tuple[list[dict[str, Any]], dict[str, Any]]] = []
    finished: list[dict[str, Any]] = []

    @contextmanager
    def fake_context(_settings: Any) -> Any:
        yield session

    @contextmanager
    def no_lock(*_args: Any, **_kwargs: Any) -> Any:
        yield

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_context)
    monkeypatch.setattr("media_quotes.db.locking.advisory_lock", no_lock)
    monkeypatch.setattr(repo, "start_pipeline_run", lambda _s, **kw: started.append(kw))
    monkeypatch.setattr(
        repo, "append_audit_events", lambda _s, events, **kw: audited.append((events, kw))
    )
    monkeypatch.setattr(repo, "finish_pipeline_run", lambda _s, **kw: finished.append(kw))
    return SimpleNamespace(
        session=session,
        create=create,
        started=started,
        audited=audited,
        finished=finished,
        settings=settings_for(tmp_path, persist_to_postgres=True),
    )


def _record(quote_id: str, speaker: str, *, resolved: bool = True) -> ExportQuoteRecord:
    return ExportQuoteRecord(
        quote_id=quote_id,
        quote_text_original="Air defence deliveries will accelerate this winter.",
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
        article_url="https://www.theguardian.com/world/2026/nov/23/ukraine-air-defence",
        extraction_date=datetime(2026, 11, 23, 10, 0, 0),
        section_id="war_intensity",
        is_obsolete=False,
        content_hash="a" * 64,
        speaker=speaker,
        speaker_resolved=resolved,
        verification=VerificationRecord(
            verbatim_match=True,
            metadata_verified=True,
            method="reverify_v1",
            verified_at=datetime(2026, 11, 23, 10, 5, 0),
        ),
    )


def _compiled(session: _RecordingSession, index: int = 0) -> tuple[str, dict[str, Any]]:
    compiled = session.statements[index].compile(dialect=postgresql.dialect())
    return str(compiled), dict(compiled.params)


def _assert_immutable_columns_absent(sql: str) -> None:
    for column in (
        "quote_text_raw",
        "quote_text_normalised",
        "char_start",
        "char_end",
        "content_hash",
        "provenance",
        "article_id",
        "quote_metadata",
    ):
        assert column not in sql
    assert "%(quote_id" not in sql


def test_noop_paths_do_not_open_a_transaction(env: SimpleNamespace, tmp_path: Any) -> None:
    disabled = settings_for(tmp_path, persist_to_postgres=False)
    repo.apply_reverification_to_postgres(
        disabled,
        repaired=[_record("Q-20261123-0001", "A")],
        quarantined={"Q-20261123-0002": "reason"},
        run_id=RUN_ID,
    )
    repo.apply_reverification_to_postgres(env.settings, repaired=[], quarantined={}, run_id=RUN_ID)
    env.create.assert_not_called()
    assert env.session.statements == []
    assert env.session.commits == 0


def test_repaired_restores_verified_status_and_mutable_attribution(env: SimpleNamespace) -> None:
    record = _record("Q-20261123-0001", "New Speaker")
    repo.apply_reverification_to_postgres(
        env.settings, repaired=[record], quarantined={}, run_id=RUN_ID
    )

    assert len(env.session.statements) == 1
    sql, params = _compiled(env.session)
    assert "UPDATE quotes" in sql
    assert "canonical_quote_id" in sql
    _assert_immutable_columns_absent(sql)
    assert params["speaker"] == "New Speaker"
    assert params["speaker_resolved"] is True
    assert params["verification_status"] == "verified"
    assert params["verification_details"] == record.verification.model_dump(mode="json")
    assert record.quote_id in params.values()


def test_quarantined_updates_status_and_details_without_delete(env: SimpleNamespace) -> None:
    repo.apply_reverification_to_postgres(
        env.settings,
        repaired=[],
        quarantined={"Q-20261123-0002": "speaker mismatch"},
        run_id=RUN_ID,
    )

    assert len(env.session.statements) == 1
    sql, params = _compiled(env.session)
    assert "UPDATE quotes" in sql
    assert "DELETE" not in sql
    assert "canonical_quote_id" in sql
    _assert_immutable_columns_absent(sql)
    assert params["verification_status"] == "quarantined"
    details = params["verification_details"]
    assert details["method"] == "reverify_v1"
    assert details["status"] == "quarantined"
    assert details["reason"] == "speaker mismatch"
    assert "Q-20261123-0002" in params.values()


def test_quarantined_status_is_not_verified(env: SimpleNamespace) -> None:
    repo.apply_reverification_to_postgres(
        env.settings,
        repaired=[],
        quarantined={"Q-20261123-0002": "bad speaker"},
        run_id=RUN_ID,
    )
    _, params = _compiled(env.session)
    assert params["verification_status"] != "verified"


def test_audit_events_and_pipeline_run_share_one_commit(env: SimpleNamespace) -> None:
    repo.apply_reverification_to_postgres(
        env.settings,
        repaired=[_record("Q-20261123-0001", "New Speaker")],
        quarantined={"Q-20261123-0002": "bad speaker"},
        run_id=RUN_ID,
    )

    assert env.started == [
        {
            "run_id": RUN_ID,
            "pipeline": "reverify",
            "partition_date": None,
            "commit": False,
        }
    ]
    assert env.finished[0]["run_id"] == RUN_ID
    assert env.finished[0]["status"] == "succeeded"
    assert env.finished[0]["commit"] is False
    assert len(env.audited) == 1
    events, audit_kwargs = env.audited[0]
    assert audit_kwargs == {"commit": False}
    assert len(events) == 2
    by_id = {event["entity_id"]: event for event in events}
    assert by_id["Q-20261123-0001"]["entity_type"] == "quote"
    assert by_id["Q-20261123-0001"]["status"] == "repaired"
    assert by_id["Q-20261123-0002"]["entity_type"] == "quote"
    assert by_id["Q-20261123-0002"]["status"] == "quarantined"
    assert by_id["Q-20261123-0002"]["reason"] == "bad speaker"
    assert env.session.commits == 1
    assert env.session.closed is True


def test_db_error_rolls_back_and_propagates(env: SimpleNamespace) -> None:
    env.session.error = RuntimeError("db down")
    with pytest.raises(RuntimeError, match="db down"):
        repo.apply_reverification_to_postgres(
            env.settings,
            repaired=[_record("Q-20261123-0001", "New Speaker")],
            quarantined={},
            run_id=RUN_ID,
        )
    assert env.session.rollbacks == 1
    assert env.session.commits == 0
    assert env.session.closed is True
    assert env.audited == []


def test_apply_takes_shared_advisory_lock(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked: list[str] = []

    @contextmanager
    def spy_lock(_settings: Any, namespace: str = "media_quotes:artifact-write", **_kw: Any) -> Any:
        locked.append(namespace)
        yield

    monkeypatch.setattr("media_quotes.db.locking.advisory_lock", spy_lock)
    repo.apply_reverification_to_postgres(
        env.settings,
        repaired=[_record("Q-20261123-0001", "New Speaker")],
        quarantined={},
        run_id=RUN_ID,
    )
    assert locked == ["media_quotes:artifact-write"]
