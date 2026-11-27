"""Offline tests for coverage gaps in the pipeline, backfill and browser modules.

Everything here is table-driven and uses fakes only: no network, no real browser and no
database. The register-based judges and the thread-based browser are exercised through
their injectable seams.
"""

from __future__ import annotations

import sys
import threading
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

import media_quotes.ingestion.backfill as backfill
import media_quotes.ingestion.browser as browser_module
import media_quotes.pipeline as pipeline
from conftest import settings_for
from media_quotes.adapters import BlobCache
from media_quotes.config import Settings
from media_quotes.exceptions import ConfigError
from media_quotes.ingestion.archive import ArchiveDiscoveryResult, HistoricalArticle
from media_quotes.ingestion.live import FetchedArticle
from media_quotes.source_configs import SourceConfig

START = date(2026, 10, 1)
TOPIC = "ukraine-war"
REUTERS_URL = "https://www.reuters.com/sitemap/2026-10/01/1/"


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    return settings_for(tmp_path, active_topic=TOPIC, **overrides)


def _config(source_id: str = "archive-news") -> SourceConfig:
    return SourceConfig(
        source_id=source_id,
        source_name="Archive News",
        homepage_url="https://www.example.com/",
        feed_url="https://feeds.example.com/archive.xml",
        tier=2,
        cadence_hours=24,
        country_region="Global",
        source_type="independent",
        language="en",
        rights_status="license_held",
        access_mode="public_rss_permitted",
        license_reference="LIC-ARCHIVE-1",
        discovery_method="rss",
        archive_start_date=START,
        enabled=True,
        content_hosts=["www.example.com"],
        routes=[],
    )


def _browser_config() -> SourceConfig:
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
        archive_start_date=START,
        enabled=True,
    )


# ---------------------------------------------------------------------------
# pipeline helpers and thin wrappers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [("not-a-number", 0.0), (None, 0.0), ("2.5", 2.5)],
)
def test_float_falls_back_to_zero(value: object, expected: float) -> None:
    assert pipeline._float(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ()),
        ("solo", ("solo",)),
        ([1, None, "x", ""], ("1", "x")),
        ((None, 0), ("0",)),
        (None, ()),
    ],
)
def test_strings_handles_scalars_and_sequences(value: object, expected: tuple[str, ...]) -> None:
    assert pipeline._strings(value) == expected


def test_pipeline_wrappers_delegate_to_implementations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "_load_source_topic_routes_impl", lambda path: {"seen": [path]})
    monkeypatch.setattr(
        pipeline,
        "_translate_quote_impl",
        lambda text, *, source_language, settings, provider=None: (
            text,
            source_language,
            provider,
        ),
    )
    settings = _settings(tmp_path)

    routes = pipeline.load_source_topic_routes(tmp_path / "routes.csv")
    assert routes == {"seen": [tmp_path / "routes.csv"]}
    assert pipeline.translate_quote("hola", source_language="es", settings=settings) == (
        "hola",
        "es",
        None,
    )


def test_run_id_is_rewritten_on_events_and_dry_run_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.ingestion.collect as collect

    events = [
        {"run_id": "provisional", "step": "collect"},
        {"run_id": "unrelated", "step": "digest"},
    ]
    ids = iter(["provisional", "actual"])
    monkeypatch.setattr(collect, "_load_topic_pack", lambda *a, **k: {})
    monkeypatch.setattr(collect, "_run_id", lambda *a, **k: next(ids))
    monkeypatch.setattr(collect, "_collect", lambda *a, **k: ([], [], [], events, 0, {}))

    result = pipeline.run_daily_pipeline(
        _settings(tmp_path), report_date=START, dry_run=True, topic_id=TOPIC
    )

    assert result.run_id == "actual"
    assert result.status == "dry-run"
    assert events[0]["run_id"] == "actual"
    assert events[1]["run_id"] == "unrelated"


