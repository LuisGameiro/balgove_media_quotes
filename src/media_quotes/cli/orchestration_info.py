"""CLI guidance for the optional Dagster orchestration path."""

from __future__ import annotations

import importlib.util
import os
import sys
from typing import Any, cast

from ..config import PROJECT_ROOT, Settings
from .common import EXIT_FAILURE, EXIT_OK


def _do_dagster(settings: Settings) -> int:  # pragma: no cover - operator guidance
    """Print loaded definitions and persisted automation state.

    Reading Dagster instance state may initialize local instance storage; no schedules,
    sensors, or materializations are started.
    """
    if importlib.util.find_spec("dagster") is None:
        print(
            "Dagster is not installed. Install the extra with: uv sync --frozen --all-extras",
            file=sys.stderr,
        )
        return EXIT_FAILURE

    from .. import orchestration as orchestration_module
    from ..orchestration import CODE_VERSION, PARTITION_START

    # defs is provided by the module's lazy __getattr__, so its type is Any.
    defs = cast("Any", orchestration_module.defs)
    assets = sorted(key.to_user_string() for asset in defs.assets or [] for key in asset.keys)
    checks = sorted(key.name for group in defs.asset_checks for key in group.check_keys)
    jobs = sorted(job.name for job in defs.jobs or [])
    schedules = list(defs.schedules or [])
    sensors = list(defs.sensors or [])

    print(f"Assets: {', '.join(assets)}")
    print(f"Asset checks: {', '.join(checks)}")
    print(f"Jobs: {', '.join(jobs)}")
    print(f"Partitions: daily from {PARTITION_START}")
    print(f"Code version: {CODE_VERSION}")
    print(
        "Schedules: "
        + ", ".join(
            f"{schedule.name} ({schedule.cron_schedule} {schedule.execution_timezone})"
            for schedule in schedules
        )
    )
    print(
        "Archive backfill: materialise archive_backfill with execute=true, max_cost and a "
        "start..end range; batches of 5 days run sequentially (default batch_days=5)"
    )
    print("Fixture default: artifacts live under var/output/fixtures; explicit config is required")
    print(f"Sensors: {', '.join(sensor.name for sensor in sensors)} (300s interval)")
    print(
        "Automation defaults: "
        + ", ".join(
            f"{automation.name}={automation.default_status.value}"
            for automation in [*schedules, *sensors]
        )
    )
    flag_keys = ("ENABLE_TIER1_SCHEDULES", "ENABLE_REVIEW_SLA_SENSOR")
    print("Process flags: " + ", ".join(f"{key}={os.getenv(key, 'unset')}" for key in flag_keys))
    env_values: dict[str, str] = {}
    env_path = PROJECT_ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith(flag_keys):
                key, _, value = line.partition("=")
                env_values[key] = value.strip()
    print(
        "Dotenv flags: " + ", ".join(f"{key}={env_values.get(key, 'unset')}" for key in flag_keys)
    )
    os.environ.setdefault("DAGSTER_HOME", str((PROJECT_ROOT / "var" / "dagster").resolve()))
    if settings.dagster_database_url is not None:
        os.environ.setdefault(
            "DAGSTER_DATABASE_URL", settings.dagster_database_url.get_secret_value()
        )
    try:
        import dagster as dg

        instance = dg.DagsterInstance.get()
        states = {
            str(getattr(state, "name", "")): str(getattr(state.status, "value", state.status))
            for state in instance.all_instigator_state()
        }
        print(
            "Persisted automation: "
            + ", ".join(
                f"{automation.name}={states.get(automation.name, 'not found')}"
                for automation in [*schedules, *sensors]
            )
        )
    except Exception as exc:  # operator guidance must not crash on a missing instance
        print(f"Persisted automation: unavailable ({type(exc).__name__})")
    print("Start UI: uv run dagster dev -m media_quotes.orchestration")
    print(
        "Set DAGSTER_HOME to the absolute path of var/dagster to use var/dagster/dagster.yaml "
        "(PowerShell: $env:DAGSTER_HOME = (Join-Path (Get-Location) 'var\\dagster'))"
    )
    print(
        "Start UI (Windows): powershell -ExecutionPolicy Bypass -File "
        ".\\scripts\\ops\\run_dagster.ps1"
    )
    print(f"Persist to Postgres: PERSIST_TO_POSTGRES={str(settings.persist_to_postgres).lower()}")
    return EXIT_OK
