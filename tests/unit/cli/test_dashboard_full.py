from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr
from streamlit.material_icon_names import ALL_MATERIAL_ICONS

import media_quotes.dashboard as dashboard
from media_quotes.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _empty_article_index(monkeypatch: Any) -> None:
    """Unit tests must never scan the real 20k-file blob cache."""
    monkeypatch.setattr(dashboard, "collected_articles_cached", lambda *_args, **_kwargs: [])


@pytest.fixture(autouse=True)
def _dashboard_token_secret(monkeypatch: Any) -> None:
    """Every view test builds Settings from the env; give them the required secret."""
    monkeypatch.setenv("DASHBOARD_TOKEN_SECRET", "test-token-secret")


class MockSt:
    """Mock Streamlit context for driving dashboard view execution."""

    def __init__(
        self,
        entered_password: str = "",
        authenticated: bool = True,
        button_clicks: dict[str, bool] | None = None,
        has_session_state: bool = True,
    ) -> None:
        if has_session_state:
            self.session_state: dict[str, Any] = {
                "authenticated": authenticated,
                "auth_time": time.time() if authenticated else 0.0,
            }
        self.sidebar = self
        self._entered = entered_password
        self._button_clicks = button_clicks or {}
        self.titles: list[str] = []
        self.infos: list[str] = []
        self.subheaders: list[str] = []
        self.captions: list[str] = []
        self.writes: list[Any] = []
        self.dataframes: list[Any] = []
        self.codes: list[str] = []
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.metrics: list[tuple[str, Any]] = []
        self.badges: list[str] = []
        self.charts: list[Any] = []
        self.tabs_created: list[str] = []
        self.markdowns: list[str] = []

    def __enter__(self) -> MockSt:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        pass

    def set_page_config(self, *a: Any, **kw: Any) -> None:
        pass

    def title(self, text: str) -> None:
        self.titles.append(text)

    def subheader(self, text: str) -> None:
        self.subheaders.append(text)

    def caption(self, text: str) -> None:
        self.captions.append(text)

    def info(self, text: str) -> None:
        self.infos.append(text)

    def write(self, *a: Any) -> None:
        self.writes.extend(a)

    def dataframe(self, data: Any, **kwargs: Any) -> None:
        self.dataframes.append(data)

    def code(self, text: str, language: str = "", **kwargs: Any) -> None:
        self.codes.append(text)

    def container(self, **kwargs: Any) -> MockSt:
        return self

    def metric(self, label: str, value: Any, delta: Any = None, **kwargs: Any) -> None:
        self.metrics.append((label, value))

    def badge(self, label: str, **kwargs: Any) -> None:
        self.badges.append(label)

    def bar_chart(self, data: Any, **kwargs: Any) -> None:
        self.charts.append(data)

    def area_chart(self, data: Any, **kwargs: Any) -> None:
        self.charts.append(data)

    def segmented_control(
        self, label: str, options: Any, default: Any = None, **kwargs: Any
    ) -> Any:
        return default

    def echarts_chart(self, spec: Any, **kwargs: Any) -> None:
        self.charts.append(spec)

    def checkbox(self, label: str, value: bool = False, **kwargs: Any) -> bool:
        return value

    def multiselect(self, label: str, options: Any, **kwargs: Any) -> list[Any]:
        return []

    def date_input(self, label: str, **kwargs: Any) -> tuple[Any, ...]:
        return ()

    def number_input(self, label: str, value: int = 0, **kwargs: Any) -> int:
        return value

    def tabs(self, names: list[str], **kwargs: Any) -> list[MockTab]:
        self.tabs_created = list(names)
        return [MockTab() for _ in names]

    def error(self, text: str) -> None:
        self.errors.append(text)

    def warning(self, text: str) -> None:
        self.warnings.append(text)

    def expander(self, name: str, **kwargs: Any) -> MockSt:
        return self

    def markdown(self, text: str) -> None:
        self.markdowns.append(text)

    def button(self, label: str, **kwargs: Any) -> bool:
        return self._button_clicks.get(label, False)

    def selectbox(self, label: str, options: list[str], index: int = 0, **kwargs: Any) -> str:
        return options[index] if options else ""

    def text_input(self, label: str, type: str = "", **kwargs: Any) -> str:
        return self._entered

    def form(self, name: str) -> MockSt:
        return self

    def form_submit_button(self, label: str) -> bool:
        return True

    def stop(self) -> None:
        pass

    def rerun(self) -> None:
        pass


class MockTab(MockSt):
    """Tab container; all tabs render so every branch stays covered."""

    def __init__(self) -> None:
        super().__init__()
        self.open = True