def test_pipeline_skips_an_already_known_obsolescence_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.ai.llm as llm
    import media_quotes.ingestion.collect as collect
    import media_quotes.processing.audit as audit
    import media_quotes.processing.digest as digest
    import media_quotes.risk_controls.obsolescence as obsolescence

    def flag(quote_id: str) -> Any:
        return SimpleNamespace(
            state="pending",
            reviewed_at=None,
            evidence=SimpleNamespace(old_quote_id=quote_id),
            model_dump=lambda mode: {"old_quote_id": quote_id},
        )

    known = flag("old-1")
    proposal = SimpleNamespace(
        flags=[flag("old-1"), flag("old-2")],
        pairs_evaluated=0,
        pairs_skipped=0,
    )
    monkeypatch.setattr(collect, "_load_topic_pack", lambda *a, **k: {})
    monkeypatch.setattr(collect, "_collect", lambda *a, **k: ([], [], [], [], 0, {}))
    monkeypatch.setattr(collect, "_load_review_flags", lambda *a, **k: [known])
    monkeypatch.setattr(pipeline, "make_judge", lambda settings, session_context=None: object())
    monkeypatch.setattr(llm, "make_provider", lambda *a, **k: object())
    monkeypatch.setattr(obsolescence, "propose_obsolescence", lambda *a, **k: proposal)
    monkeypatch.setattr(digest, "write_digest", lambda *a, **k: tmp_path / "digest.md")
    monkeypatch.setattr(
        audit, "_audit_report", lambda *a, **k: {"checks": {"gates_pass": True}, "artifacts": {}}
    )
    monkeypatch.setattr(
        audit, "_write_audit", lambda *a, **k: (tmp_path / "audit.json", tmp_path / "audit.md")
    )

    result = pipeline.run_daily_pipeline(_settings(tmp_path), report_date=START)

    assert result.status == "succeeded"
    assert [flag.evidence.old_quote_id for flag in result.review_flags] == ["old-1", "old-2"]


# ---------------------------------------------------------------------------
# judge call adaptation (private binding helpers)
# ---------------------------------------------------------------------------


