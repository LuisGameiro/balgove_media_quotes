"""Contract tests for the generated-requirements freshness check."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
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


def _fake_export(monkeypatch: pytest.MonkeyPatch, sync: ModuleType, content: bytes) -> None:
    def export(output: Path, _root: Path) -> subprocess.CompletedProcess[str]:
        output.write_bytes(content)
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(sync, "run_export", export)


def test_fresh_requirements_pass(
    sync: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_export(monkeypatch, sync, b"-e .\nfoo==1.2\n")
    target = tmp_path / "requirements.txt"
    target.write_bytes(b"-e .\nfoo==1.2\n")
    message, code = sync.check_requirements(root=tmp_path, target=target)
    assert code == 0
    assert message == "requirements: ok"


def test_stale_requirements_fail(
    sync: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_export(monkeypatch, sync, b"foo==2.0\n")
    target = tmp_path / "requirements.txt"
    target.write_bytes(b"foo==1.0\n")
    message, code = sync.check_requirements(root=tmp_path, target=target)
    assert code == 1
    assert "stale" in message


def test_export_failure_fails_closed(
    sync: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_output: Path, _root: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 2, "", "uv lock missing")

    monkeypatch.setattr(sync, "run_export", broken)
    target = tmp_path / "requirements.txt"
    target.write_bytes(b"foo==1.0\n")
    message, code = sync.check_requirements(root=tmp_path, target=target)
    assert code == 1
    assert "uv export exited 2" in message
