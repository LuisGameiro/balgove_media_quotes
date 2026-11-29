"""Contract tests for the generated-requirements freshness check."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def sync() -> ModuleType:
    path = ROOT / "scripts" / "ci" / "check_requirements.py"
    spec = importlib.util.spec_from_file_location("check_requirements_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n[project.optional-dependencies]\ndashboard = []\n", encoding="utf-8"
    )
    return tmp_path


def test_export_extras_are_derived_from_pyproject(sync: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\n[project.optional-dependencies]\ngraph = []\ndashboard = []\n"
        "[dependency-groups]\nrender = []\n",
        encoding="utf-8",
    )
    assert sync.export_args(tmp_path) == (
        "uv",
        "export",
        "--extra",
        "dashboard",
        "--extra",
        "graph",
        "--no-dev",
        "--no-hashes",
        "-o",
    )


def test_real_pyproject_exports_every_optional_group(sync: ModuleType) -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["optional-dependencies"])
    args = sync.export_args(ROOT)
    exported = {value for value in args if value not in {"uv", "export", "--extra"}}
    exported -= {"--no-dev", "--no-hashes", "-o"}
    assert exported == declared


def _fake_export(monkeypatch: pytest.MonkeyPatch, sync: ModuleType, content: bytes) -> None:
    def export(output: Path, _root: Path) -> subprocess.CompletedProcess[str]:
        output.write_bytes(content)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(sync, "run_export", export)


def test_fresh_requirements_pass(
    sync: ModuleType, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_export(monkeypatch, sync, b"-e .\nfoo==1.2\n")
    target = project / "requirements.txt"
    target.write_bytes(b"-e .\nfoo==1.2\n")
    message, code = sync.check_requirements(root=project, target=target)
    assert code == 0
    assert message == "requirements: ok"


def test_stale_requirements_fail(
    sync: ModuleType, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_export(monkeypatch, sync, b"foo==2.0\n")
    target = project / "requirements.txt"
    target.write_bytes(b"foo==1.0\n")
    message, code = sync.check_requirements(root=project, target=target)
    assert code == 1
    assert "stale" in message


def test_export_failure_fails_closed(
    sync: ModuleType, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_output: Path, _root: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 2, "", "uv lock missing")

    monkeypatch.setattr(sync, "run_export", broken)
    target = project / "requirements.txt"
    target.write_bytes(b"foo==1.0\n")
    message, code = sync.check_requirements(root=project, target=target)
    assert code == 1
    assert "uv export exited 2" in message