def _task_payload(task: str, payload: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    return "task_payload", task, payload


def _task_context(task: str, context: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    return "task_context", task, context


def _task_only(task: str, other: str | None = None) -> tuple[str, str, str | None]:
    return "task_only", task, other


def _task_kwargs(task: str, **kwargs: Any) -> tuple[str, str, dict[str, Any]]:
    return "task_kwargs", task, kwargs


def _only_kwargs(**kwargs: Any) -> tuple[str, dict[str, Any]]:
    return "kwargs", kwargs


def _positional(first: Any, second: Any) -> tuple[str, Any, Any]:
    return "positional", first, second


def _keyword_only(*, foo: str) -> tuple[str, str]:
    return "keyword_only", foo


class _NoSignature:
    """Callable for which inspect.signature() refuses to produce a signature."""

    __signature__ = "not a signature"

    def __call__(self, **kwargs: Any) -> dict[str, Any]:
        return kwargs


@pytest.mark.parametrize(
    ("method", "expected_kind"),
    [
        (_task_payload, "task_payload"),
        (_task_context, "task_context"),
        (_task_only, "task_only"),
        (_task_kwargs, "task_kwargs"),
        (_only_kwargs, "kwargs"),
        (_positional, "positional"),
    ],
)
def test_bound_judge_call_adapts_provider_signatures(method: Any, expected_kind: str) -> None:
    args, kwargs = pipeline._bound_judge_call(method, task="check", payload={"a": 1})
    result = method(*args, **kwargs)
    assert result[0] == expected_kind


def test_bound_judge_call_falls_back_when_signature_is_unavailable() -> None:
    method = _NoSignature()
    args, kwargs = pipeline._bound_judge_call(method, task="check", payload={"a": 1})
    assert args == ()
    assert kwargs == {"task": "check", "payload": {"a": 1}}


def test_bound_judge_call_rejects_an_unbindable_shape() -> None:
    with pytest.raises(TypeError):
        pipeline._bound_judge_call(_keyword_only, task="check", payload={"a": 1})


def test_bound_judge_call_uses_the_fallback_when_binding_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EmptySignature:
        parameters: ClassVar[dict[str, Any]] = {}

        def bind(self, **_kwargs: Any) -> None:
            return None

    monkeypatch.setattr(pipeline.inspect, "signature", lambda _method: _EmptySignature())

    def provider(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    args, kwargs = pipeline._bound_judge_call(provider, task="check", payload={"a": 1})
    assert args == ()
    assert kwargs == {"task": "check", "payload": {"a": 1}}


@pytest.mark.parametrize(
    ("method", "expected_kind"),
    [
        (_task_payload, "task_payload"),
        (_task_only, "task_only"),
        (_task_kwargs, "task_kwargs"),
        (_only_kwargs, "kwargs"),
        (_positional, "positional"),
    ],
)
def test_call_judge_method_adapts_provider_signatures(method: Any, expected_kind: str) -> None:
    assert pipeline._call_judge_method(method, task="check", payload={"a": 1})[0] == expected_kind


def test_call_judge_method_handles_missing_signature() -> None:
    assert pipeline._call_judge_method(_NoSignature(), task="check", payload={"a": 1}) == {
        "task": "check",
        "payload": {"a": 1},
    }


def test_call_judge_method_falls_through_when_no_shape_matches() -> None:
    with pytest.raises(TypeError):
        pipeline._call_judge_method(_keyword_only, task="check", payload={"a": 1})


def test_ask_judge_uses_the_fallback_binding_shape() -> None:
    assert pipeline.ask_judge(_NoSignature(), task="check", payload={"a": 1}) == {
        "task": "check",
        "payload": {"a": 1},
    }


# ---------------------------------------------------------------------------
# backfill validation and manifest handling
# ---------------------------------------------------------------------------


def test_load_manifest_rejects_corrupt_payloads(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="corrupt backfill manifest"):
        backfill._load_manifest(path)

    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ConfigError, match="expected a JSON object"):
        backfill._load_manifest(path)


def test_shared_token_bucket_serialises_allow() -> None:
    bucket = backfill._SharedTokenBucket(2.0)
    assert bucket.allow(0.0) is True
    assert bucket.allow(0.0) is False
    assert bucket.allow(1.0) is True


def test_backfill_rejects_an_inverted_date_range(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="must not precede"):
        backfill.run_historical_backfill(
            _settings(tmp_path),
            start=START,
            end=START.fromordinal(START.toordinal() - 1),
            max_cost=10,
        )


def test_allow_paid_requires_a_paid_provider(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="requires a paid provider"):
        backfill.run_historical_backfill(
            _settings(tmp_path), start=START, end=START, max_cost=10, allow_paid=True
        )


def test_allow_paid_with_a_meter_runs_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.ai.metering import CallMeter, call_meter

    settings = _settings(tmp_path)
    monkeypatch.setattr(settings, "llm_provider", "openrouter")
    monkeypatch.setattr(settings, "translation_mode", "off")
    monkeypatch.setattr(settings, "ai_judge_mode", "off")
    monkeypatch.setattr(backfill, "_load_registry", lambda _settings: [])
    monkeypatch.setattr(backfill, "_load_source_configs", lambda _settings: {})
    monkeypatch.setattr(backfill, "_load_topic_pack", lambda *a, **k: None)

    with call_meter(CallMeter(5)):
        summary = backfill.run_historical_backfill(
            settings, start=START, end=START, max_cost=10, allow_paid=True
        )

    assert summary["paid_calls"] == 0
    assert summary["statuses"] == {"empty": 1}


# ---------------------------------------------------------------------------
# _collect_source edge paths
# ---------------------------------------------------------------------------


class _FakeBrowserSession:
    def __init__(self, sessions: list[_FakeBrowserSession]) -> None:
        self.exits = 0
        sessions.append(self)

    def __enter__(self) -> _FakeBrowserSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.exits += 1

    def fetch(self, url: str) -> bytes:
        raise AssertionError("no page fetch should be needed for an empty discovery")


class _MetadataAdapter:
    def parse_metadata(self, raw: bytes, *, source_url: str = "") -> dict[str, Any]:
        assert raw
        return {"publication_date": START.isoformat()}


class _FakeCache:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.writes: list[dict[str, str]] = []

    def read_url_dates(self, source_id: str) -> dict[str, str]:
        return {}

    def url_dates_path(self, source_id: str) -> Path | None:
        return self.path

    def write_url_dates(self, source_id: str, dates: dict[str, str]) -> None:
        self.writes.append(dates)
        raise RuntimeError("disk full")


def _collection_kwargs(tmp_path: Path, config: SourceConfig, cache: Any) -> dict[str, Any]:
    return {
        "settings": _settings(tmp_path),
        "configs": {config.source_id: config},
        "cache": cache,
        "policy": backfill.fetch_policy_from(_settings(tmp_path)),
        "bucket": backfill._SharedTokenBucket(50.0),
        "topic_pack": None,
        "start": START,
        "end": START,
        "pending_dates": {START.isoformat()},
        "active_topic_id": TOPIC,
    }


def _one_candidate(config: SourceConfig) -> ArchiveDiscoveryResult:
    return ArchiveDiscoveryResult(
        candidates=[
            HistoricalArticle(
                source_id=config.source_id,
                url="https://www.example.com/a",
                title="A",
                published=START.isoformat(),
                discovery_url="https://feeds.example.com/archive.xml",
            )
        ],
        errors=[],
        sitemaps_fetched=0,
    )


def test_collect_source_without_a_config_returns_an_issue(tmp_path: Path) -> None:
    config = _config()
    kwargs = _collection_kwargs(tmp_path, config, BlobCache(tmp_path / "blobs"))
    kwargs["configs"] = {}

    source_id, _refs, discovered, fetched, issues, processed = backfill._collect_source(
        config.to_registry_row(), **kwargs
    )

    assert (source_id, discovered, fetched, processed) == (config.source_id, 0, 0, False)
    assert issues == [f"{config.source_id}: no source config for archive discovery"]


def test_collect_source_opens_browser_session_for_empty_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config("reuters")
    sessions: list[_FakeBrowserSession] = []
    monkeypatch.setattr(
        backfill, "BrowserPageFetcher", lambda row, *, profile_dir: _FakeBrowserSession(sessions)
    )
    monkeypatch.setattr(
        backfill,
        "discover_historical_articles",
        lambda *a, **k: ArchiveDiscoveryResult(candidates=[], errors=[], sitemaps_fetched=0),
    )

    _source_id, _refs, _discovered, _fetched, issues, processed = backfill._collect_source(
        config.to_registry_row(),
        browser=True,
        **_collection_kwargs(tmp_path, config, BlobCache(tmp_path / "blobs")),
    )

    assert processed is True
    assert issues == []
    assert len(sessions) == 1
    assert sessions[0].exits == 2  # early return and finally block both close the session


@pytest.mark.parametrize(
    ("cache_path", "expected_issue"),
    [
        (None, "could not persist url dates: invalid source id"),
        (Path("url-dates.json"), "could not persist url dates: disk full"),
    ],
)
def test_collect_source_records_url_date_persistence_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_path: Path | None,
    expected_issue: str,
) -> None:
    config = _config()
    monkeypatch.setattr(
        backfill, "discover_historical_articles", lambda *a, **k: _one_candidate(config)
    )
    monkeypatch.setattr(
        backfill,
        "fetch_url_documents",
        lambda row, items, **k: [
            FetchedArticle(
                url=item["url"],
                title=item["title"],
                raw=b"<html>x</html>",
                sha256="abc",
                blob_path="blob.html",
                error="",
                provenance="live_feed",
                discovered_via="archive",
            )
            for item in items
        ],
    )
    monkeypatch.setattr(backfill, "build_adapter", lambda *a, **k: _MetadataAdapter())

    _source_id, refs, _discovered, fetched, issues, _processed = backfill._collect_source(
        config.to_registry_row(), **_collection_kwargs(tmp_path, config, _FakeCache(cache_path))
    )

    assert fetched == 1
    assert len(refs[START.isoformat()][config.source_id]) == 1
    assert any(expected_issue in issue for issue in issues)


# ---------------------------------------------------------------------------
# browser page fetcher (offline fakes)
# ---------------------------------------------------------------------------


class _FakePage:
    def __init__(
        self,
        *,
        goto: list[Any],
        content: list[Any],
        final_url: str = REUTERS_URL,
    ) -> None:
        self._goto = goto
        self._content = content
        self._goto_index = 0
        self._content_index = 0
        self.url = final_url
        self.visited: list[str] = []

    def goto(self, url: str, **_kwargs: Any) -> Any:
        self.visited.append(url)
        self.url = url
        outcome = self._goto[min(self._goto_index, len(self._goto) - 1)]
        self._goto_index += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(status=outcome)

    def wait_for_load_state(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def content(self) -> str:
        outcome = self._content[min(self._content_index, len(self._content) - 1)]
        self._content_index += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return str(outcome)


class _FakeLaunch:
    def __init__(self, context: Any) -> None:
        self.chromium = SimpleNamespace(launch_persistent_context=lambda **_kwargs: context)

    def __enter__(self) -> _FakeLaunch:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None


def _launch_for(page: _FakePage) -> Any:
    context = SimpleNamespace(
        pages=[page],
        new_page=lambda: page,
        close=lambda: None,
    )
    return _FakeLaunch(context)


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_module.time, "sleep", lambda _seconds: None)


@pytest.mark.parametrize(
    ("statuses", "message"),
    [
        ([500], "returned HTTP 500"),
        ([401, 401, 401, 401], "failed after 4 attempts"),
    ],
)
def test_browser_goto_retries_and_rejects_bad_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    statuses: list[int],
    message: str,
) -> None:
    _no_sleep(monkeypatch)
    page = _FakePage(goto=statuses, content=["<html>ok</html>"])
    fetcher = browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    )
    with (
        fetcher,
        pytest.raises(RuntimeError, match=message),
    ):
        fetcher.fetch(REUTERS_URL)


