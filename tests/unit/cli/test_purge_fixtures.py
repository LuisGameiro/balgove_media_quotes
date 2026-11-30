"""Unit tests for the plan-only-by-default `mq purge-fixtures` command."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from pydantic import SecretStr

from conftest import settings_for
from media_quotes.cli.common import EXIT_FAILURE, EXIT_OK
from media_quotes.cli.maintenance import (
    _FIXTURE_COUNT_SQL,
    _FIXTURE_DELETE_SQL,
    _FIXTURE_IDS_SQL,
    _NEO4J_COUNT_CYPHER,
    _NEO4J_DELETE_CYPHER,
    _do_purge_fixtures,
)
from media_quotes.config import Settings

COUNTS = {
    "quotes": 3,
    "articles": 2,
    "quote_classifications": 4,
    "obsolescence_flags": 1,
    "digests": 2,
}
IDS = ["Q-20261123-001", "Q-20261123-002", "Q-20261123-003"]
NEO4J_COUNT = 3


def _graph_settings(tmp_path: Path) -> Settings:
    return settings_for(
        tmp_path,
        persist_to_postgres=True,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("secret"),
    )


class _Rows:
    def __init__(self, values: list[str]) -> None:
        self._values = list(values)

    def all(self) -> list[str]:
        return list(self._values)


class _FakeResult:
    def __init__(
        self, *, scalar: int = 0, rows: list[str] | None = None, rowcount: int = 0
    ) -> None:
        self._scalar = scalar
        self._rows = _Rows(rows or [])
        self.rowcount = rowcount

    def scalar(self) -> int:
        return self._scalar

    def scalars(self) -> _Rows:
        return self._rows


class _FakeSqlSession:
    """Fake SQLAlchemy session driven by the exact text() statements the command issues."""

    def __init__(self, counts: dict[str, int], ids: list[str]) -> None:
        self._counts = dict(counts)
        self._ids = list(ids)
        self.statements: list[str] = []
        self.commits = 0

    def execute(self, statement: object) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        for name, count_sql in _FIXTURE_COUNT_SQL.items():
            if sql == count_sql:
                return _FakeResult(scalar=self._counts[name])
        if sql == _FIXTURE_IDS_SQL:
            return _FakeResult(rows=self._ids)
        for name, delete_sql in _FIXTURE_DELETE_SQL:
            if sql == delete_sql:
                return _FakeResult(rowcount=self._counts[name])
        raise AssertionError(f"unexpected SQL: {sql}")

    def commit(self) -> None:
        self.commits += 1


class _FakeSummary:
    notifications: tuple[object, ...] = ()


class _FakeCypherResult:
    def __init__(self, rows: list[dict[str, int]]) -> None:
        self._rows = list(rows)
        self.consumed = False

    def data(self) -> list[dict[str, int]]:
        return list(self._rows)

    def consume(self) -> _FakeSummary:
        self.consumed = True
        return _FakeSummary()


class _FakeNeo4jSession:
    def __init__(self, count: int) -> None:
        self._count = count
        self.statements: list[tuple[str, dict[str, object]]] = []
        self.last_result: _FakeCypherResult | None = None
        self.results: list[_FakeCypherResult] = []

    def run(self, cypher: str, **params: object) -> _FakeCypherResult:
        self.statements.append((cypher, params))
        if "DETACH DELETE" in cypher:
            result = _FakeCypherResult([])
        else:
            result = _FakeCypherResult([{"count": self._count}])
        self.last_result = result
        self.results.append(result)
        return result

    def close(self) -> None:
        return None


class _FakeDriver:
    def __init__(self, session: _FakeNeo4jSession) -> None:
        self._session = session
        self.closed = False

    def session(self, database: str | None = None) -> _FakeNeo4jSession:
        return self._session

    def close(self) -> None:
        self.closed = True


def _install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    counts: dict[str, int] | None = None,
    ids: list[str] | None = None,
    neo4j_count: int = NEO4J_COUNT,
) -> tuple[_FakeSqlSession, _FakeNeo4jSession, _FakeDriver]:
    sql = _FakeSqlSession(counts if counts is not None else COUNTS, ids if ids is not None else IDS)
    graph = _FakeNeo4jSession(neo4j_count)
    driver = _FakeDriver(graph)

    @contextmanager
    def fake_session_context(_settings: Settings):  # type: ignore[no-untyped-def]
        yield sql

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_session_context)
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _settings: driver)
    return sql, graph, driver


def test_dry_run_reports_plan_without_deletes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sql, graph, _ = _install_fakes(monkeypatch)
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=False) == EXIT_OK
    report = json.loads(capsys.readouterr().out)

    assert report["dry_run"] is True
    assert report["executed"] is False
    assert report["postgres"] == "ok"
    assert report["neo4j"] == "ok"
    assert report["planned"] == {**COUNTS, "neo4j_quotes": NEO4J_COUNT}
    assert all(value == 0 for value in report["deleted"].values())
    assert report["issues"] == []
    assert sql.commits == 0
    assert not any(str(statement).startswith("DELETE") for statement in sql.statements)
    assert not any("DETACH DELETE" in cypher for cypher, _ in graph.statements)


def test_execute_issues_deletes_in_fk_order_and_detaches(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sql, graph, _ = _install_fakes(monkeypatch)
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=True) == EXIT_OK
    report = json.loads(capsys.readouterr().out)

    assert report["executed"] is True
    assert [s for s in sql.statements if s.startswith("DELETE FROM")] == [
        statement for _, statement in _FIXTURE_DELETE_SQL
    ]
    assert sql.commits == 1
    assert report["deleted"] == report["planned"]
    detach = [(cypher, params) for cypher, params in graph.statements if "DETACH DELETE" in cypher]
    assert len(detach) == 6
    assert detach[0][0] == _NEO4J_DELETE_CYPHER
    assert detach[0][1]["ids"] == IDS
    assert all("WHERE NOT" in cypher for cypher, _ in detach[1:])
    assert sum(result.consumed for result in graph.results) == 6
    assert graph.last_result is not None and graph.last_result.consumed


def test_unavailable_services_are_reported_without_crashing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path)  # persistence disabled, sync disabled

    assert _do_purge_fixtures(settings, execute=False) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "unavailable"
    assert report["neo4j"] == "unavailable"
    assert "persistence is disabled" in report["issues"][0]
    assert any("SYNC_TO_NEO4J is false" in issue for issue in report["issues"])
    assert all(value == 0 for value in report["planned"].values())

    # Execution is only refused when Postgres (the authoritative store) is unavailable.
    assert _do_purge_fixtures(settings, execute=True) == EXIT_FAILURE
    assert json.loads(capsys.readouterr().out)["postgres"] == "unavailable"


def test_postgres_failure_is_reported_without_crashing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_context(_settings: Settings):  # type: ignore[no-untyped-def]
        raise OSError("db down")

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", broken_context)
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "unavailable"
    assert report["neo4j"] == "unavailable"  # no fixture id list => never guess graph nodes
    assert all(value == 0 for value in report["deleted"].values())
    assert any("db down" in issue for issue in report["issues"])


def test_neo4j_deletion_failure_fails_execution(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    sql, graph, _ = _install_fakes(monkeypatch)

    def no_driver(_settings: Settings):  # type: ignore[no-untyped-def]
        raise RuntimeError("neo4j extra missing")

    monkeypatch.setattr("media_quotes.graph.get_driver", no_driver)
    settings = _graph_settings(tmp_path)

    # Postgres is authoritative and commits first; the failed graph step is reported.
    assert _do_purge_fixtures(settings, execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "ok"
    assert report["neo4j"] == "unavailable"
    assert report["planned"]["neo4j_quotes"] == 0
    assert report["deleted"]["neo4j_quotes"] == 0
    assert any("neo4j extra missing" in issue for issue in report["issues"])
    assert sql.commits == 1
    assert any(statement.startswith("DELETE") for statement in sql.statements)
    assert graph.statements == []

    # A dry run has no deletion requirement, so the same outage is only reported.
    assert _do_purge_fixtures(settings, execute=False) == EXIT_OK
    capsys.readouterr()


def test_neo4j_delete_statement_failure_is_a_partial_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class _CountThenFailSession(_FakeNeo4jSession):
        def run(self, cypher: str, **params: object) -> _FakeCypherResult:
            if "DETACH DELETE" in cypher:
                raise RuntimeError("graph write rejected")
            return super().run(cypher, **params)

    sql, _old_graph, driver = _install_fakes(monkeypatch)
    graph = _CountThenFailSession(NEO4J_COUNT)
    driver._session = graph
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "ok"
    assert report["neo4j"] == "unavailable"
    assert report["planned"]["neo4j_quotes"] == NEO4J_COUNT
    assert report["deleted"]["neo4j_quotes"] == 0
    assert any("graph write rejected" in issue for issue in report["issues"])
    assert sql.commits == 1
    assert any(statement.startswith("DELETE") for statement in sql.statements)
    assert [cypher for cypher, _ in graph.statements] == [_NEO4J_COUNT_CYPHER]


def test_graph_delete_consume_failure_reports_partial_failure_after_postgres_delete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class _FailOnConsumeResult(_FakeCypherResult):
        def consume(self) -> _FakeSummary:
            self.consumed = True
            raise RuntimeError("graph write summary unavailable")

    class _FailOnConsumeSession(_FakeNeo4jSession):
        def run(self, cypher: str, **params: object) -> _FakeCypherResult:
            result = super().run(cypher, **params)
            if "DETACH DELETE" in cypher:
                return _FailOnConsumeResult([])
            return result

    sql, _old_graph, driver = _install_fakes(monkeypatch)
    graph = _FailOnConsumeSession(NEO4J_COUNT)
    driver._session = graph
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "ok"
    assert report["neo4j"] == "unavailable"
    assert report["planned"]["neo4j_quotes"] == NEO4J_COUNT
    assert report["deleted"]["neo4j_quotes"] == 0
    assert any("graph write summary unavailable" in issue for issue in report["issues"])
    assert sql.commits == 1
    assert any(statement.startswith("DELETE") for statement in sql.statements)


def test_postgres_delete_precedes_graph_cleanup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []

    class TrackedSqlSession(_FakeSqlSession):
        def execute(self, statement: object) -> _FakeResult:
            result = super().execute(statement)
            if str(statement).startswith("DELETE"):
                events.append("postgres-delete")
            return result

        def commit(self) -> None:
            events.append("postgres-commit")
            super().commit()

    class TrackedGraphSession(_FakeNeo4jSession):
        def run(self, cypher: str, **params: object) -> _FakeCypherResult:
            result = super().run(cypher, **params)
            if "DETACH DELETE" in cypher and "canonical_quote_id IN $ids" in cypher:
                events.append("graph-quote-delete")
            elif "DETACH DELETE" in cypher:
                events.append("graph-orphan-delete")
            return result

    sql = TrackedSqlSession(COUNTS, IDS)
    graph = TrackedGraphSession(NEO4J_COUNT)
    driver = _FakeDriver(graph)

    @contextmanager
    def fake_session_context(_settings: Settings):  # type: ignore[no-untyped-def]
        yield sql

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_session_context)
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _settings: driver)

    assert _do_purge_fixtures(_graph_settings(tmp_path), execute=True) == EXIT_OK
    capsys.readouterr()
    assert events.count("graph-quote-delete") == 1
    assert events.count("graph-orphan-delete") == 5
    assert events.count("postgres-delete") == len(_FIXTURE_DELETE_SQL)
    assert events.index("graph-quote-delete") < events.index("graph-orphan-delete")
    assert events.index("postgres-delete") < events.index("postgres-commit")
    assert events.index("postgres-commit") < events.index("graph-quote-delete")


def test_main_dispatches_execute_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from media_quotes.cli.app import main

    calls: list[dict[str, object]] = []

    def spy(_settings: Settings, **kwargs: object) -> int:
        calls.append(kwargs)
        return EXIT_OK

    monkeypatch.setattr("media_quotes.cli.maintenance._do_purge_fixtures", spy)
    monkeypatch.setattr("media_quotes.cli.app.get_settings", lambda: settings_for(tmp_path))

    assert main(["purge-fixtures"]) == EXIT_OK
    assert main(["purge-fixtures", "--execute"]) == EXIT_OK
    assert calls == [{"execute": False}, {"execute": True}]
