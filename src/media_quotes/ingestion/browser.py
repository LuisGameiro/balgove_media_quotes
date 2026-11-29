"""Opt-in real-browser page fetch for rights-gated sources.

The page's own JavaScript runs in Playwright's bundled Chromium; this module never injects
scripts or solves challenges. Playwright is an optional dependency group (``render``).

Playwright's sync API owns an event loop in its calling thread, so the browser lives in
a dedicated worker thread. Callers can then keep using ``asyncio.run`` normally.
"""

from __future__ import annotations

import time
import warnings
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ..exceptions import SourceNotPermitted
from .fetch import allowed_hosts_for, assert_url_permitted

if TYPE_CHECKING:
    from ..registry import SourceRegistryRow

_Job = tuple[str, "Future[bytes]"]

# One navigation can spend _NAV_TIMEOUT_S + _IDLE_TIMEOUT_S, be retried _ATTEMPTS times
# with a rechallenge sleep between them, then spend up to _CONTENT_ATTEMPTS reads.
# The caller's future timeout must exceed that whole worst case, not the single goto.
_NAV_TIMEOUT_S = 45.0
_IDLE_TIMEOUT_S = 10.0
_ATTEMPTS = 4
_RECHALLENGE_SLEEP_S = 2.0
_CONTENT_ATTEMPTS = 5
_CONTENT_SLEEP_S = 0.5
_FUTURE_TIMEOUT_S = (
    _ATTEMPTS * (_NAV_TIMEOUT_S + _IDLE_TIMEOUT_S)
    + (_ATTEMPTS - 1) * _RECHALLENGE_SLEEP_S
    + _CONTENT_ATTEMPTS * _CONTENT_SLEEP_S
    + 30.0  # margin for content reads / pacing overhead
)
# Teardown must outlast one in-flight fetch plus context/page cleanup. The daemon alone
# cannot be joined forever, so warn instead of hanging once this deadline is exceeded.
_CLEANUP_MARGIN_S = 5.0
_SHUTDOWN_TIMEOUT_S = _FUTURE_TIMEOUT_S + _CLEANUP_MARGIN_S

# shortcut: preflight/fetch validate DNS once, but Playwright re-resolves the host while
# navigating, so this path stays on the approved Reuters sitemap route until proxy/IP
# pinning exists; it is not a general-purpose browser fetcher.


