import pytest
from pydantic import SecretStr, ValidationError

from media_quotes.config import PROJECT_ROOT, Settings, get_settings, unknown_setting_env_vars


def test_env_file_is_anchored_to_project_root():
    assert Settings.model_config.get("env_file") == str(PROJECT_ROOT / ".env")


def test_defaults_are_safe(monkeypatch):
    monkeypatch.delenv("LOG_JSON", raising=False)
    settings = Settings(_env_file=None)
    assert settings.otel_enabled is False
    assert settings.digest_dir.name == "digests"
    assert settings.digest_dir.is_absolute()
    assert "psycopg" in settings.database_url_value


def test_neo4j_uri_rejects_inline_credentials():
    with pytest.raises(ValidationError, match="must not contain credentials"):
        Settings(_env_file=None, neo4j_uri="bolt://neo4j:hunter2@db:7687")


def test_report_window_must_be_positive():
    with pytest.raises(ValidationError, match="report_window_days"):
        Settings(_env_file=None, report_window_days=0)


def test_multi_host_defaults_off(monkeypatch):
    monkeypatch.delenv("MULTI_HOST", raising=False)
    assert Settings(_env_file=None).multi_host is False


def test_multi_host_env_override(monkeypatch):
    monkeypatch.setenv("MULTI_HOST", "true")
    assert Settings(_env_file=None).multi_host is True
    assert Settings(_env_file=None, multi_host=False).multi_host is False


def test_log_json_env_override(monkeypatch):
    monkeypatch.setenv("LOG_JSON", "false")
    settings = Settings(_env_file=None)
    assert settings.log_json is False


def test_database_url_is_secret():
    settings = Settings(_env_file=None, database_url="sqlite://")
    assert "sqlite://" not in repr(settings.database_url)
    assert settings.database_url_value == "sqlite://"


def test_database_url_is_derived_from_postgres_settings():
    value = "p@ss word"
    settings = Settings(
        _env_file=None,
        postgres_user="reader",
        postgres_password=value,
        postgres_db="quotes",
    )
    assert settings.database_url_value == (
        "postgresql+psycopg://reader:p%40ss%20word@127.0.0.1:5432/quotes"
    )


def test_database_url_uses_configured_host_and_port():
    settings = Settings(
        _env_file=None,
        postgres_host="db.internal",
        postgres_port=5544,
        postgres_password=SecretStr("secret"),
    )
    assert settings.database_url_value == ("postgresql+psycopg://news:secret@db.internal:5544/news")


def test_explicit_database_url_wins_over_postgres_settings():
    settings = Settings(_env_file=None, database_url="sqlite://", postgres_user="other")
    assert settings.database_url_value == "sqlite://"


def test_persistence_rejects_unconfigured_default_password():
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD must be set"):
        Settings(_env_file=None, persist_to_postgres=True)
    with pytest.raises(ValidationError, match="POSTGRES_PASSWORD must be set"):
        Settings(_env_file=None, persist_to_postgres=True, postgres_host="db.internal")

    configured = Settings(
        _env_file=None,
        persist_to_postgres=True,
        postgres_password=SecretStr("configured"),
    )
    assert configured.persist_to_postgres is True

    explicitly_local = Settings(
        _env_file=None,
        persist_to_postgres=True,
        postgres_password=SecretStr("news"),
    )
    assert explicitly_local.persist_to_postgres is True

    explicit_url = Settings(
        _env_file=None,
        persist_to_postgres=True,
        database_url="postgresql+psycopg://user:secret@db.example/news",
    )
    assert explicit_url.persist_to_postgres is True


def test_postgres_runtime_settings_are_bounded():
    settings = Settings(
        _env_file=None,
        postgres_connect_timeout=7,
        postgres_statement_timeout_ms=1234,
        postgres_pool_size=2,
        postgres_pool_max_overflow=3,
    )
    assert settings.postgres_connect_timeout == 7
    assert settings.postgres_statement_timeout_ms == 1234
    assert settings.postgres_pool_size == 2
    assert settings.postgres_pool_max_overflow == 3
    with pytest.raises(ValidationError):
        Settings(_env_file=None, postgres_connect_timeout=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, postgres_statement_timeout_ms=-1)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, postgres_port=70000)


