"""Readiness report for optional services and features (no paid calls)."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import text

from ..config import PROJECT_ROOT, Settings
from ..validation import validate_data_dir
from .common import DATA_DIR, EXIT_FAILURE, EXIT_OK

Status = tuple[str, str]


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _disabled(reason: str) -> Status:
    return "disabled", reason


def _safe_exception(exc: Exception) -> str:
    message = re.sub(r"([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1***@", str(exc))
    return f"{type(exc).__name__}: {message}"


def _check_data() -> Status:
    errors = validate_data_dir(DATA_DIR)
    if errors:
        return "misconfigured", "; ".join(errors[:3])
    return "ok", "registry, schema and derived data valid"


def _check_postgres(settings: Settings, probe: bool) -> Status:
    if not settings.persist_to_postgres:
        return _disabled("PERSIST_TO_POSTGRES=false")
    if not probe:
        return "config-ok", "PERSIST_TO_POSTGRES=true (probe skipped)"
    from ..db.engine import create_db_engine

    engine = None
    try:
        engine = create_db_engine(settings)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        if engine is None:
            return "misconfigured", _safe_exception(exc)
        return "unreachable", _safe_exception(exc)
    finally:
        if engine is not None:
            engine.dispose()
    return "ok", "SELECT 1 succeeded"


def _check_graph(settings: Settings, probe: bool) -> Status:
    if not settings.sync_to_neo4j:
        return _disabled("SYNC_TO_NEO4J=false")
    if not _installed("neo4j"):
        return "misconfigured", "run `uv sync --extra graph`"
    if not probe:
        return "config-ok", "SYNC_TO_NEO4J=true (probe skipped)"
    from ..graph import check_graph_connectivity, get_driver

    driver = get_driver(settings)
    try:
        if not check_graph_connectivity(driver):
            return "unreachable", settings.neo4j_uri
    except Exception as exc:
        return "unreachable", f"{type(exc).__name__}: {exc}"
    finally:
        driver.close()
    return "ok", f"connected to {settings.neo4j_uri}"


def _check_llm(settings: Settings) -> Status:
    provider = str(settings.llm_provider).strip().lower()
    translation = str(settings.translation_mode).strip().lower()
    judge = str(settings.ai_judge_mode).strip().lower()
    if provider == "local" and translation in {"off", "detect_only"} and judge == "off":
        return _disabled("local provider; no live model calls")

    issues: list[str] = []
    if provider != "openrouter":
        issues.append("LLM_PROVIDER must be openrouter for live inference")
    if not settings.openrouter_api_key or not settings.openrouter_api_key.get_secret_value():
        issues.append("OPENROUTER_API_KEY is empty")
    snapshot = str(settings.llm_model_snapshot).strip().lower()
    if not snapshot or snapshot in {"unset", "latest"}:
        issues.append("LLM_MODEL_SNAPSHOT is not pinned")
    if judge != "off":
        judge_snapshot = str(settings.ai_judge_model_snapshot).strip().lower()
        if not judge_snapshot or judge_snapshot in {"unset", "latest"}:
            issues.append("AI_JUDGE_MODEL_SNAPSHOT is not pinned")
    if not _installed("openai"):
        issues.append("run `uv sync --extra llm`")
    if not settings.persist_to_postgres:
        issues.append("PERSIST_TO_POSTGRES=true is required for the decision cache")
    if issues:
        return "misconfigured", "; ".join(issues)
    return "ok", "key, pinned model, openai extra and cache configured (no paid call made)"


def _check_dashboard(settings: Settings) -> Status:
    password = settings.dashboard_password
    if password is not None and password.get_secret_value().strip():
        return "ok", "DASHBOARD_PASSWORD is set"
    return "check", "no DASHBOARD_PASSWORD in .env; Streamlit secrets fallback may supply it"


def _check_dashboard_token_secret(settings: Settings) -> Status:
    # Stricter than the password check: the dashboard refuses to start without this.
    secret = settings.dashboard_token_secret
    if secret is not None and secret.get_secret_value().strip():
        return "ok", "DASHBOARD_TOKEN_SECRET is set"
    return (
        "misconfigured",
        "DASHBOARD_TOKEN_SECRET is not set; the dashboard refuses to start without it "
        "(unless st.secrets supplies it)",
    )


def _check_otel(settings: Settings) -> Status:
    if not settings.otel_enabled:
        return _disabled("OTEL_ENABLED=false")
    endpoint = str(settings.otel_exporter_otlp_endpoint or "")
    if not endpoint.startswith("http"):
        return "misconfigured", "OTEL_EXPORTER_OTLP_ENDPOINT must be an http(s) URL"
    if not _installed("opentelemetry.exporter.otlp.proto.http.trace_exporter"):
        return "misconfigured", "install the OpenTelemetry OTLP exporter"
    return "ok", f"exporter configured for {endpoint} (no network probe)"


def _check_dagster(settings: Settings) -> Status:
    if not settings.enable_tier1_schedules and not settings.enable_review_sla_sensor:
        return _disabled("ENABLE_* automation flags are false")
    if not _installed("dagster"):
        return "misconfigured", "run `uv sync --extra orchestration`"
    return "ok", "flags set; start existing schedules with scripts/ops/enable_automation.ps1"


def _check_docker(settings: Settings, probe: bool) -> Status:
    needed = settings.persist_to_postgres or settings.sync_to_neo4j or settings.otel_enabled
    if not needed:
        return _disabled("no Docker-backed feature enabled")
    if not probe:
        return "config-ok", "Docker-backed features enabled (probe skipped)"
    docker = shutil.which("docker")
    if docker is None:
        return "misconfigured", "docker CLI is not on PATH"
    try:
        compose = subprocess.run(  # noqa: S603 - PATH-resolved docker with fixed arguments
            [docker, "compose", "config", "--quiet"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            cwd=PROJECT_ROOT,
        )
        if compose.returncode != 0:
            return "misconfigured", (compose.stderr or "invalid docker-compose.yml").strip()[:200]
        daemon = subprocess.run(  # noqa: S603 - PATH-resolved docker with fixed arguments
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            cwd=PROJECT_ROOT,
        )
        if daemon.returncode != 0:
            return "unreachable", (daemon.stderr or "Docker daemon not running").strip()[:200]
    except (OSError, subprocess.SubprocessError) as exc:
        return "unreachable", f"{type(exc).__name__}: {exc}"
    return "ok", f"compose config valid; Docker {daemon.stdout.strip()}"


def _probe_llm(
    settings: Settings, probe: bool, chat: bool, config_state: str, detail: str
) -> Status:
    if config_state == "disabled":
        return "skipped", detail
    if config_state == "misconfigured":
        return "skipped", detail
    if not probe:
        return "config-ok", "OpenRouter configured (probe skipped)"

    key = settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else ""
    url = f"{settings.openrouter_base_url.rstrip('/')}/models"
    try:
        with httpx.Client(timeout=settings.openrouter_timeout_seconds) as client:
            response = client.get(url, headers={"Authorization": f"Bearer {key}"})
    except Exception as exc:
        return "unreachable", f"{type(exc).__name__}: {exc}"
    if response.status_code != 200:
        return "unreachable", f"GET /models returned HTTP {response.status_code}"

    payload: Any = response.json()
    models = payload.get("data", payload) if isinstance(payload, dict) else payload
    ids = (
        {str(item.get("id") or "") for item in models if isinstance(item, dict)}
        if isinstance(models, list)
        else set()
    )
    pinned = str(settings.llm_model_snapshot).strip().lower()
    if ids and pinned not in ids:
        return "misconfigured", f"pinned model {settings.llm_model_snapshot} is not listed"
    result = f"GET /models OK; pinned model listed ({len(ids)} models)"

    if not chat:
        return "ok", result
    from ..ai.llm_openrouter import make_openrouter_client

    started = time.monotonic()
    try:
        client = make_openrouter_client(settings)
        completion = client.chat.completions.create(
            model=settings.llm_model_snapshot,
            messages=[{"role": "user", "content": "Reply with the single word: ok"}],
            max_completion_tokens=1,
        )
        str(completion.choices[0].message.content or "")
    except Exception as exc:
        return "unreachable", f"chat probe failed: {type(exc).__name__}: {exc}"
    return "ok", f"{result}; chat reply in {time.monotonic() - started:.2f}s"


def _report(label: str, status: Status) -> tuple[str, bool]:
    state, detail = status
    failed = state in {"unreachable", "misconfigured"}
    return f"{label:<20} {state:<13} {detail}", failed


def _do_preflight(settings: Settings, *, probe: bool = True, chat_probe: bool = False) -> int:
    """Print config analysis, then live probes; fail only on a real blocker."""
    llm_status = _check_llm(settings)
    checks: list[tuple[str, Callable[[], Status]]] = [
        ("data files", _check_data),
        ("postgres", lambda: _check_postgres(settings, probe)),
        ("neo4j", lambda: _check_graph(settings, probe)),
        ("llm / openrouter", lambda: llm_status),
        ("dashboard", lambda: _check_dashboard(settings)),
        ("dashboard token secret", lambda: _check_dashboard_token_secret(settings)),
        ("otel", lambda: _check_otel(settings)),
        ("dagster", lambda: _check_dagster(settings)),
    ]
    failed = False
    print("== mq preflight ==")
    for label, check in checks:
        line, is_failed = _report(label, check())
        print(line)
        failed = failed or is_failed

    print("== live probes ==")
    probes: list[tuple[str, Status]] = [
        ("docker / compose", _check_docker(settings, probe)),
        ("llm responsive", _probe_llm(settings, probe, chat_probe, *llm_status)),
    ]
    for label, status in probes:
        line, is_failed = _report(label, status)
        print(line)
        failed = failed or is_failed
    return EXIT_FAILURE if failed else EXIT_OK