def test_browser_goto_exception_triggers_a_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_sleep(monkeypatch)
    page = _FakePage(
        goto=[ValueError("navigation aborted"), 200],
        content=["<html>ok</html>"],
    )
    with browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    ) as fetcher:
        assert fetcher.fetch(REUTERS_URL) == b"<html>ok</html>"
    assert page._goto_index == 2


def test_browser_content_read_retries_then_gives_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_sleep(monkeypatch)
    page = _FakePage(goto=[200], content=[RuntimeError("navigating")] * 5)
    with (
        browser_module.BrowserPageFetcher(
            _browser_config().to_registry_row(),
            profile_dir=tmp_path,
            launch=lambda: _launch_for(page),
        ) as fetcher,
        pytest.raises(RuntimeError, match="could not read page content"),
    ):
        fetcher.fetch(REUTERS_URL)
    assert page._content_index == 5


def test_browser_startup_failure_is_reported_on_fetch(tmp_path: Path) -> None:
    def broken_launch() -> Any:
        raise RuntimeError("no chrome")

    with (
        browser_module.BrowserPageFetcher(
            _browser_config().to_registry_row(),
            profile_dir=tmp_path,
            launch=broken_launch,
        ) as fetcher,
        pytest.raises(RuntimeError, match="browser session failed to start"),
    ):
        fetcher.fetch(REUTERS_URL)