def test_dashboard_full_authenticated_flow(tmp_path: Path, monkeypatch: Any) -> None:
    # Set up mock folders
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "audit-2026-11-20.json").write_text(
        json.dumps(
            {
                "topic_id": "ukraine-war",
                "provenance": "live_feed",
                "report_date": "2026-11-20",
                "coverage": [{"source_id": "reuters", "status": "blocked"}],
                "coverage_gaps": [{"reason": "quota"}],
                "review_queue": [{"quote_id": "Q1", "state": "pending"}],
            }
        ),
        encoding="utf-8",
    )

    digests_dir = tmp_path / "digests"
    digests_dir.mkdir(parents=True, exist_ok=True)
    (digests_dir / "2026-11-20.md").write_text("# Digest 2026-11-20\nContent", encoding="utf-8")

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_content = '{"event": "start"}\n{"event": "done"}\n'
    (logs_dir / "run1.jsonl").write_text(log_content, encoding="utf-8")

    topics_dir = tmp_path / "topics"
    topics_dir.mkdir(parents=True, exist_ok=True)
    (topics_dir / "ukraine-war.json").write_text("{}", encoding="utf-8")
    (topics_dir / "ai-policy.json").write_text("{}", encoding="utf-8")

    sources_csv = tmp_path / "sources.csv"
    sources_csv.write_text(
        "source_id,publication_name,tier,usable,access_mode,rights_status\n"
        "reuters,Reuters,1,false,fixture_replay,pending\n",
        encoding="utf-8",
    )

    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        audit_dir=audit_dir,
        digest_dir=digests_dir,
        logs_dir=logs_dir,
        topics_dir=topics_dir,
        sources_csv=REPO_ROOT / "data" / "sources.csv",
        persist_to_postgres=False,
    )

    mock_st = MockSt(authenticated=True, button_clicks={"Log Out": True})
    monkeypatch.setattr(dashboard, "st", mock_st)
    monkeypatch.setattr(
        dashboard,
        "collected_articles_cached",
        lambda *_args, **_kwargs: [
            {
                "source_id": "bbc",
                "published": "2026-11-20",
                "title": "Collected item",
                "url": "https://example.invalid/a",
                "run": "raw",
            }
        ],
    )

    dashboard.main(settings=settings)

    assert "Media quotes — operational dashboard" in mock_st.titles
    assert any("ukraine-war" in caption for caption in mock_st.captions)
    assert any(len(df) > 0 for df in mock_st.dataframes)
    assert len(mock_st.codes) > 0
    assert len(mock_st.metrics) == 5
    assert mock_st.tabs_created == [
        ":material/dashboard: Overview",
        ":material/description: Digests",
        ":material/format_quote: Quotes",
        ":material/article: Articles",
        ":material/public: Sources",
        ":material/database: Data",
        ":material/account_tree: Graphs",
        ":material/terminal: Logs",
    ]
    for label in mock_st.tabs_created:
        icon = re.match(r":material/([a-z0-9_]+):", label)
        assert icon is not None and icon.group(1) in ALL_MATERIAL_ICONS
    assert "Collected articles" in mock_st.subheaders
    assert any("collected overall" in caption for caption in mock_st.captions)
    assert mock_st.charts  # quotes-by-source bar chart
    assert any("pending" in str(label).lower() for label, _ in mock_st.metrics)
    assert mock_st.session_state["authenticated"] is False
    assert mock_st.session_state[dashboard.COOKIE_DISABLED_KEY] is True


def test_dashboard_login_submission(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )

    # 1. Incorrect password
    mock_st = MockSt(entered_password="wrongpassword", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st)
    dashboard.main(settings=settings)
    assert "Incorrect password." in mock_st.errors
    assert mock_st.session_state["authenticated"] is False

    # 2. Correct password
    mock_st = MockSt(entered_password="supersecretpassword123", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st)
    dashboard.main(settings=settings)
    assert mock_st.session_state["authenticated"] is True


def test_dashboard_locks_after_repeated_bad_passwords(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )
    mock_st = MockSt(entered_password="wrong", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st)
    for _ in range(6):
        dashboard.main(settings=settings)
    assert any("Too many attempts" in msg for msg in mock_st.errors)


def test_dashboard_no_session_state_fallback(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )
    # Incorrect password without session state
    mock_st1 = MockSt(entered_password="wrong", has_session_state=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st1)
    dashboard.main(settings=settings)
    assert any("Enter the dashboard password" in w for w in mock_st1.warnings)

    # Correct password without session state
    mock_st2 = MockSt(entered_password="supersecretpassword123", has_session_state=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st2)
    dashboard.main(settings=settings)
    assert "Media quotes — operational dashboard" in mock_st2.titles


