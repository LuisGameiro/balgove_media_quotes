"""Assets assumed by the default Dagster config and the local/CI gates must exist."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Default of GoldSetEvalConfig / GoldSetCheckConfig in src/media_quotes/orchestration.py.
DEFAULT_DAGSTER_GOLD_SET = "live-feed-v3"

GATES = ("Makefile", "scripts/ci/check.ps1")

# Scripts added alongside the gate parity work; both gates must reference real files.
NEW_GATE_SCRIPTS = ("check_env_sync.py", "check_requirements.py")


def test_default_dagster_gold_set_file_exists() -> None:
    gold_set = ROOT / "data" / "gold_set" / f"{DEFAULT_DAGSTER_GOLD_SET}.json"
    assert gold_set.is_file(), f"missing default Dagster gold set: {gold_set}"


def test_turnkey_script_loads_dotenv_before_dagster() -> None:
    text = (ROOT / "scripts/ops/run_all.ps1").read_text(encoding="utf-8")
    assert text.index("Import-DotEnv -Path $envFile") < text.index("asset materialize")


def test_dotenv_loader_handles_inline_comments_and_quotes(tmp_path: Path) -> None:
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if shell is None:
        pytest.skip("PowerShell is required to exercise the dotenv loader")
    loader = ROOT / "scripts/ops/dotenv.ps1"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_PASSWORD=secret # local db\n"
        'QUOTED="value # kept"\n'
        "SINGLE='other # kept'\n"
        "export OPTIONAL=yes\n",
        encoding="utf-8",
    )
    probe = tmp_path / "probe.ps1"
    loader_text = str(loader).replace("'", "''")
    env_text = str(env_file).replace("'", "''")
    probe.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        f". '{loader_text}'\n"
        f"Import-DotEnv -Path '{env_text}'\n"
        "@{ password = $env:POSTGRES_PASSWORD; quoted = $env:QUOTED; "
        "single = $env:SINGLE; optional = $env:OPTIONAL } | ConvertTo-Json -Compress\n",
        encoding="utf-8",
    )

    result = subprocess.run(  # noqa: S603 - fixed PowerShell test probe
        [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == {
        "password": "secret",
        "quoted": "value # kept",
        "single": "other # kept",
        "optional": "yes",
    }


def test_ci_waits_for_neo4j_and_smokes_the_image() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    neo4j = text.split("      neo4j:", 1)[1].split("    steps:", 1)[0]
    assert "--health-cmd" in neo4j
    assert "docker run --rm" in text


def test_compose_otel_is_opt_in() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "OTEL_ENABLED: ${OTEL_ENABLED:-false}" in text
    collector = text.split("  otel-collector:", 1)[1].split("\n  neo4j:", 1)[0]
    assert 'profiles: ["otel"]' in collector
    assert "OTELCOL_EXPORTER_OTLP_ENDPOINT: ${OTELCOL_EXPORTER_OTLP_ENDPOINT:-}" in collector
    assert 'restart: "no"' in collector


@pytest.mark.parametrize("gate", GATES)
def test_gate_referenced_ci_scripts_exist(gate: str) -> None:
    text = (ROOT / gate).read_text(encoding="utf-8")
    referenced = sorted(set(re.findall(r"scripts/ci/([\w-]+\.py)", text)))
    assert referenced, f"{gate} references no CI scripts"
    missing = [name for name in referenced if not (ROOT / "scripts" / "ci" / name).is_file()]
    assert not missing, f"{gate} references missing scripts: {', '.join(missing)}"
    assert all(name in referenced for name in NEW_GATE_SCRIPTS)
