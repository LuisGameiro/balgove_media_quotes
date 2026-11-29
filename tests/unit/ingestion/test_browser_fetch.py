"""Tests for the opt-in browser page fetch (no real browser is launched)."""

from __future__ import annotations

import socket
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from media_quotes.exceptions import SourceNotPermitted
from media_quotes.ingestion.browser import BrowserPageFetcher
from media_quotes.source_configs import SourceConfig


@pytest.fixture(autouse=True)
def _global_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the browser's DNS validation offline and deterministic."""

    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def _config(*, enabled: bool = True) -> SourceConfig:
    return SourceConfig(
        source_id="reuters",
        source_name="Reuters",
        homepage_url="https://www.reuters.com",
        tier=1,
        cadence_hours=6,
        country_region="Global",
        source_type="independent",
        language="en",
        rights_status="license_held",
        access_mode="licensed_database",
        license_reference="LIC-BROWSER-1",
        discovery_method="sitemap",
        archive_start_date=date(2026, 10, 1),
        enabled=enabled,
    )


class _Aborted(Exception):
    """Simulates Playwright's failed navigation when route.abort() is called."""


class _FakeRoute:
    def __init__(self, url: str, page: _FakePage) -> None:
        self.request = SimpleNamespace(url=url)
        self._page = page

    def continue_(self) -> None:
        self._page.continued.append(str(self.request.url))

    def abort(self) -> None:
        self._page.aborted.append(str(self.request.url))
        raise _Aborted(f"aborted {self.request.url}")


class _FakePage:
    def __init__(self, html: str) -> None:
        self._html = html
        self.visited: list[str] = []
        self.url = "https://www.reuters.com/"
        self._routes: list[Any] = []
        self.continued: list[str] = []
        self.aborted: list[str] = []

    def route(self, _pattern: str, handler: Any) -> None:
        self._routes.append(handler)

    def _request(self, url: str) -> None:
        for handler in self._routes:
            handler(_FakeRoute(url, self))

    def goto(self, url: str, **_kwargs: Any) -> Any:
        self.visited.append(url)
        self.url = url
        return SimpleNamespace(status=200)

    def wait_for_load_state(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def content(self) -> str:
        return self._html


class _FakeLaunch:
    def __init__(self, context: Any, record: dict[str, Any] | None = None) -> None:
        def launch(**kwargs: Any) -> Any:
            if record is not None:
                record.update(kwargs)
            return context

        self.chromium = SimpleNamespace(launch_persistent_context=launch)

    def __enter__(self) -> _FakeLaunch:
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None


def _fake_launch(
    page: _FakePage, state: dict[str, bool], record: dict[str, Any] | None = None
) -> Any:
    context = SimpleNamespace(
        pages=[page],
        new_page=lambda: page,
        close=lambda: state.update(closed=True),
    )
    return _FakeLaunch(context, record)


def test_browser_fetcher_returns_html_and_rejects_other_hosts(tmp_path: Path) -> None:
    page = _FakePage("<html><body>world links</body></html>")
    state = {"closed": False}
    url = "https://www.reuters.com/sitemap/2026-10/01/1/"

    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _fake_launch(page, state),
        delay_seconds=0,
    ) as fetcher:
        assert fetcher.fetch(url) == b"<html><body>world links</body></html>"
        with pytest.raises(ValueError, match="not registered"):
            fetcher.fetch("https://evil.example/sitemap/2026-10/01/1/")
        with pytest.raises(ValueError, match="https"):
            fetcher.fetch("http://www.reuters.com/sitemap/2026-10/01/1/")

    assert page.visited == [url]
    assert state["closed"] is True


def test_browser_extra_hosts_are_permitted_in_fetch_and_route_guard(tmp_path: Path) -> None:
    """content/redirect hosts passed by the backfill are allowed like HTTP fetches."""
    page = _FakePage("<html><body>cdn content</body></html>")
    state = {"closed": False}
    url = "https://cdn.example.com/sitemap/2026-10/01/1/"
    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        extra_hosts=frozenset({"cdn.example.com"}),
        launch=lambda: _fake_launch(page, state),
        delay_seconds=0,
    ) as fetcher:
        assert fetcher.fetch(url) == b"<html><body>cdn content</body></html>"
        page._request("https://cdn.example.com/track.js")
        with pytest.raises(ValueError, match="not registered"):
            fetcher.fetch("https://evil.example/sitemap")

    assert "https://cdn.example.com/track.js" in page.continued
    assert state["closed"] is True


