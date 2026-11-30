"""Preflight reports readiness without spending money or requiring live services."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

import media_quotes.cli.preflight as preflight
from conftest import llm_settings, settings_for
from media_quotes.cli.common import EXIT_FAILURE, EXIT_OK
from media_quotes.cli.preflight import _do_preflight


class _Connection:
    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, statement: object) -> None:
        return None


class _Engine:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def connect(self) -> _Connection:
        if self.fail:
            raise RuntimeError("database is down")
        return _Connection()

    def dispose(self) -> None:
        return None


def test_default_profile_needs_no_services(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path, dashboard_token_secret=SecretStr("test-token-secret"))
    assert _do_preflight(settings, probe=False) == EXIT_OK
    out = capsys.readouterr().out
    assert "data files" in out and "ok" in out
    assert "postgres" in out and "disabled" in out
    assert "neo4j" in out and "disabled" in out
    assert "llm / openrouter" in out and "disabled" in out


def test_postgres_probe_success_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import media_quotes.db.engine as engine_module

    monkeypatch.setattr(preflight, "_check_docker", lambda _settings, _probe: ("disabled", "test"))
    settings = settings_for(
        tmp_path, persist_to_postgres=True, dashboard_token_secret=SecretStr("test-token-secret")
    )
    monkeypatch.setattr(engine_module, "create_db_engine", lambda _settings: _Engine())

    assert _do_preflight(settings, probe=True) == EXIT_OK
    assert "SELECT 1 succeeded" in capsys.readouterr().out

    monkeypatch.setattr(engine_module, "create_db_engine", lambda _settings: _Engine(fail=True))
    assert _do_preflight(settings, probe=True) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "unreachable" in out and "database is down" in out


def test_invalid_database_url_is_reported_without_traceback(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=True).model_copy(
        update={"database_url": SecretStr("not-a-url")}
    )
    status, detail = preflight._check_postgres(settings, probe=True)
    assert status == "misconfigured"
    assert "not-a-url" not in detail


def test_engine_creation_error_keeps_detail_without_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.db import engine as engine_module

    settings = settings_for(tmp_path, persist_to_postgres=True)

    def fail(_settings: Any) -> Any:
        raise RuntimeError(
            "cannot load driver postgresql+psycopg://news:secret-password@db:5432/news"
        )

    monkeypatch.setattr(engine_module, "create_db_engine", fail)
    status, detail = preflight._check_postgres(settings, probe=True)
    assert status == "misconfigured"
    assert "cannot load driver" in detail
    assert "secret-password" not in detail
    assert "postgresql+psycopg://***@db:5432/news" in detail


def test_detect_only_translation_is_offline(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, translation_mode="detect_only")
    assert preflight._check_llm(settings)[0] == "disabled"


def test_llm_missing_cache_is_a_blocker(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings: Any = llm_settings()
    assert _do_preflight(settings, probe=False) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "misconfigured" in out
    assert "PERSIST_TO_POSTGRES" in out


class _FakeHttpClient:
    status_code = 200

    def __init__(self, **kwargs: object) -> None:
        return None

    def __enter__(self) -> _FakeHttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get(self, url: str, *, headers: dict[str, str]) -> _FakeHttpClient:
        assert url.endswith("/models")
        assert headers["Authorization"].startswith("Bearer ")
        return self

    def json(self) -> dict[str, list[dict[str, str]]]:
        return {"data": [{"id": "openai/gpt-4o-mini-2024-07-18"}]}


def test_docker_and_llm_live_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(preflight.shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(preflight, "_installed", lambda _module: True)

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if args[1:3] == ["compose", "config"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "27.0.1\n", "")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)
    monkeypatch.setattr(preflight.httpx, "Client", _FakeHttpClient)

    import media_quotes.db.engine as engine_module

    monkeypatch.setattr(engine_module, "create_db_engine", lambda _settings: _Engine())

    settings: Any = llm_settings(
        persist_to_postgres=True,
        dashboard_token_secret=SecretStr("test-token-secret"),
    )
    assert _do_preflight(settings, probe=True) == EXIT_OK
    out = capsys.readouterr().out
    assert "compose config valid; Docker 27.0.1" in out
    assert "pinned model listed" in out


def test_docker_subprocesses_run_from_project_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.config import PROJECT_ROOT

    monkeypatch.chdir(tmp_path)  # invoke from anywhere; compose.yml lives at the project root
    monkeypatch.setattr(preflight.shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(preflight, "_installed", lambda _module: True)
    seen: list[object] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append(kwargs.get("cwd"))
        if args[1:3] == ["compose", "config"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "27.0.1\n", "")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)

    import media_quotes.db.engine as engine_module

    monkeypatch.setattr(engine_module, "create_db_engine", lambda _settings: _Engine())

    settings = settings_for(
        tmp_path,
        persist_to_postgres=True,
        dashboard_token_secret=SecretStr("test-token-secret"),
    )
    assert _do_preflight(settings, probe=True) == EXIT_OK
    assert seen == [PROJECT_ROOT, PROJECT_ROOT]


def test_docker_daemon_down_is_a_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(preflight.shutil, "which", lambda _name: "/usr/bin/docker")
    monkeypatch.setattr(preflight, "_installed", lambda _module: True)

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if args[1:3] == ["compose", "config"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", "Cannot connect to the Docker daemon")

    monkeypatch.setattr(preflight.subprocess, "run", fake_run)

    import media_quotes.db.engine as engine_module

    monkeypatch.setattr(engine_module, "create_db_engine", lambda _settings: _Engine())

    settings = settings_for(tmp_path, persist_to_postgres=True)
    assert _do_preflight(settings, probe=True) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "unreachable" in out and "Cannot connect to the Docker daemon" in out


def test_chat_probe_uses_one_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Completions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            assert kwargs["max_completion_tokens"] == 1
            assert "max_tokens" not in kwargs
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    class _FakeChatClient:
        chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(preflight.httpx, "Client", _FakeHttpClient)
    monkeypatch.setattr(
        "media_quotes.ai.llm_openrouter.make_openrouter_client",
        lambda _settings: _FakeChatClient(),
    )
    status, detail = preflight._probe_llm(
        llm_settings(persist_to_postgres=True), True, True, "ok", "configured"
    )
    assert status == "ok"
    assert "chat reply in" in detail


def test_dashboard_token_secret_is_a_preflight_blocker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("DASHBOARD_TOKEN_SECRET", raising=False)
    missing = settings_for(tmp_path, dashboard_token_secret=None)
    assert _do_preflight(missing, probe=False) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "dashboard token secret" in out
    assert "misconfigured" in out and "DASHBOARD_TOKEN_SECRET" in out

    configured = settings_for(tmp_path, dashboard_token_secret=SecretStr("test-token-secret"))
    assert _do_preflight(configured, probe=False) == EXIT_OK
    assert "DASHBOARD_TOKEN_SECRET is set" in capsys.readouterr().out
