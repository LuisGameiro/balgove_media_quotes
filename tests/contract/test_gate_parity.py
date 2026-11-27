"""The Makefile and the Windows gate must run the same required steps."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Fragments that identify a step in either gate. The PowerShell eval loop passes the gold-set
# name as a parameter, so those two steps need both the flag and the literal set name.
REQUIRED_STEPS: dict[str, tuple[str, ...]] = {
    "env sync": ("check_env_sync.py",),
    "validate data": ("validate_data.py",),
    "docs QA": ("docs_qa.py",),
    "Ruff format check": ("ruff format --check",),
    "Ruff lint": ("ruff check",),
    "mypy strict": ("mypy --strict",),
    "basedpyright": ("basedpyright",),
    "synthetic-v1 eval": ("--gold-set", "synthetic-v1"),
    "synthetic-v2 eval": ("--gold-set", "synthetic-v2"),
    "pytest coverage": ("pytest --cov=media_quotes",),
    "package build": ("-m build",),
    "media_quotes smoke": ("-m media_quotes --help",),
    "media_quotes.cli smoke": ("-m media_quotes.cli --help",),
    "requirements freshness": ("check_requirements.py",),
}

GATES = (ROOT / "Makefile", ROOT / "scripts/ci/check.ps1")


@pytest.mark.parametrize("gate", GATES, ids=["Makefile", "check.ps1"])
def test_gate_contains_every_required_step(gate: Path) -> None:
    text = gate.read_text(encoding="utf-8")
    absent = [
        name
        for name, fragments in REQUIRED_STEPS.items()
        if not all(fragment in text for fragment in fragments)
    ]
    assert not absent, f"{gate.name} missing: {', '.join(absent)}"