def test_dec10_licence_limits_defaults():
    settings = Settings(_env_file=None)
    assert settings.max_quote_words == 60


def test_dec10_limits_accept_environment_override(monkeypatch):
    monkeypatch.setenv("MAX_QUOTE_WORDS", "12")
    settings = Settings(_env_file=None)
    assert settings.max_quote_words == 12
    assert settings.batch_model_snapshot == ""


def test_openrouter_max_completion_tokens_default_and_bounds(monkeypatch):
    assert Settings(_env_file=None).openrouter_max_completion_tokens == 4000
    monkeypatch.setenv("OPENROUTER_MAX_COMPLETION_TOKENS", "512")
    assert Settings(_env_file=None).openrouter_max_completion_tokens == 512
    with pytest.raises(ValidationError):
        Settings(_env_file=None, openrouter_max_completion_tokens=0)


@pytest.mark.parametrize("bad", ["null", "none", "NULL", "None"])
def test_null_and_none_model_snapshots_are_rejected(bad):
    with pytest.raises(ValidationError, match="must be pinned"):
        Settings(_env_file=None, batch_model_snapshot=bad)
    with pytest.raises(ValidationError, match="pinned"):
        Settings(
            _env_file=None,
            llm_provider="openrouter",
            openrouter_api_key=SecretStr("key"),
            llm_model_snapshot=bad,
        )
    with pytest.raises(ValidationError, match="pinned"):
        Settings(
            _env_file=None,
            llm_provider="openrouter",
            openrouter_api_key=SecretStr("key"),
            ai_judge_mode="shadow",
            ai_judge_model_snapshot=bad,
        )


def test_archive_article_limit_default_and_override(monkeypatch):
    assert Settings(_env_file=None).archive_article_limit == 10000
    monkeypatch.setenv("ARCHIVE_ARTICLE_LIMIT", "12")
    assert Settings(_env_file=None).archive_article_limit == 12
    with pytest.raises(ValidationError):
        Settings(_env_file=None, archive_article_limit=0)


def test_archive_fetch_rate_and_concurrency(monkeypatch):
    settings = Settings(_env_file=None)
    assert settings.archive_requests_per_second == 5.0
    assert settings.archive_fetch_concurrency == 4
    monkeypatch.setenv("ARCHIVE_REQUESTS_PER_SECOND", "8")
    monkeypatch.setenv("ARCHIVE_FETCH_CONCURRENCY", "6")
    updated = Settings(_env_file=None)
    assert updated.archive_requests_per_second == 8.0
    assert updated.archive_fetch_concurrency == 6
    with pytest.raises(ValidationError):
        Settings(_env_file=None, archive_fetch_concurrency=0)


def test_offline_copy_disables_every_live_inference_path():
    original = Settings(
        _env_file=None,
        llm_provider="openrouter",
        llm_model_snapshot="openai/gpt-4o-mini-2024-07-18",
        openrouter_api_key=SecretStr("placeholder"),
        translation_mode="translate",
        ai_judge_mode="decision",
        ai_judge_model_snapshot="judge-model-v1",
    )
    offline = original.offline_copy()
    assert (offline.llm_provider, offline.translation_mode, offline.ai_judge_mode) == (
        "local",
        "off",
        "off",
    )
    assert original.llm_provider == "openrouter"


def test_integration_env_follows_local_service_flags():
    from conftest import integration_env

    base = Settings(_env_file=None)
    assert integration_env(base) == {}
    enabled = base.model_copy(
        update={
            "persist_to_postgres": True,
            "sync_to_neo4j": True,
            "neo4j_password": SecretStr("local-only"),
        }
    )
    values = integration_env(enabled)
    assert values["RUN_NEO4J_INTEGRATION"] == "1"
    assert values["NEO4J_PASSWORD"] == enabled.neo4j_password_value
    assert values["MQ_TEST_DATABASE_URL"] == enabled.database_url_value


