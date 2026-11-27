"""Assets assumed by the default Dagster config and the local/CI gates must exist."""

from __future__ import annotations

import re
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


@pytest.mark.parametrize("gate", GATES)
def test_gate_referenced_ci_scripts_exist(gate: str) -> None:
    text = (ROOT / gate).read_text(encoding="utf-8")
    referenced = sorted(set(re.findall(r"scripts/ci/([\w-]+\.py)", text)))
    assert referenced, f"{gate} references no CI scripts"
    missing = [name for name in referenced if not (ROOT / "scripts" / "ci" / name).is_file()]
    assert not missing, f"{gate} references missing scripts: {', '.join(missing)}"
    assert all(name in referenced for name in NEW_GATE_SCRIPTS)
