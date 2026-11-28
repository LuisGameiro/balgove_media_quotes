"""The dashboard works both as an imported module and as a Streamlit script."""

from __future__ import annotations

import runpy
from pathlib import Path

DASHBOARD_SCRIPT = Path(__file__).resolve().parents[3] / "src" / "media_quotes" / "dashboard.py"


def test_dashboard_script_namespace() -> None:
    namespace = runpy.run_path(str(DASHBOARD_SCRIPT), run_name="dashboard_script_test")
    assert callable(namespace["main"])
    assert callable(namespace["guidance"])


def test_dashboard_package_import() -> None:
    from media_quotes.dashboard import guidance

    assert callable(guidance)


def test_dashboard_refuses_to_render_without_password(monkeypatch) -> None:
    import pytest

    import media_quotes.dashboard as dashboard
    from media_quotes.config import Settings

    class Stop(Exception):
        pass

    class FakeSt:
        def __init__(self) -> None:
            self.messages: list[str] = []

        def set_page_config(self, **kwargs: object) -> None:
            pass

        def error(self, msg: str) -> None:
            self.messages.append(str(msg))

        def warning(self, msg: str) -> None:
            self.messages.append(str(msg))

        def stop(self) -> None:
            raise Stop

    fake = FakeSt()
    monkeypatch.setattr(dashboard, "st", fake)
    with pytest.raises(Stop):
        dashboard.main(settings=Settings(_env_file=None, dashboard_password=None))
    assert fake.messages and "DASHBOARD_PASSWORD" in fake.messages[0]


def test_dashboard_refuses_to_render_without_token_secret(monkeypatch) -> None:
    import pytest
    from pydantic import SecretStr

    import media_quotes.dashboard as dashboard
    from media_quotes.config import Settings

    class Stop(Exception):
        pass

    class FakeSt:
        def __init__(self) -> None:
            self.messages: list[str] = []

        def set_page_config(self, **kwargs: object) -> None:
            pass

        def error(self, msg: str) -> None:
            self.messages.append(str(msg))

        def stop(self) -> None:
            raise Stop

    fake = FakeSt()
    monkeypatch.setattr(dashboard, "st", fake)
    monkeypatch.delenv("DASHBOARD_TOKEN_SECRET", raising=False)
    settings = Settings(
        _env_file=None,
        dashboard_password=SecretStr("password-is-set"),
        dashboard_token_secret=None,
    )
    with pytest.raises(Stop):
        dashboard.main(settings=settings)
    assert fake.messages and "DASHBOARD_TOKEN_SECRET" in fake.messages[0]


def test_dashboard_script_starts_main_when_run_directly(monkeypatch) -> None:
    import importlib
    from types import SimpleNamespace

    import pytest

    from media_quotes.config import Settings

    class Stop(Exception):
        pass

    class FakeSt:
        def set_page_config(self, **kwargs: object) -> None:
            pass

        def error(self, msg: str) -> None:
            raise Stop

    real_import_module = importlib.import_module

    def fake_import_module(name: str, package: str | None = None):
        if name == "streamlit":
            return FakeSt()
        if name == "media_quotes.config":
            return SimpleNamespace(
                get_settings=lambda: Settings(_env_file=None, dashboard_password=None),
                DEFAULT_TOPIC_ID="ukraine-war",
            )
        return real_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import_module)
    with pytest.raises(Stop):
        runpy.run_path(str(DASHBOARD_SCRIPT), run_name="__main__")


def test_database_summary_imports_engine_when_run_as_script(monkeypatch) -> None:
    from unittest.mock import MagicMock

    from sqlalchemy.exc import SQLAlchemyError

    import media_quotes.db.engine as db_engine
    from media_quotes.config import Settings

    engine = MagicMock()
    engine.connect.side_effect = SQLAlchemyError("unreachable")
    monkeypatch.setattr(db_engine, "create_db_engine_from_url", lambda url, **_kwargs: engine)
    settings = Settings(_env_file=None)
    namespace = runpy.run_path(str(DASHBOARD_SCRIPT), run_name="dashboard_script_test")
    namespace["database_summary"].__globals__["get_settings"] = lambda: settings
    assert namespace["database_summary"](settings) == {"error": "SQLAlchemyError"}


def test_database_summary_passes_hashable_url_to_db_counts(monkeypatch) -> None:
    import media_quotes.dashboard as dashboard
    from media_quotes.config import Settings

    seen: list[str] = []

    def fake_counts(url: str) -> dict[str, int]:
        seen.append(url)
        return {"sources": 1}

    monkeypatch.setattr(dashboard, "_db_counts_cached", fake_counts)
    settings = Settings(_env_file=None)
    monkeypatch.setattr(dashboard, "get_settings", lambda: settings)
    assert dashboard.database_summary(settings) == {"sources": 1}
    assert seen == [settings.database_url_value]
