"""The daemon image must include every optional runtime it documents."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_dagster_image_includes_live_llm_extra() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--extra llm" in dockerfile


def test_postgres_init_installs_index_bloat_extension() -> None:
    sql = (ROOT / "docker/postgres-init/01-dagster.sql").read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS pgstattuple" in sql


def test_dagster_entrypoint_percent_encodes_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = ROOT / "docker/dagster_entrypoint.py"
    spec = importlib.util.spec_from_file_location("dagster_entrypoint", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("DAGSTER_DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_USER", "news")
    monkeypatch.setenv("POSTGRES_PASSWORD", "p@ss:word")
    monkeypatch.setenv("POSTGRES_HOST", "postgres")
    monkeypatch.setenv("POSTGRES_PORT", "5432")
    assert module.build_dagster_url() == ("postgresql://news:p%40ss%3Aword@postgres:5432/dagster")
