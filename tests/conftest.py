"""Shared pytest fixtures and warning policy (docs/02 §7).

Unit tests stay offline: no network and no database. Integration/network/slow markers
are declared in pyproject.toml and must be opted into explicitly.
"""

from __future__ import annotations

import importlib
import os
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from _pytest.config import Config
from pydantic import SecretStr

from media_quotes.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def integration_env(settings: Settings) -> dict[str, str]:
    """Opt integration tests into the services the local .env has enabled."""
    values: dict[str, str] = {}
    if settings.persist_to_postgres:
        values["MQ_TEST_DATABASE_URL"] = settings.database_url_value
    if settings.sync_to_neo4j and settings.neo4j_password:
        values["RUN_NEO4J_INTEGRATION"] = "1"
        values["NEO4J_PASSWORD"] = settings.neo4j_password_value
    return values


for _key, _value in integration_env(Settings()).items():
    os.environ.setdefault(_key, _value)


def pytest_configure(config: Config) -> None:
    # Our own DeprecationWarnings are errors; third-party ones are narrowed by message.
    warnings.filterwarnings("error", category=DeprecationWarning, module=r"^media_quotes\.")
    warnings.filterwarnings(
        "ignore",
        message=r"datetime\.utcnow\(\) is deprecated",
        category=DeprecationWarning,
    )
    warnings.filterwarnings(
        "ignore",
        message=r"datetime\.datetime\.utcfromtimestamp\(\) is deprecated.*",
        category=DeprecationWarning,
    )

    # trafilatura imports urllib3 SOCKS support; PySocks is optional and unused offline.
    warnings.filterwarnings(
        "ignore",
        category=Warning,
        module=r"urllib3\.contrib\.socks",
    )


@pytest.fixture(autouse=True)
def isolate_unit_test_env(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[None]:
    """Isolate unit tests from host .env; integration tests keep their service env."""
    if "integration" in request.keywords:
        yield
        return
    monkeypatch.setenv("PERSIST_TO_POSTGRES", "false")
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setenv("AI_JUDGE_MODE", "off")
    monkeypatch.setenv("SYNC_TO_NEO4J", "false")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("NEO4J_PASSWORD", raising=False)
    monkeypatch.delenv("MQ_TEST_DATABASE_URL", raising=False)
    monkeypatch.delenv("RUN_NEO4J_INTEGRATION", raising=False)
    yield


@pytest.fixture(autouse=True)
def no_shared_lock_in_unit_tests(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[None]:
    """Unit tests must not open a real Postgres lock connection; locking has its own tests."""
    if "integration" in request.keywords:
        yield
        return

    @contextmanager
    def no_lock(*_args: object, **_kwargs: object) -> Iterator[None]:
        yield

    for module_name in (
        "media_quotes.pipeline",
        "media_quotes.ingestion.backfill",
        "media_quotes.cli.maintenance",
        "media_quotes.ai.llm_live",
    ):
        module = importlib.import_module(module_name)
        monkeypatch.setattr(module, "advisory_lock", no_lock, raising=False)
    yield


@pytest.fixture(autouse=True)
def isolate_plugin_registries() -> Iterator[None]:
    """Registries are process-global; snapshot and restore them around every test."""
    from media_quotes.adapters import registry

    adapters = dict(registry._ADAPTERS)
    sources = dict(registry._SOURCE_ADAPTERS)
    yield
    registry._ADAPTERS.clear()
    registry._ADAPTERS.update(adapters)
    registry._SOURCE_ADAPTERS.clear()
    registry._SOURCE_ADAPTERS.update(sources)


def settings_for(tmp_path: Path, **overrides: object) -> Settings:
    """Offline Settings with repo data paths and temp output dirs."""
    values: dict[str, object] = {
        "sources_csv": ROOT / "data/sources.csv",
        "sources_dir": ROOT / "data/sources",
        "sections_csv": ROOT / "data/sections.csv",
        "source_topics_csv": ROOT / "data/source_topic_routes.csv",
        "topic_rules_path": ROOT / "data/topic_rules.json",
        "topics_dir": ROOT / "data/topics",
        "schema_path": ROOT / "data/quotes.schema.json",
        "fixtures_dir": ROOT / "data/fixtures",
        "gold_set_dir": ROOT / "data/gold_set",
        "audit_dir": tmp_path / "audit",
        "export_dir": tmp_path / "export",
        "digest_dir": tmp_path / "digests",
        "blob_dir": tmp_path / "blobs",
        "logs_dir": tmp_path / "logs",
        "persist_to_postgres": False,
        "llm_provider": "local",
    }
    values.update(overrides)
    if values.get("persist_to_postgres") and "postgres_password" not in values:
        values["postgres_password"] = SecretStr("test-password")
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def enabled_sources_for_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Legacy tests that exercise Tier-2/3/4 routes can temporarily re-enable them."""
    from media_quotes import registry, source_configs

    real_file = source_configs.load_source_config_file

    def patched_file(path: Path) -> Any:
        config = real_file(path)
        if config.enabled:
            return config
        enabled = config.model_copy(update={"enabled": True})
        # Rights-pending/blocked configs must stay disabled even for legacy route tests.
        return enabled if enabled.to_registry_row().usable else config

    monkeypatch.setattr(source_configs, "load_source_config_file", patched_file)

    real_csv = registry.load_sources_csv

    def patched_csv(path: Path, *args: object, **kwargs: object) -> Any:
        rows = real_csv(path, *args, **kwargs)  # type: ignore[arg-type]
        enabled_rows = []
        for row in rows:
            if row.enabled:
                enabled_rows.append(row)
                continue
            candidate = row.model_copy(update={"enabled": True})
            enabled_rows.append(candidate if candidate.usable else row)
        return enabled_rows

    monkeypatch.setattr(registry, "load_sources_csv", patched_csv)


def llm_settings(**overrides: object) -> Settings:
    """Offline OpenRouter Settings for the LLM/judge cluster."""
    values: dict[str, object] = {
        "llm_provider": "openrouter",
        "llm_model_snapshot": "openai/gpt-4o-mini-2024-07-18",
        "openrouter_api_key": SecretStr("test-key"),
    }
    values.update(overrides)
    if values.get("persist_to_postgres") and "postgres_password" not in values:
        values["postgres_password"] = SecretStr("test-password")
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def project_root() -> Path:
    return ROOT


@pytest.fixture
def data_dir(project_root: Path) -> Path:
    return project_root / "data"


@pytest.fixture
def sources_csv(data_dir: Path) -> Path:
    return data_dir / "sources.csv"


@pytest.fixture
def sections_csv(data_dir: Path) -> Path:
    return data_dir / "sections.csv"