def test_articles_tab_paginates(tmp_path: Path, monkeypatch: Any) -> None:
    class PageTwoSt(MockSt):
        def number_input(self, label: str, value: int = 0, **kwargs: Any) -> int:
            return 2

    rows = [
        {
            "source_id": "bbc",
            "published": "2026-11-20",
            "title": f"Item {index}",
            "url": f"https://example.invalid/{index}",
            "run": "raw",
        }
        for index in range(250)
    ]
    monkeypatch.setattr(dashboard, "collected_articles_cached", lambda *_args, **_kwargs: rows)
    mock_st = PageTwoSt()
    monkeypatch.setattr(dashboard, "st", mock_st)

    dashboard._render_articles(tmp_path / "blobs", [])

    assert len(mock_st.dataframes) == 1
    assert len(mock_st.dataframes[0]) == 50
    assert mock_st.dataframes[0][0]["title"] == "Item 200"
    assert any("Page 2 of 2" in caption and "201" in caption for caption in mock_st.captions)


def test_dashboard_helpers(tmp_path: Path, monkeypatch: Any) -> None:
    guidance = dashboard.guidance()
    assert "--server.address 127.0.0.1" in guidance
    assert dashboard.schema_summary(tmp_path / "nonexistent.sql") == []

    sql_file = tmp_path / "schema.sql"
    sql_file.write_text(
        "CREATE TABLE articles (\n"
        "    article_id UUID PRIMARY KEY,\n"
        "    title TEXT NOT NULL\n"
        ");\n"
        "CREATE TABLE quotes (\n"
        "    quote_id UUID PRIMARY KEY\n"
        ");\n",
        encoding="utf-8",
    )
    summary = dashboard.schema_summary(sql_file)
    assert "articles" in summary
    assert "quotes" in summary

    # Empty recent logs
    assert dashboard.recent_logs(tmp_path / "no_logs") == []
    # Empty digests
    assert dashboard.latest_digests(tmp_path / "no_digests") == []
    # Empty sources
    assert dashboard.registered_sources(tmp_path / "no_sources.csv") == []

    # With settings the dashboard uses the same authoritative resolver as the CLI.
    from media_quotes.registry import load_sources_csv

    row = next(
        item
        for item in load_sources_csv(Path(__file__).resolve().parents[3] / "data/sources.csv")
        if item.source_id == "guardian"
    )
    monkeypatch.setattr("media_quotes.cli.common._load_registry", lambda _settings: [row])
    resolved = dashboard.registered_sources(tmp_path / "no_sources.csv", settings=Settings())
    assert resolved[0]["source_id"] == "guardian"

    # Populated digests in topic subdirs
    digests_dir = tmp_path / "digests_sub"
    (digests_dir / "ukraine-war").mkdir(parents=True, exist_ok=True)
    (digests_dir / "ukraine-war" / "2026-11-20.md").write_text("# Digest", encoding="utf-8")
    digests = dashboard.latest_digests(digests_dir, topic_id="ukraine-war")
    assert len(digests) == 1
    assert "2026-11-20" in digests[0][0]


def test_topic_without_artifacts_never_shows_other_topics(tmp_path: Path) -> None:
    digests_dir = tmp_path / "digests"
    digests_dir.mkdir()
    (digests_dir / "2026-11-20.md").write_text("# root", encoding="utf-8")
    assert dashboard.latest_digests(digests_dir, topic_id="ai-policy") == []

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    (audit_dir / "audit-2026-11-20.json").write_text("{}", encoding="utf-8")
    assert dashboard._latest_audit(audit_dir, topic_id="ai-policy") == {}