def test_browser_uses_bundled_chromium_without_a_channel(tmp_path: Path) -> None:
    """Production images ship Playwright's browser, not a system Chrome channel."""
    page = _FakePage("<html>ok</html>")
    state = {"closed": False}
    launch_kwargs: dict[str, Any] = {}
    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _fake_launch(page, state, launch_kwargs),
        delay_seconds=0,
    ) as fetcher:
        fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/")

    assert "channel" not in launch_kwargs
    assert launch_kwargs["user_data_dir"] == str(tmp_path)
    assert state["closed"] is True


@pytest.mark.parametrize(
    "target",
    ["https://evil.example/sitemap", "http://www.reuters.com/sitemap"],
)
def test_browser_fetcher_rejects_a_redirect_outside_the_allowlist(
    tmp_path: Path, target: str
) -> None:
    page = _FakePage("<html>redirected</html>")
    state = {"closed": False}

    def goto(url: str, **_kwargs: Any) -> Any:
        page.visited.append(url)
        page.url = target  # Playwright's final URL differs from the requested one
        return SimpleNamespace(status=200)

    page.goto = goto  # type: ignore[method-assign]
    with (
        BrowserPageFetcher(
            _config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _fake_launch(page, state),
            delay_seconds=0,
        ) as fetcher,
        pytest.raises(RuntimeError, match="redirected to unapproved URL"),
    ):
        fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/")

    assert page.visited == ["https://www.reuters.com/sitemap/2026-10/01/1/"]
    assert state["closed"] is True


