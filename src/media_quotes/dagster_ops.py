"""Dagster reads and narrowly scoped dashboard controls.

Reads use the instance in this process; writes go through the Dagster webserver so
they follow the same permissions and run coordinator as the Dagster UI.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .config import PROJECT_ROOT, Settings

WEBSERVER_HOST = "127.0.0.1"
WEBSERVER_PORT = 3000
RUN_LIMIT = 50
ACTIVE_STATUSES = frozenset({"QUEUED", "STARTED", "STARTING", "CANCELING"})

_TERMINATE = """
mutation TerminateRun($runId: String!) {
  terminateRun(runId: $runId) {
    __typename
    ... on TerminateRunFailure { message }
    ... on PythonError { message }
  }
}
"""

_START_SCHEDULE = """
mutation StartSchedule($selector: ScheduleSelector!) {
  startSchedule(scheduleSelector: $selector) {
    __typename
    ... on PythonError { message }
  }
}
"""

_STOP_SCHEDULE = """
mutation StopSchedule($originId: String!, $selectorId: String!) {
  stopRunningSchedule(scheduleOriginId: $originId, scheduleSelectorId: $selectorId) {
    __typename
    ... on PythonError { message }
  }
}
"""

_START_SENSOR = """
mutation StartSensor($selector: SensorSelector!) {
  startSensor(sensorSelector: $selector) {
    __typename
    ... on PythonError { message }
  }
}
"""

_STOP_SENSOR = """
mutation StopSensor($originId: String!, $selectorId: String!) {
  stopSensor(jobOriginId: $originId, jobSelectorId: $selectorId) {
    __typename
    ... on PythonError { message }
  }
}
"""


@dataclass(frozen=True)
class ActionResult:
    """Outcome of a dashboard control; never raises into the UI."""

    ok: bool
    message: str


def _enum(value: Any) -> str:
    return str(getattr(value, "name", getattr(value, "value", value)))


def _time(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return ""
    return datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")


def resolve_instance(settings: Settings) -> Any:
    """Use the same absolute DAGSTER_HOME and database URL as the daemon."""
    os.environ.setdefault("DAGSTER_HOME", str((PROJECT_ROOT / "var" / "dagster").resolve()))
    if settings.dagster_database_url is not None:
        os.environ.setdefault(
            "DAGSTER_DATABASE_URL", settings.dagster_database_url.get_secret_value()
        )
    import dagster as dg

    return dg.DagsterInstance.get()


def _graphql(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """POST a GraphQL document to the local Dagster webserver."""
    import requests

    url = f"http://{WEBSERVER_HOST}:{WEBSERVER_PORT}/graphql"
    response = requests.post(url, json={"query": query, "variables": variables or {}}, timeout=10)
    response.raise_for_status()
    payload = response.json()
    errors = payload.get("errors")
    if errors:
        raise RuntimeError(str(errors[0].get("message", "Dagster GraphQL error")))
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("Unexpected Dagster GraphQL response")
    return data


def webserver_available() -> bool:
    """True when the webserver accepts GraphQL; writes need it, reads do not."""
    try:
        return bool(_graphql("{ __typename }"))
    except Exception:
        return False


def _run_row(record: Any) -> dict[str, str]:
    run = record.dagster_run
    run_id = str(run.run_id)
    return {
        "run_id": run_id,
        "short_id": run_id[:8],
        "job": str(run.job_name),
        "status": _enum(run.status),
        "started": _time(
            getattr(record, "start_time", None) or getattr(record, "create_timestamp", None)
        ),
        "ended": _time(getattr(record, "end_time", None)),
    }


def active_runs(instance: Any, limit: int = 20) -> list[dict[str, str]]:
    """Only queued or running work is cancellable."""
    rows = [_run_row(record) for record in instance.get_run_records(limit=limit)]
    return [row for row in rows if row["status"].upper() in ACTIVE_STATUSES]


def snapshot(instance: Any, limit: int = RUN_LIMIT) -> dict[str, Any]:
    """Return plain rows for recent runs and automation states."""
    runs = [_run_row(record) for record in instance.get_run_records(limit=limit)]
    automation: list[dict[str, str]] = []
    for state in instance.all_instigator_state():
        selector = getattr(state, "selector", None)
        automation.append(
            {
                "name": str(getattr(state, "name", "")),
                "kind": _enum(getattr(state, "instigator_type", "")),
                "status": _enum(getattr(state, "status", "")).upper(),
                "location": str(getattr(selector, "location_name", "")),
                "repository": str(getattr(selector, "repository_name", "")),
                "origin_id": str(getattr(state, "instigator_origin_id", "")),
                "selector_id": str(getattr(state, "selector_id", "")),
            }
        )
    return {
        "home": os.environ.get("DAGSTER_HOME", ""),
        "runs": runs,
        "automation": sorted(automation, key=lambda row: (row["kind"], row["name"])),
    }


def _result(data: dict[str, Any], field: str) -> ActionResult:
    value = data.get(field)
    if not isinstance(value, dict):
        return ActionResult(False, "Unexpected Dagster response")
    typename = str(value.get("__typename", ""))
    if "Error" in typename or "Failure" in typename or "NotFound" in typename:
        return ActionResult(False, str(value.get("message") or typename))
    return ActionResult(True, "Dagster accepted the request")


def terminate_run(run_id: str) -> ActionResult:
    """Cancel a run through the webserver; the id comes from an instance snapshot."""
    if not run_id:
        return ActionResult(False, "No run selected")
    try:
        data = _graphql(_TERMINATE, {"runId": run_id})
    except Exception as exc:
        return ActionResult(False, f"Dagster webserver unavailable: {type(exc).__name__}")
    return _result(data, "terminateRun")


def toggle_automation(row: dict[str, str], enable: bool) -> ActionResult:
    """Start or stop one named schedule/sensor using its persisted Dagster ids."""
    kind = str(row.get("kind", "")).upper()
    name = str(row.get("name", ""))
    if kind not in {"SCHEDULE", "SENSOR"} or not name:
        return ActionResult(False, "Unknown automation")
    if enable:
        selector = {
            "repositoryLocationName": str(row.get("location", "")),
            "repositoryName": str(row.get("repository", "")),
            f"{kind.lower()}Name": name,
        }
        query = _START_SCHEDULE if kind == "SCHEDULE" else _START_SENSOR
        field = "startSchedule" if kind == "SCHEDULE" else "startSensor"
        variables: dict[str, Any] = {"selector": selector}
    else:
        origin_id = str(row.get("origin_id", ""))
        selector_id = str(row.get("selector_id", ""))
        if not origin_id or not selector_id:
            return ActionResult(False, "Automation has no persisted Dagster ids")
        query = _STOP_SCHEDULE if kind == "SCHEDULE" else _STOP_SENSOR
        field = "stopRunningSchedule" if kind == "SCHEDULE" else "stopSensor"
        variables = {"originId": origin_id, "selectorId": selector_id}
    try:
        data = _graphql(query, variables)
    except Exception as exc:
        return ActionResult(False, f"Dagster webserver unavailable: {type(exc).__name__}")
    return _result(data, field)


__all__ = [
    "ActionResult",
    "active_runs",
    "resolve_instance",
    "snapshot",
    "terminate_run",
    "toggle_automation",
    "webserver_available",
]