def test_dashboard_modes_and_postgres(tmp_path: Path, monkeypatch: Any) -> None:
    # 1. Test live Postgres + OpenRouter mode description
    cfg_live = Settings(
        _env_file=None,
        dashboard_password=SecretStr("pass123"),
        persist_to_postgres=True,
        postgres_password=SecretStr("test-password"),
        llm_provider="openrouter",
        openrouter_api_key=SecretStr("sk-openrouter-key-12345678901234567890"),
        llm_model_snapshot="openai/gpt-4o-mini-2024-07-18",
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )
    mock_st1 = MockSt(authenticated=True)
    monkeypatch.setattr(dashboard, "st", mock_st1)
    monkeypatch.setattr(dashboard, "database_summary", lambda s: {"sources": 10, "quotes": 50})
    dashboard.main(settings=cfg_live)
    assert any("live Postgres + OpenRouter" in badge for badge in mock_st1.badges)

    # 2. Test Postgres persistent mode description with DB error
    cfg_pg = Settings(
        _env_file=None,
        dashboard_password=SecretStr("pass123"),
        persist_to_postgres=True,
        postgres_password=SecretStr("test-password"),
        llm_provider="local",
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )
    mock_st2 = MockSt(authenticated=True)
    monkeypatch.setattr(dashboard, "st", mock_st2)
    monkeypatch.setattr(dashboard, "database_summary", lambda s: {"error": "ConnectionRefused"})
    dashboard.main(settings=cfg_pg)
    assert any("Postgres persistent" in badge for badge in mock_st2.badges)
    assert any("ConnectionRefused" in str(w) for w in mock_st2.writes)

    # 3. Test Postgres persistent with empty counts
    mock_st3 = MockSt(authenticated=True)
    monkeypatch.setattr(dashboard, "st", mock_st3)
    monkeypatch.setattr(dashboard, "database_summary", lambda s: {})
    dashboard.main(settings=cfg_pg)
    assert any("no counts were returned" in str(w) for w in mock_st3.writes)


def test_dashboard_st_none(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(dashboard, "st", None)
    dashboard.main()
    captured = capsys.readouterr()
    assert "Dashboard not launched in blocked mode" in captured.out


def _sign(message: str, key: str) -> str:
    return hmac.new(key.encode("utf-8"), message.encode("ascii"), hashlib.sha256).hexdigest()


def _decode_payload(encoded: str) -> Any:
    return json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))


def _v1_token(password: str, expiry: float) -> str:
    """Old password-derived token; no version and no password binding."""
    payload = json.dumps({"exp": expiry, "nonce": "legacy"}, separators=(",", ":"))
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{encoded}.{_sign(encoded, password)}"


def test_auth_token_v2_verifies_only_with_correct_secret_and_password(monkeypatch: Any) -> None:
    password, secret = "secret", "token-secret"
    token = dashboard._make_auth_token(password, secret)
    encoded, signature = token.split(".", 1)
    payload = _decode_payload(encoded)

    assert dashboard._verify_auth_token(token, password, secret)
    assert payload["v"] == 2
    assert payload["nonce"]
    assert payload["auth"] == _sign(password, secret)  # HMAC(key=secret, msg=password)
    assert signature == _sign(encoded, secret)

    assert not dashboard._verify_auth_token(token, password, "wrong-secret")
    assert not dashboard._verify_auth_token(token, "wrong-password", secret)
    assert not dashboard._verify_auth_token("not-a-token", password, secret)

    now = time.time()
    monkeypatch.setattr(dashboard.time, "time", lambda: now + 8 * 24 * 60 * 60)
    assert not dashboard._verify_auth_token(token, password, secret)