def test_browser_fetcher_aborts_cross_host_redirect_in_flight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A redirect to an unregistered host is aborted at request time, not just after goto."""
    import media_quotes.ingestion.browser as browser_module

    monkeypatch.setattr(browser_module.time, "sleep", lambda _seconds: None)
    page = _FakePage("<html>evil content</html>")
    state = {"closed": False}
    target = "https://evil.example/sitemap"

    def goto(url: str, **_kwargs: Any) -> Any:
        page.visited.append(url)
        page._request(url)  # initial navigation: allowed host is continued
        page.url = target
        page._request(target)  # redirect: unregistered host is aborted before body loads
        return SimpleNamespace(status=200)  # unreachable once aborted

    page.goto = goto  # type: ignore[method-assign]
    with (
        BrowserPageFetcher(
            _config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _fake_launch(page, state),
            delay_seconds=0,
        ) as fetcher,
        pytest.raises(RuntimeError, match="failed after"),
    ):
        fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/")

    assert "https://www.reuters.com/sitemap/2026-10/01/1/" in page.continued
    assert target in page.aborted
    assert state["closed"] is True


def test_browser_fetcher_aborts_same_host_insecure_or_nonstandard_subresources(
    tmp_path: Path,
) -> None:
    page = _FakePage("<html>ok</html>")
    state = {"closed": False}
    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _fake_launch(page, state),
        delay_seconds=0,
    ):
        page._request("https://www.reuters.com/sitemap/2026-10/01/1/")
        with pytest.raises(_Aborted):
            page._request("http://www.reuters.com/track.js")
        with pytest.raises(_Aborted):
            page._request("https://www.reuters.com:8443/track.js")

    assert "https://www.reuters.com/sitemap/2026-10/01/1/" in page.continued
    assert "http://www.reuters.com/track.js" in page.aborted
    assert "https://www.reuters.com:8443/track.js" in page.aborted


@pytest.mark.parametrize(
    "blocked",
    [
        _config(enabled=False),
        # SourceRegistryRow.usable already requires a licence; no extra browser gate.
        _config().model_copy(update={"license_reference": ""}),
    ],
)
def test_browser_fetcher_refuses_a_blocked_source(blocked: SourceConfig, tmp_path: Path) -> None:
    assert not blocked.to_registry_row().usable
    with pytest.raises(SourceNotPermitted, match="not permitted"):
        BrowserPageFetcher(blocked.to_registry_row(), profile_dir=tmp_path)


@pytest.mark.parametrize(
    ("url", "match"),
    [
        ("https://www.reuters.com:8443/sitemap/1/", "443"),
        ("https://user:pass@www.reuters.com/sitemap/1/", "credentials"),
        ("https://not-registered.example/sitemap/1/", "not registered"),
    ],
)
def test_browser_fetcher_rejects_unapproved_request_urls(
    tmp_path: Path, url: str, match: str
) -> None:
    page = _FakePage("<html>ok</html>")
    state = {"closed": False}
    with (
        BrowserPageFetcher(
            _config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _fake_launch(page, state),
            delay_seconds=0,
        ) as fetcher,
        pytest.raises(ValueError, match=match),
    ):
        fetcher.fetch(url)
    assert page.visited == []


def test_browser_fetcher_rejects_private_dns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def private_dns(host: str, port: int, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", private_dns)
    page = _FakePage("<html>ok</html>")
    state = {"closed": False}
    with (
        BrowserPageFetcher(
            _config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _fake_launch(page, state),
            delay_seconds=0,
        ) as fetcher,
        pytest.raises(ValueError, match="non-global IP"),
    ):
        fetcher.fetch("https://www.reuters.com/sitemap/1/")
    assert page.visited == []


def test_browser_fetcher_rejects_oversized_content(tmp_path: Path) -> None:
    page = _FakePage("<html>" + ("x" * 100) + "</html>")
    state = {"closed": False}
    with (
        BrowserPageFetcher(
            _config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _fake_launch(page, state),
            delay_seconds=0,
            max_bytes=10,
        ) as fetcher,
        pytest.raises(RuntimeError, match="too large"),
    ):
        fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/")


def _fake_browser_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, stuck: bool
) -> tuple[BrowserPageFetcher, list[float]]:
    """Build a fetcher whose Thread/Event never really wait, recording join deadlines."""
    import media_quotes.ingestion.browser as browser_module

    joins: list[float] = []

    class FakeEvent:
        def set(self) -> None:
            return None

        def wait(self, timeout: float | None = None) -> bool:
            return True

    class FakeThread:
        def __init__(self, target: Any = None, name: str = "", daemon: bool = False) -> None:
            return None

        def start(self) -> None:
            return None

        def join(self, timeout: float | None = None) -> None:
            joins.append(timeout if timeout is not None else -1.0)

        def is_alive(self) -> bool:
            return stuck

    monkeypatch.setattr(browser_module, "Event", FakeEvent)
    monkeypatch.setattr(browser_module, "Thread", FakeThread)
    return BrowserPageFetcher(_config().to_registry_row(), profile_dir=tmp_path), joins


def test_exit_waits_through_bounded_fetch_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    import media_quotes.ingestion.browser as browser_module

    fetcher, joins = _fake_browser_session(monkeypatch, tmp_path, stuck=False)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with fetcher:
            pass

    assert browser_module._SHUTDOWN_TIMEOUT_S > browser_module._FUTURE_TIMEOUT_S
    assert joins == [browser_module._SHUTDOWN_TIMEOUT_S]
    assert caught == []
    assert fetcher._thread is None  # normal cleanup unchanged


def test_exit_warns_when_worker_survives_shutdown_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.ingestion.browser as browser_module

    fetcher, joins = _fake_browser_session(monkeypatch, tmp_path, stuck=True)
    assert joins == []
    with pytest.warns(RuntimeWarning, match="browser worker thread still alive"), fetcher:
        pass

    assert joins == [browser_module._SHUTDOWN_TIMEOUT_S]
    assert fetcher._thread is None


def test_backfill_parser_accepts_browser_flag() -> None:
    from media_quotes.cli.app import _build_parser

    args = _build_parser().parse_args(["backfill", "--browser"])
    assert args.browser is True


def test_browser_fetcher_paces_navigations_with_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.ingestion.browser as browser_module

    sleeps: list[float] = []
    monkeypatch.setattr(browser_module.time, "sleep", lambda seconds: sleeps.append(seconds))
    page = _FakePage("<html>ok</html>")
    state = {"closed": False}
    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _fake_launch(page, state),
        delay_seconds=2.5,
    ) as fetcher:
        fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/")
    assert 2.5 in sleeps


def test_browser_future_timeout_exceeds_worst_case_worker_time() -> None:
    import media_quotes.ingestion.browser as browser_module

    worst_case = (
        browser_module._ATTEMPTS * (browser_module._NAV_TIMEOUT_S + browser_module._IDLE_TIMEOUT_S)
        + (browser_module._ATTEMPTS - 1) * browser_module._RECHALLENGE_SLEEP_S
        + browser_module._CONTENT_ATTEMPTS * browser_module._CONTENT_SLEEP_S
    )
    assert worst_case < browser_module._FUTURE_TIMEOUT_S


def test_browser_fetcher_retries_a_rechallenge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.ingestion import browser as browser_module

    monkeypatch.setattr(browser_module.time, "sleep", lambda _seconds: None)
    page = _FakePage("<html>ok</html>")
    attempts: list[int] = []

    def goto(url: str, **_kwargs: Any) -> Any:
        attempts.append(1)
        return SimpleNamespace(status=401 if len(attempts) == 1 else 200)

    page.goto = goto  # type: ignore[method-assign]
    state = {"closed": False}
    with BrowserPageFetcher(
        _config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _fake_launch(page, state),
        delay_seconds=0,
    ) as fetcher:
        assert fetcher.fetch("https://www.reuters.com/sitemap/2026-10/01/1/") == b"<html>ok</html>"
    assert len(attempts) == 2