class BrowserPageFetcher:
    """Fetch page HTML through a persistent, bundled-Chromium profile.

    Use as a context manager so one browser session serves a whole backfill run.
    ``launch`` is injectable for offline tests; by default it is Playwright's
    ``sync_playwright``.
    """

    def __init__(
        self,
        row: SourceRegistryRow,
        *,
        profile_dir: Path,
        headless: bool = False,
        delay_seconds: float = 1.0,
        max_bytes: int = 10_000_000,
        extra_hosts: frozenset[str] = frozenset(),
        launch: Callable[[], Any] | None = None,
    ) -> None:
        if not row.usable:
            raise SourceNotPermitted(f"source '{row.source_id}' is not permitted for browser fetch")
        self._row = row
        self._extra_hosts = extra_hosts
        self._profile_dir = profile_dir
        self._headless = headless
        self._delay = delay_seconds
        self._max_bytes = max_bytes
        self._launch = launch
        self._jobs: Queue[_Job | None] = Queue()
        self._ready = Event()
        self._thread: Thread | None = None

    def __enter__(self) -> BrowserPageFetcher:
        self._thread = Thread(target=self._run_browser, name="reuters-browser", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=60):
            raise RuntimeError("browser session did not start")
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._thread is not None:
            self._jobs.put(None)
            thread = self._thread
            thread.join(timeout=_SHUTDOWN_TIMEOUT_S)
            if thread.is_alive():
                warnings.warn(
                    f"browser worker thread still alive after {_SHUTDOWN_TIMEOUT_S:.1f}s "
                    "shutdown deadline",
                    RuntimeWarning,
                    stacklevel=2,
                )
            self._thread = None

    def _run_browser(self) -> None:
        try:
            if self._launch is None:
                from playwright.sync_api import sync_playwright

                self._launch = sync_playwright
            with self._launch() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self._profile_dir),
                    headless=self._headless,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                page = context.pages[0] if context.pages else context.new_page()
                self._install_route_guard(page)
                self._ready.set()
                while True:
                    job = self._jobs.get()
                    if job is None:
                        break
                    url, future = job
                    try:
                        future.set_result(self._load(page, url))
                    except Exception as exc:  # one failed page must not kill the session
                        future.set_exception(exc)
                context.close()
        except Exception as exc:  # startup failure must unblock __enter__
            self._startup_error: Exception | None = exc
            self._ready.set()
        else:
            self._startup_error = None

    def _install_route_guard(self, page: Any) -> None:
        """Abort any request to a host outside the source's allowlist before it is fetched.

        Playwright follows redirects, so the final-URL check in ``_load`` alone would let a
        cross-host redirect load body bytes first; this guard stops it at request time.
        """
        allowed = allowed_hosts_for(self._row) | self._extra_hosts

        def guard(route: Any, request: Any = None) -> None:
            url = str(request.url if request is not None else route.request.url)
            try:
                parsed = urlparse(url)
                permitted = (
                    parsed.scheme == "https"
                    and (parsed.hostname or "").lower() in allowed
                    and parsed.port in (None, 443)
                    and parsed.username is None
                    and parsed.password is None
                )
            except ValueError:
                permitted = False
            if permitted:
                route.continue_()
            else:
                route.abort()

        page.route("**/*", guard)

    def _load(self, page: Any, url: str) -> bytes:
        if self._delay > 0:  # pace navigations; zero keeps offline tests deterministic
            time.sleep(self._delay)
        status: int | None = None
        for attempt in range(_ATTEMPTS):
            try:
                response = page.goto(
                    url, wait_until="domcontentloaded", timeout=int(_NAV_TIMEOUT_S * 1000)
                )
                with suppress(Exception):  # JS may settle after the network goes quiet
                    page.wait_for_load_state("networkidle", timeout=int(_IDLE_TIMEOUT_S * 1000))
                status = response.status if response is not None else None
                if status == 200:
                    break
                if status not in {401, 403}:
                    raise RuntimeError(f"browser fetch {url} returned HTTP {status}")
            except RuntimeError:
                raise
            except Exception:  # aborted navigation during a challenge redirect
                status = None
            if attempt == _ATTEMPTS - 1:
                raise RuntimeError(
                    f"browser fetch {url} failed after {_ATTEMPTS} attempts (HTTP {status})"
                )
            time.sleep(_RECHALLENGE_SLEEP_S)  # let the challenge set its cookie
        # Playwright follows redirects: the approved initial URL is not enough.
        final_url = str(getattr(page, "url", ""))
        try:
            assert_url_permitted(
                final_url, self._row, extra_hosts=self._extra_hosts, check_dns=True
            )
        except ValueError as exc:
            raise RuntimeError(
                f"browser fetch {url} redirected to unapproved URL {final_url!r}"
            ) from exc
        for _ in range(_CONTENT_ATTEMPTS):
            try:
                content = bytes(page.content().encode("utf-8"))
            except Exception:  # page can still be navigating while JS settles
                time.sleep(_CONTENT_SLEEP_S)
                continue
            if len(content) > self._max_bytes:
                raise RuntimeError(
                    f"browser fetch {url} page content too large: "
                    f"{len(content)} > {self._max_bytes}"
                )
            return content
        raise RuntimeError(f"browser fetch {url} could not read page content")

    def fetch(self, url: str) -> bytes:
        """Load one validated URL and return its final HTML."""
        # Same validator the HTTP fetcher uses: https, registered host, port 443 only,
        # no embedded credentials, and a global-IP DNS check.
        assert_url_permitted(url, self._row, extra_hosts=self._extra_hosts, check_dns=True)
        startup_error = getattr(self, "_startup_error", None)
        if startup_error is not None:
            raise RuntimeError(
                f"browser session failed to start: {startup_error}"
            ) from startup_error
        if self._thread is None:
            raise RuntimeError("browser context is not open")
        future: Future[bytes] = Future()
        self._jobs.put((url, future))
        return future.result(timeout=_FUTURE_TIMEOUT_S + max(0.0, self._delay))