def test_auth_token_rejects_legacy_shape_and_tampering() -> None:
    password, secret = "secret", "token-secret"
    now = time.time()
    assert not dashboard._verify_auth_token(
        _v1_token(password, now + 7 * 24 * 60 * 60), password, secret
    )

    encoded, _ = dashboard._make_auth_token(password, secret).split(".", 1)
    payload = _decode_payload(encoded)
    payload["auth"] = "0" * 64  # valid signature, broken password binding
    tampered = (
        base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    assert not dashboard._verify_auth_token(
        f"{tampered}.{_sign(tampered, secret)}", password, secret
    )
    assert not dashboard._verify_auth_token(f"{encoded}.{'0' * 64}", password, secret)
    assert not dashboard._verify_auth_token(_v1_token(password, now - 1), password, secret)


def test_auth_token_fails_closed_on_non_ascii_input() -> None:
    # A hostile cookie must never raise out of the auth gate.
    assert dashboard._verify_auth_token("café.signature", "secret", "token-secret") is False
    assert dashboard._verify_auth_token("encoded.café", "secret", "token-secret") is False
    assert dashboard._verify_auth_token("☃", "secret", "token-secret") is False
    assert dashboard._verify_auth_token("a.b.c", "secret", "token-secret") is False


def test_log_event_parses_json_and_keeps_bad_lines() -> None:
    assert dashboard.log_event('{"event": "start", "level": "info"}') == {
        "event": "start",
        "level": "info",
    }
    assert dashboard.log_event("not-json") == {"event": "not-json", "raw": True}


def test_remember_me_cookie_does_not_reset_existing_auth_window() -> None:
    password = "secret"  # noqa: S105 - test credential
    token_secret = "token-secret"  # noqa: S105 - test credential
    token = dashboard._make_auth_token(password, token_secret)
    state = {"authenticated": True, "auth_time": 100.0}

    assert dashboard._seed_cookie_auth(state, token, 200.0, password, token_secret) is False
    assert state["auth_time"] == 100.0


def test_safe_neo4j_uri_removes_inline_credentials() -> None:
    assert dashboard._safe_neo4j_uri("bolt://neo4j:hunter2@db:7687") == "bolt://db:7687"


def test_session_active_uses_eight_hour_auth_time_window() -> None:
    now = time.time()
    assert dashboard._session_active({"authenticated": True, "auth_time": now - 10}, now)
    assert not dashboard._session_active(
        {"authenticated": True, "auth_time": now - dashboard.AUTH_TTL_SECONDS - 1}, now
    )
    assert not dashboard._session_active({"authenticated": True}, now)
    assert not dashboard._session_active({"authenticated": False, "auth_time": now}, now)


def test_expired_session_logs_out(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        logs_dir=tmp_path / "logs",
        audit_dir=tmp_path / "audit",
    )
    mock_st = MockSt(authenticated=True)
    mock_st.session_state["auth_time"] = time.time() - dashboard.AUTH_TTL_SECONDS - 1
    monkeypatch.setattr(dashboard, "st", mock_st)

    dashboard.main(settings=settings)
    assert mock_st.session_state["authenticated"] is False
    assert "auth_time" not in mock_st.session_state
    assert any("Login" in title for title in mock_st.titles)
    assert "Media quotes — operational dashboard" not in mock_st.titles


def test_expired_session_reauthenticates_from_remember_cookie(
    tmp_path: Path, monkeypatch: Any
) -> None:
    password = "supersecretpassword123"  # noqa: S105 - test credential
    token_secret = "test-token-secret"  # noqa: S105 - test credential
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr(password),
        dashboard_token_secret=SecretStr(token_secret),
        logs_dir=tmp_path / "logs",
        audit_dir=tmp_path / "audit",
    )
    mock_st = MockSt(authenticated=True)
    stale_auth_time = time.time() - dashboard.AUTH_TTL_SECONDS - 1
    mock_st.session_state["auth_time"] = stale_auth_time
    mock_st.session_state[dashboard.COOKIE_BRIDGE_KEY] = {
        "token": dashboard._make_auth_token(password, token_secret)
    }
    monkeypatch.setattr(dashboard, "st", mock_st)

    dashboard.main(settings=settings)

    assert mock_st.session_state["authenticated"] is True
    assert mock_st.session_state["auth_time"] > stale_auth_time
    assert "Media quotes — operational dashboard" in mock_st.titles
    assert "Media quotes — Login" not in mock_st.titles