def test_batch_model_snapshot_rejects_placeholders():
    for value in ("unset", "latest", "UNSET"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, batch_model_snapshot=value)


def test_extraction_fallback_accepts_rendered_but_rejects_typos():
    assert (
        Settings(_env_file=None, extraction_fallback="rendered").extraction_fallback == "rendered"
    )
    with pytest.raises(ValidationError):
        Settings(_env_file=None, extraction_fallback="browser")


def test_unknown_setting_env_vars_flags_typos():
    env = {
        "EXTRACTION_FALLBACKS": "static",
        "EXTRACTION_FALLBACK": "off",
        "PATH": "/bin",
    }
    assert unknown_setting_env_vars(env) == ["EXTRACTION_FALLBACKS"]


def test_shared_session_factory_is_cached():
    from media_quotes.pipeline import _shared_session_factory

    url = "postgresql+psycopg://news:news@127.0.0.1:5432/news"
    assert _shared_session_factory(url) is _shared_session_factory(url)


def test_quote_within_limits_counts_words():
    settings = Settings(_env_file=None)
    assert settings.quote_within_limits(" ".join(["word"] * 60))
    assert not settings.quote_within_limits(" ".join(["word"] * 61))
    assert settings.quote_within_limits("r\u00e9sum\u00e9 test")


def test_neo4j_driver_limits_default_and_override():
    default = Settings(_env_file=None)
    assert default.neo4j_max_connection_pool_size == 50
    assert default.neo4j_connection_acquisition_timeout == 30.0
    assert default.neo4j_connection_timeout == 10.0

    configured = Settings(
        _env_file=None,
        neo4j_max_connection_pool_size=7,
        neo4j_connection_acquisition_timeout=12.5,
        neo4j_connection_timeout=3.5,
    )
    assert configured.neo4j_max_connection_pool_size == 7
    assert configured.neo4j_connection_acquisition_timeout == 12.5
    assert configured.neo4j_connection_timeout == 3.5
    with pytest.raises(ValidationError):
        Settings(_env_file=None, neo4j_max_connection_pool_size=0)


def test_neo4j_password_required_only_when_sync_enabled():
    supplied = SecretStr("secret")
    settings = Settings(_env_file=None)
    assert settings.neo4j_password is None
    assert settings.neo4j_password_value == ""  # safe for callers when sync is disabled
    assert (
        Settings(_env_file=None, neo4j_password=supplied).neo4j_password_value
        == supplied.get_secret_value()
    )

    with pytest.raises(ValidationError, match="NEO4J_PASSWORD is required"):
        Settings(_env_file=None, sync_to_neo4j=True)
    with pytest.raises(ValidationError, match="NEO4J_PASSWORD is required"):
        Settings(_env_file=None, sync_to_neo4j=True, neo4j_password=SecretStr(""))

    enabled = Settings(_env_file=None, sync_to_neo4j=True, neo4j_password=supplied)
    assert enabled.neo4j_password_value == supplied.get_secret_value()
    assert supplied.get_secret_value() not in repr(enabled.neo4j_password)


def test_get_settings_reflects_env_changes_between_calls(monkeypatch):
    monkeypatch.setenv("MAX_QUOTE_WORDS", "12")
    assert get_settings().max_quote_words == 12
    monkeypatch.setenv("MAX_QUOTE_WORDS", "21")
    assert get_settings().max_quote_words == 21


def test_dashboard_token_secret_is_optional_secret_from_env(monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN_SECRET", raising=False)
    assert Settings(_env_file=None).dashboard_token_secret is None
    # The CLI shares Settings, so no startup validation lives here.
    assert (
        Settings(_env_file=None, dashboard_password=SecretStr("pw")).dashboard_token_secret is None
    )

    monkeypatch.setenv("DASHBOARD_TOKEN_SECRET", "env-token-secret")
    settings = Settings(_env_file=None)
    assert settings.dashboard_token_secret is not None
    assert settings.dashboard_token_secret.get_secret_value() == "env-token-secret"
    assert "env-token-secret" not in repr(settings.dashboard_token_secret)
