"""Contract tests for the env-key drift checker in scripts/ci/check_env_sync.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def sync() -> ModuleType:
    path = ROOT / "scripts" / "ci" / "check_env_sync.py"
    spec = importlib.util.spec_from_file_location("check_env_sync_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_env_keys_counts_assignments_and_commented_options(
    sync: ModuleType, tmp_path: Path
) -> None:
    path = tmp_path / ".env"
    path.write_text("# comment\n\nFOO=1\n# BAR=\n", encoding="utf-8")
    assert sync.env_keys(path) == {"FOO", "BAR"}


def test_env_keys_active_only_ignores_commented_examples(sync: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("FOO=1\n# BAR=\n# BAZ=3\n", encoding="utf-8")
    assert sync.env_keys(path, active_only=True) == {"FOO"}


def test_check_template_rejects_keys_settings_does_not_consume(
    sync: ModuleType, tmp_path: Path
) -> None:
    example = tmp_path / ".env.example"
    example.write_text("FOO=1\nBAR=2\n", encoding="utf-8")
    assert sync.check_template(example, {"FOO"})[1] == 1
    assert sync.check_template(example, {"FOO", "BAR"})[1] == 0


def test_check_template_requires_every_consumed_key_except_derived_dirs(
    sync: ModuleType, tmp_path: Path
) -> None:
    example = tmp_path / ".env.example"
    example.write_text("FOO=1\n", encoding="utf-8")
    message, code = sync.check_template(example, {"FOO", "BAR", "DIGEST_DIR"})
    assert code == 1
    assert "missing from template: ['BAR']" in message
    # Derived output dirs are explicitly excluded from the bidirectional requirement.
    assert sync.check_template(example, {"FOO", "DIGEST_DIR"})[1] == 0


def test_check_template_allows_documented_non_settings_keys(
    sync: ModuleType, tmp_path: Path
) -> None:
    example = tmp_path / ".env.example"
    example.write_text("FOO=1\n# DAGSTER_HOME=var/dagster\n", encoding="utf-8")
    message, code = sync.check_template(example, {"FOO"})
    assert code == 0
    assert "DAGSTER_HOME" not in message


def test_template_documents_dagster_home(sync: ModuleType) -> None:
    example = ROOT / ".env.example"
    lines = example.read_text(encoding="utf-8").splitlines()
    assert any(line.lstrip().startswith("#") and "DAGSTER_HOME=" in line for line in lines)
    message, code = sync.check_template(example)
    assert code == 0, message


def test_check_local_rejects_missing_and_unknown_keys(sync: ModuleType, tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    local = tmp_path / ".env"
    example.write_text("FOO=1\nBAR=2\n", encoding="utf-8")
    local.write_text("FOO=1\nEXTRA=3\n", encoding="utf-8")
    message, code = sync.check_local(example, local)
    assert code == 1
    assert "missing in .env: ['BAR']" in message
    local.write_text("FOO=1\nBAR=changed\nEXTRA=3\n", encoding="utf-8")
    message, code = sync.check_local(example, local)
    assert code == 1
    assert "unknown local keys: ['EXTRA']" in message


def test_check_local_does_not_require_commented_optional_template_keys(
    sync: ModuleType, tmp_path: Path
) -> None:
    example = tmp_path / ".env.example"
    local = tmp_path / ".env"
    example.write_text("FOO=1\n# OPTIONAL=\n", encoding="utf-8")
    local.write_text("FOO=1\n", encoding="utf-8")
    assert sync.check_local(example, local)[1] == 0


def test_check_local_allows_optional_template_keys_when_enabled(
    sync: ModuleType, tmp_path: Path
) -> None:
    example = tmp_path / ".env.example"
    local = tmp_path / ".env"
    example.write_text("FOO=1\n# OPTIONAL=\n", encoding="utf-8")
    local.write_text("FOO=1\nOPTIONAL=changed\n", encoding="utf-8")
    assert sync.check_local(example, local)[1] == 0


def test_check_local_allows_documented_collector_keys(sync: ModuleType, tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    local = tmp_path / ".env"
    example.write_text("FOO=1\n", encoding="utf-8")
    local.write_text(
        "FOO=1\n"
        "OTELCOL_EXPORTER_OTLP_ENDPOINT=https://example.invalid:4318\n"
        "OTELCOL_EXPORTER_OTLP_TOKEN=test-token\n",
        encoding="utf-8",
    )
    assert sync.check_local(example, local)[1] == 0


def test_main_validates_template_even_without_local_env(
    sync: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "ROOT", tmp_path)
    monkeypatch.setattr(sync, "known_setting_keys", lambda: {"FOO"})
    (tmp_path / ".env.example").write_text("FOO=1\n", encoding="utf-8")
    assert sync.main() == 0