def test_two_sessions_do_not_share_lockout(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        logs_dir=tmp_path / "logs",
        audit_dir=tmp_path / "audit",
    )
    # Viewer A exhausts the five-attempt lockout in its own session.
    locked_viewer = MockSt(entered_password="wrong", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", locked_viewer)
    for _ in range(5):
        dashboard.main(settings=settings)
    assert any("Too many attempts" in msg for msg in locked_viewer.errors)
    assert locked_viewer.session_state["auth_attempts"] == 5
    assert locked_viewer.session_state["auth_locked_until"] > time.time()

    # Viewer B has an independent session and can still authenticate.
    fresh_viewer = MockSt(entered_password="supersecretpassword123", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", fresh_viewer)
    dashboard.main(settings=settings)
    assert fresh_viewer.session_state["authenticated"] is True
    assert fresh_viewer.session_state["auth_attempts"] == 0
    assert fresh_viewer.errors == []

    # Viewer A remains locked out.
    monkeypatch.setattr(dashboard, "st", locked_viewer)
    dashboard.main(settings=settings)
    assert any("Too many attempts" in msg for msg in locked_viewer.errors)
    assert locked_viewer.session_state["authenticated"] is False

    # Once the lockout expires, wrong passwords start counting from zero again.
    locked_viewer.session_state["auth_locked_until"] = time.time() - 1
    dashboard.main(settings=settings)
    assert locked_viewer.session_state["auth_attempts"] == 1
    assert locked_viewer.session_state["auth_locked_until"] == 0.0
    dashboard.main(settings=settings)
    assert locked_viewer.session_state["auth_attempts"] == 2
    assert locked_viewer.session_state["auth_locked_until"] == 0.0


def test_success_resets_attempts_in_the_same_session(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        logs_dir=tmp_path / "logs",
        audit_dir=tmp_path / "audit",
    )
    mock_st = MockSt(entered_password="wrong", authenticated=False)  # noqa: S106
    monkeypatch.setattr(dashboard, "st", mock_st)
    dashboard.main(settings=settings)
    assert mock_st.session_state["auth_attempts"] == 1

    mock_st._entered = "supersecretpassword123"
    dashboard.main(settings=settings)
    assert mock_st.session_state["authenticated"] is True
    assert mock_st.session_state["auth_attempts"] == 0
    assert mock_st.session_state["auth_locked_until"] == 0.0


def test_redact_scrubs_non_string_objects() -> None:
    from media_quotes.observability import _redact

    error = RuntimeError("upstream failed: Bearer abcd1234efgh5678")
    redacted = _redact({"error": error})
    assert "abcd1234efgh5678" not in str(redacted)
    assert "[REDACTED_SECRET]" in str(redacted)

    # Plain scalars keep their original type and value.
    assert _redact(7) == 7
    assert _redact(1.5) == 1.5
    assert _redact(True) is True
    assert _redact(None) is None


def test_graph_projection_summary_closes_driver_on_success_and_failure(
    monkeypatch: Any,
) -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.queries: list[str] = []

        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

        def run(self, query: str) -> Any:
            self.queries.append(query)
            key = "node_count" if "count(n)" in query else "rel_count"
            return SimpleNamespace(data=lambda: [{key: 7}])

    class FakeDriver:
        def __init__(self) -> None:
            self.closed = 0
            self.sessions: list[FakeSession] = []

        def close(self) -> None:
            self.closed += 1

        def session(self, database: str | None = None) -> FakeSession:
            session = FakeSession()
            self.sessions.append(session)
            return session

    settings = Settings(_env_file=None, sync_to_neo4j=True, neo4j_password=SecretStr("secret"))
    good = FakeDriver()
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _: good)
    monkeypatch.setattr(
        "media_quotes.graph.graph_session", lambda driver, database: driver.session(database)
    )
    monkeypatch.setattr("media_quotes.graph.graph_connectivity_error", lambda _: None)
    monkeypatch.setattr("media_quotes.graph.fetch_sync_metadata", lambda _: {})

    result = dashboard.graph_projection_summary(settings)
    assert result["status"] == "connected"
    assert result["node_count"] == 7
    assert "MATCH ()-[r]->()" in good.sessions[0].queries[1]
    assert good.closed == 1

    bad = FakeDriver()
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _: bad)

    def fail_metadata(_session: object) -> object:
        raise RuntimeError("metadata failed")

    monkeypatch.setattr("media_quotes.graph.fetch_sync_metadata", fail_metadata)
    failed = dashboard.graph_projection_summary(settings)
    assert failed["status"] == "error"
    assert bad.closed == 1


def test_graph_views_collects_all_projections_and_closes_driver(monkeypatch: Any) -> None:
    from media_quotes import graph as graph_module
    from media_quotes.config import Settings

    class FakeSession:
        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

    class FakeDriver:
        def __init__(self) -> None:
            self.closed = 0

        def close(self) -> None:
            self.closed += 1

    driver = FakeDriver()
    monkeypatch.setattr(graph_module, "get_driver", lambda _: driver)
    monkeypatch.setattr(graph_module, "graph_connectivity_error", lambda _: None)
    monkeypatch.setattr(graph_module, "graph_session", lambda _driver, _db: FakeSession())
    monkeypatch.setattr(graph_module, "fetch_sync_metadata", lambda _: {"error_count": 0})
    monkeypatch.setattr(
        graph_module, "fetch_cross_tier_divergence", lambda _s, **_kw: [{"tier": 1}]
    )
    monkeypatch.setattr(
        graph_module, "fetch_graphrag_subgraph", lambda _s, **_kw: [{"quote_id": "Q-1"}]
    )
    monkeypatch.setattr(
        graph_module, "fetch_speaker_timeline", lambda _s, _name, **_kw: [{"speaker": "Jane"}]
    )
    monkeypatch.setattr(
        graph_module, "fetch_supersession_lineage", lambda _s, _q: {"quote_id": "Q-1"}
    )

    result = dashboard.graph_views(
        Settings(_env_file=None),
        "ukraine-war",
        speaker="Jane",
        quote_id="Q-1",
        limit=3,
    )
    assert result["status"] == "connected"
    assert result["divergence"] == [{"tier": 1}]
    assert result["context"] == [{"quote_id": "Q-1"}]
    assert result["speaker"] == [{"speaker": "Jane"}]
    assert result["lineage"] == {"quote_id": "Q-1"}
    assert driver.closed == 1