def test_browser_fetch_requires_an_open_context(tmp_path: Path) -> None:
    page = _FakePage(goto=[200], content=["<html>ok</html>"])
    fetcher = browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    )
    with pytest.raises(RuntimeError, match="browser context is not open"):
        fetcher.fetch(REUTERS_URL)
    fetcher.__exit__(None, None, None)  # branch where no thread was ever started


def test_browser_enter_times_out_when_session_never_signals_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _NeverReady:
        def wait(self, timeout: float) -> bool:
            return False

        def set(self) -> None:
            return None

    monkeypatch.setattr(browser_module, "Event", _NeverReady)
    page = _FakePage(goto=[200], content=["<html>ok</html>"])
    fetcher = browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    )
    with pytest.raises(RuntimeError, match="did not start"):
        fetcher.__enter__()
    fetcher._jobs.put(None)


def test_browser_uses_default_playwright_launch_when_not_injected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _FakePage(goto=[200], content=["<html>default launch</html>"])
    fake_module = SimpleNamespace(sync_playwright=lambda: _launch_for(page))
    monkeypatch.setitem(sys.modules, "playwright", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_module)

    with browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(), profile_dir=tmp_path
    ) as fetcher:
        assert fetcher.fetch(REUTERS_URL) == b"<html>default launch</html>"


def test_browser_host_validation_errors(tmp_path: Path) -> None:
    page = _FakePage(goto=[200], content=["<html>ok</html>"])
    with browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    ) as fetcher:
        for url, message in (
            ("http://www.reuters.com/sitemap", "https"),
            ("https://evil.example/sitemap", "not registered"),
        ):
            with pytest.raises(ValueError, match=message):
                fetcher.fetch(url)
        # a successful fetch after the rejected URLs keeps the session healthy
        assert fetcher.fetch(REUTERS_URL) == b"<html>ok</html>"


def test_browser_context_manager_uses_a_daemon_thread(tmp_path: Path) -> None:
    page = _FakePage(goto=[200], content=["<html>ok</html>"])
    with browser_module.BrowserPageFetcher(
        _browser_config().to_registry_row(),
        profile_dir=tmp_path,
        launch=lambda: _launch_for(page),
    ) as fetcher:
        thread = fetcher._thread
        assert isinstance(thread, threading.Thread)
        assert thread.daemon is True
        assert thread.name == "reuters-browser"
    assert fetcher._thread is None
