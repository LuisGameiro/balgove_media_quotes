"""Offline checks for the read-only Dagster snapshot and guarded controls."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from media_quotes import dagster_ops
from media_quotes.config import Settings


def _record(run_id: str, status: str) -> SimpleNamespace:
    run = SimpleNamespace(run_id=run_id, job_name="daily_quotes_digest", status=status)
    return SimpleNamespace(dagster_run=run, start_time=1_700_000_000.0, end_time=None)


def _state(name: str, kind: str, status: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        instigator_type=kind,
        status=status,
        selector=SimpleNamespace(
            location_name="media_quotes.orchestration", repository_name="__repository__"
        ),
        instigator_origin_id="origin-1",
        selector_id="selector-1",
    )


class _Instance:
    def __init__(self, states: list[SimpleNamespace]) -> None:
        self._states = states

    def get_run_records(self, limit: int) -> list[SimpleNamespace]:
        return [_record("started-1234", "STARTED"), _record("done-5678", "SUCCESS")][:limit]

    def all_instigator_state(self) -> list[SimpleNamespace]:
        return self._states


class _Status(str):
    def __new__(cls, value: str) -> _Status:
        return super().__new__(cls, value)

    @property
    def name(self) -> str:
        return str(self)


def test_snapshot_maps_runs_and_automation() -> None:
    instance = _Instance(
        [
            _state("daily_digest_schedule", _Status("SCHEDULE"), _Status("STOPPED")),
            _state("review_queue_sla_sensor", _Status("SENSOR"), _Status("RUNNING")),
        ]
    )
    snap = dagster_ops.snapshot(instance)
    assert [row["status"] for row in snap["runs"]] == ["STARTED", "SUCCESS"]
    assert [row["name"] for row in snap["automation"]] == [
        "daily_digest_schedule",
        "review_queue_sla_sensor",
    ]
    assert snap["automation"][0]["kind"] == "SCHEDULE"
    assert snap["automation"][1]["status"] == "RUNNING"


def test_active_runs_only_includes_cancellable_statuses() -> None:
    rows = dagster_ops.active_runs(_Instance([]))
    assert len(rows) == 1
    assert rows[0]["short_id"] == "started-1"[:8]


def test_terminate_rejects_empty_run_without_graphql(monkeypatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(dagster_ops, "_graphql", lambda *_args: calls.append(_args))
    result = dagster_ops.terminate_run("")
    assert not result.ok
    assert not calls


def test_terminate_reports_webserver_failure(monkeypatch) -> None:
    def boom(*_args: object) -> object:
        raise OSError("offline")

    monkeypatch.setattr(dagster_ops, "_graphql", boom)
    result = dagster_ops.terminate_run("12345678")
    assert not result.ok
    assert "unavailable" in result.message


def test_toggle_start_schedule_sends_selector(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_graphql(query: str, variables: dict[str, object]) -> dict[str, object]:
        seen["query"] = query
        seen["variables"] = variables
        return {"startSchedule": {"__typename": "ScheduleStateResult"}}

    monkeypatch.setattr(dagster_ops, "_graphql", fake_graphql)
    row = {
        "name": "daily_digest_schedule",
        "kind": "SCHEDULE",
        "status": "STOPPED",
        "location": "media_quotes.orchestration",
        "repository": "__repository__",
        "origin_id": "origin-1",
        "selector_id": "selector-1",
    }
    result = dagster_ops.toggle_automation(row, enable=True)
    assert result.ok
    assert "startSchedule" in str(seen["query"])
    assert (seen["variables"] or {}).get("selector", {}).get("scheduleName") == row["name"]


def test_toggle_stop_sensor_uses_persisted_ids(monkeypatch) -> None:
    seen: dict[str, Any] = {}

    def fake_graphql(query: str, variables: dict[str, object]) -> dict[str, object]:
        seen["query"] = query
        seen["variables"] = variables
        return {"stopSensor": {"__typename": "StopSensorMutationResult"}}

    monkeypatch.setattr(dagster_ops, "_graphql", fake_graphql)
    row = {
        "name": "review_queue_sla_sensor",
        "kind": "SENSOR",
        "status": "RUNNING",
        "location": "media_quotes.orchestration",
        "repository": "__repository__",
        "origin_id": "origin-2",
        "selector_id": "selector-2",
    }
    assert dagster_ops.toggle_automation(row, enable=False).ok
    assert "stopSensor" in str(seen["query"])
    assert seen["variables"] == {"originId": "origin-2", "selectorId": "selector-2"}


def test_toggle_rejects_unknown_automation_without_graphql(monkeypatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(dagster_ops, "_graphql", lambda *_args: calls.append(_args))
    result = dagster_ops.toggle_automation({"name": "x", "kind": "JOB"}, enable=True)
    assert not result.ok
    assert not calls


def test_webserver_unavailable_fails_closed(monkeypatch) -> None:
    def boom(*_args: object) -> object:
        raise OSError("offline")

    monkeypatch.setattr(dagster_ops, "_graphql", boom)
    assert dagster_ops.webserver_available() is False


def test_resolve_instance_sets_daemon_env(monkeypatch, tmp_path: Path) -> None:
    from pydantic import SecretStr

    sentinel = object()
    fake_dagster = types.SimpleNamespace(
        DagsterInstance=types.SimpleNamespace(get=lambda: sentinel)
    )
    monkeypatch.setitem(sys.modules, "dagster", fake_dagster)
    monkeypatch.delenv("DAGSTER_HOME", raising=False)
    monkeypatch.delenv("DAGSTER_DATABASE_URL", raising=False)
    settings = Settings(
        _env_file=None,
        dagster_database_url=SecretStr("postgresql://news:secret@127.0.0.1:5432/dagster"),
    )
    assert dagster_ops.resolve_instance(settings) is sentinel
    assert Path(str(__import__("os").environ["DAGSTER_HOME"])).name == "dagster"
    assert __import__("os").environ["DAGSTER_DATABASE_URL"].startswith("postgresql://")


def test_dashboard_mutations_are_opt_in() -> None:
    assert Settings(_env_file=None).dashboard_allow_dagster_mutations is False
    with pytest.raises(ValidationError):
        Settings(_env_file=None, dashboard_allow_dagster_mutations="not-a-bool")