def test_neo4j_error_shows_the_failure_detail(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("pass123"),
        sync_to_neo4j=True,
        neo4j_password=SecretStr("secret"),
        audit_dir=tmp_path / "audit",
        logs_dir=tmp_path / "logs",
    )
    mock_st = MockSt(authenticated=True)
    monkeypatch.setattr(dashboard, "st", mock_st)
    monkeypatch.setattr(
        dashboard,
        "graph_views",
        lambda *_args, **_kwargs: {"status": "error", "error": "authentication failed"},
    )

    dashboard.main(settings=settings)
    assert any("Graph status: error (authentication failed)" in w for w in mock_st.writes)


def test_graph_tab_reuses_loaded_result_between_reruns(monkeypatch: Any) -> None:
    mock_st = MockSt(authenticated=True)
    calls: list[int] = []

    def fake_graph_views(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        calls.append(1)
        return {"status": "error", "error": "boom"}

    monkeypatch.setattr(dashboard, "st", mock_st)
    monkeypatch.setattr(dashboard, "graph_views", fake_graph_views)
    settings = Settings(_env_file=None)

    dashboard._render_graph(settings, "ukraine-war")
    dashboard._render_graph(settings, "ukraine-war")

    assert len(calls) == 1
    assert any("Graph status: error (boom)" in text for text in mock_st.writes)


def test_db_counts_cache_key_is_a_sha256_digest(monkeypatch: Any) -> None:
    url = "postgresql://user:hunter2@db.example:5432/quotes"
    digest = dashboard._remember_db_url(url)
    assert digest == hashlib.sha256(url.encode()).hexdigest()
    assert "hunter2" not in digest

    seen: list[str] = []

    def fake_counts(real_url: str, **_kwargs: object) -> dict[str, int]:
        seen.append(real_url)
        return {"sources": 1}

    monkeypatch.setattr(dashboard, "_db_counts", fake_counts)
    monkeypatch.setattr(
        dashboard,
        "get_settings",
        lambda: Settings(_env_file=None, database_url=SecretStr(url)),
    )
    assert dashboard._db_counts_by_hash(digest) == {"sources": 1}
    assert seen == [url]
    assert dashboard._db_counts_by_hash("not-a-known-digest") == {"error": "DatabaseUrlMissing"}

    seen_keys: list[str] = []

    def record_key(key: str) -> dict[str, int]:
        seen_keys.append(key)
        return {"sources": 2}

    assert dashboard._make_db_counts_cached(record_key)(url) == {"sources": 2}
    assert seen_keys == [digest]


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar(self) -> Any:
        return self.value

    def scalar_one(self) -> Any:
        return self.value


class _FakeConnection:
    def __init__(self, estimate: Any = 123.0, fail_estimate: bool = False) -> None:
        self.estimate = estimate
        self.fail_estimate = fail_estimate
        self.statements: list[str] = []
        self.rollbacks = 0

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def execute(self, statement: Any) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        if "reltuples" in sql:
            if self.fail_estimate:
                raise RuntimeError("estimate failed")
            return _FakeResult(self.estimate)
        return _FakeResult(7)

    def rollback(self) -> None:
        self.rollbacks += 1


class _FakeEngine:
    def __init__(self, connection: _FakeConnection) -> None:
        self.connection = connection
        self.disposed = False

    def connect(self) -> _FakeConnection:
        return self.connection

    def dispose(self) -> None:
        self.disposed = True


def test_db_counts_uses_reltuples_estimate_with_count_fallback(monkeypatch: Any) -> None:
    from sqlalchemy.exc import SQLAlchemyError

    import media_quotes.db.engine as db_engine

    conn = _FakeConnection(estimate=123.0)
    engine = _FakeEngine(conn)
    monkeypatch.setattr(
        db_engine,
        "create_db_engine_from_url",
        lambda url, **_kwargs: engine,
    )

    assert dashboard._db_counts("postgresql://db/quotes") == {
        "sources": 7,
        "articles": 7,
        "quotes": 7,
        "pipeline_runs": 7,
        "audit_events": 123,
    }
    assert any("reltuples" in sql for sql in conn.statements)
    assert not any("count(*) FROM audit_events" in sql for sql in conn.statements)
    assert engine.disposed

    failing = _FakeConnection(estimate=None, fail_estimate=True)
    monkeypatch.setattr(
        db_engine,
        "create_db_engine_from_url",
        lambda url, **_kwargs: _FakeEngine(failing),
    )
    fallback = dashboard._db_counts("postgresql://db/quotes")
    assert fallback["audit_events"] == 7
    assert failing.rollbacks == 1
    assert any("count(*) FROM audit_events" in sql for sql in failing.statements)

    # Unknown estimate (-1) takes the same fallback path.
    unknown = _FakeConnection(estimate=-1.0)
    monkeypatch.setattr(
        db_engine,
        "create_db_engine_from_url",
        lambda url, **_kwargs: _FakeEngine(unknown),
    )
    assert dashboard._db_counts("postgresql://db/quotes")["audit_events"] == 7

    # Connection failures keep the error dict behaviour.
    class BrokenEngine:
        def connect(self) -> Any:
            raise SQLAlchemyError("unreachable")

        def dispose(self) -> None:
            pass

    monkeypatch.setattr(
        db_engine,
        "create_db_engine_from_url",
        lambda url, **_kwargs: BrokenEngine(),
    )
    assert dashboard._db_counts("postgresql://db/quotes") == {"error": "SQLAlchemyError"}


def test_overview_escapes_scraped_markdown(monkeypatch: Any) -> None:
    evil = "[x](https://evil.invalid)"
    mock_st = MockSt()
    monkeypatch.setattr(dashboard, "st", mock_st)
    dashboard._render_overview(
        {},
        [],
        [],
        0,
        0,
        [
            {
                "publication_date": "2026-11-20",
                "quote_text_original": evil,
                "source_name": evil,
                "article_url": evil,
            }
        ],
    )
    rendered = "\n".join(mock_st.markdowns)
    assert evil not in rendered
    assert r"\[x\]\(https://evil\.invalid\)" in rendered
    assert "https://evil.invalid)" not in rendered  # the hostile URL is not a live link

    # A valid URL still links, but its scraped label cannot inject markup.
    mock_st2 = MockSt()
    monkeypatch.setattr(dashboard, "st", mock_st2)
    dashboard._render_overview(
        {},
        [],
        [],
        0,
        0,
        [
            {
                "publication_date": "2026-11-20",
                "quote_text_original": "clean",
                "source_name": evil,
                "article_url": "https://ok.invalid/story",
            }
        ],
    )
    assert any(
        text == r"[\[x\]\(https://evil\.invalid\)](https://ok.invalid/story)"
        for text in mock_st2.markdowns
    )


def test_recent_logs_orders_by_mtime_and_includes_backfill_and_batch(tmp_path: Path) -> None:
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    for name, event, when in (
        ("run-1.jsonl", "run", 1_000),
        ("batch-2.jsonl", "batch", 2_000),
        ("backfill-3.jsonl", "backfill", 3_000),
    ):
        path = logs_dir / name
        path.write_text(json.dumps({"event": event}) + "\n", encoding="utf-8")
        os.utime(path, (when, when))
    # A directory matching *.jsonl must be skipped, not raise on open.
    (logs_dir / "locked.jsonl").mkdir()

    events = [json.loads(line)["event"] for line in dashboard.recent_logs(logs_dir)]
    assert events == ["backfill", "batch", "run"]


def test_unreadable_artifacts_are_skipped(tmp_path: Path, monkeypatch: Any) -> None:
    digests_dir = tmp_path / "digests"
    (digests_dir / "2026-11-20.md").mkdir(parents=True)  # unreadable digest "file"
    (digests_dir / "2026-11-19.md").write_text("# ok", encoding="utf-8")
    assert dashboard.latest_digests(digests_dir) == [("2026-11-19", "# ok")]

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    audit_path = audit_dir / "audit-2026-11-26.json"
    audit_path.write_text(
        json.dumps({"provenance": "live_feed", "report_date": "2026-11-26"}), encoding="utf-8"
    )
    real_stat = Path.stat

    def locked_stat(self: Path) -> os.stat_result:
        if self == audit_path:
            raise OSError("locked")
        return real_stat(self)

    monkeypatch.setattr(Path, "stat", locked_stat)
    assert dashboard._latest_audit(audit_dir) == {}


def test_refresh_clears_data_and_resource_caches(tmp_path: Path, monkeypatch: Any) -> None:
    class Cache:
        def __init__(self) -> None:
            self.cleared = 0

        def clear(self) -> None:
            self.cleared += 1

    class RefreshSt(MockSt):
        def __init__(self) -> None:
            super().__init__(button_clicks={"Refresh data": True})
            self.cache_data = Cache()
            self.cache_resource = Cache()

    mock_st = RefreshSt()
    monkeypatch.setattr(dashboard, "st", mock_st)
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("supersecretpassword123"),
        audit_dir=tmp_path / "audit",
        digest_dir=tmp_path / "digests",
        logs_dir=tmp_path / "logs",
        topics_dir=tmp_path / "topics",
        export_dir=tmp_path / "exports",
        sources_csv=REPO_ROOT / "data" / "sources.csv",
    )
    dashboard.main(settings=settings)
    assert mock_st.cache_data.cleared == 1
    assert mock_st.cache_resource.cleared == 1
