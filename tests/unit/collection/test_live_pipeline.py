"""Pass 2 wiring: live collection feeds the same verification pipeline as blobs.

The collector and fetch boundaries are mocked, so these tests never touch the network
and never read a fixture file.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import media_quotes.pipeline as pipeline_module
from conftest import settings_for
from media_quotes import cli
from media_quotes.adapters import BlobCache, FixtureSource
from media_quotes.cli.common import (
    EXIT_FAILURE,
    _load_registry,
    _load_source_configs,
    _run_id,
    _window,
    run_scope,
)
from media_quotes.cli.run import _do_run, _process_source
from media_quotes.config import Settings
from media_quotes.enums import AcquisitionProvenance
from media_quotes.exceptions import ConfigError
from media_quotes.ingestion.fetch import FetchPolicy
from media_quotes.ingestion.live import FetchedArticle, LiveSourceResult
from media_quotes.models import ExportQuoteRecord, VerificationRecord
from media_quotes.pipeline import run_daily_pipeline
from media_quotes.risk_controls.obsolescence import ObsolescenceProposal

REPORT_DATE = date(2026, 11, 23)


@pytest.fixture(autouse=True)
def _enable_legacy_sources(enabled_sources_for_tests: None) -> None:
    return None


@pytest.fixture(autouse=True)
def _offline_advisory_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pipeline_module,
        "advisory_lock",
        lambda *_args, **_kwargs: nullcontext(),
    )


_SOURCES = ("guardian", "bbc", "reuters")

_DEFAULT_QUOTE = (
    '"Air defence deliveries will accelerate this winter," '
    "Defence Minister Andrii Kovalenko said at the Kyiv briefing."
)
_QUOTES = {
    "guardian": _DEFAULT_QUOTE,
    "bbc": (
        '"Additional air defence systems will arrive before winter," '
        "President Volodymyr Zelensky said in Kyiv."
    ),
    "reuters": (
        '"NATO allies agreed on further support for Ukraine," '
        "NATO envoy Mark Rutte said in Brussels."
    ),
}


def _html_for(quote: str) -> bytes:
    return f"""<!doctype html>
<html lang="en">
<head>
  <title>Ukraine air defence update after summit</title>
  <meta name="author" content="Jane Reporter">
  <meta property="article:published_time" content="2026-11-23T08:00:00Z">
</head>
<body>
  <article>
    <p>Ukraine officials met European allies in Kyiv to coordinate air defence deliveries.</p>
    <p>{quote}</p>
    <p>Further NATO aid packages and Russia sanctions coordination remain under review.</p>
  </article>
</body>
</html>
""".encode()


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {"report_date": REPORT_DATE}
    values.update(overrides)
    return settings_for(tmp_path, **values)


def _only_sources(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    rows = [row for row in _load_registry(settings) if row.source_id in _SOURCES]
    configs = {
        source_id: config
        for source_id, config in _load_source_configs(settings).items()
        if source_id in _SOURCES
    }
    # Most collector tests exercise Reuters as a normal feed. The real config is archive-only;
    # the feedless-source regression below overrides this back to an empty URL.
    configs["reuters"] = configs["reuters"].model_copy(
        update={"feed_url": "https://example.com/reuters.xml"}
    )
    monkeypatch.setattr("media_quotes.ingestion.collect._load_registry", lambda _settings: rows)
    monkeypatch.setattr(
        "media_quotes.ingestion.collect._load_source_configs", lambda _settings: configs
    )


def _success(
    cache: BlobCache,
    source_id: str,
    *,
    provenance: AcquisitionProvenance = "live_feed",
    route: str = "official_feed",
) -> LiveSourceResult:
    url = f"https://www.example.com/{source_id}/article"
    html = _html_for(_QUOTES[source_id])
    digest, path = cache.store(source_id, html)
    cache.store_meta(
        source_id,
        digest,
        {
            "url": url,
            "title": "Ukraine air defence update after summit",
            "provenance": provenance,
            "discovered_via": route,
        },
    )
    article = FetchedArticle(
        url=url,
        title="Ukraine air defence update after summit",
        raw=html,
        sha256=digest,
        blob_path=str(path),
        provenance=provenance,
        discovered_via=route,
    )
    return LiveSourceResult(
        [article], [{"url": url, "title": article.title}], provenance, route, []
    )


def _failure() -> LiveSourceResult:
    return LiveSourceResult([], [], "live_feed", "official_feed", ["feed timeout"])


def _fixture_stamped_record() -> ExportQuoteRecord:
    now = datetime.combine(REPORT_DATE, time(12, 0), tzinfo=UTC)
    return ExportQuoteRecord(
        quote_id="Q-20261123-0001",
        quote_text_original=_QUOTES["guardian"],
        source_id="guardian",
        source_name="Guardian",
        source_tier=2,
        source_country_region="UK",
        source_type="publicly funded",
        rights_status="license_held",
        access_mode="licensed_database",
        license_reference="LIC-1",
        discovery_method="licensed_database",
        claim_only=False,
        original_reporting_flag="first-hand",
        source_language="en",
        publication_date=REPORT_DATE,
        article_name="Article",
        article_url="https://www.example.com/guardian/article",
        extraction_date=now,
        section_id="other",
        is_obsolete=False,
        content_hash="a" * 64,
        verification=VerificationRecord(
            verbatim_match=True, metadata_verified=True, method="m", verified_at=now
        ),
        provenance="fixture",
    )


def _install_collector(
    monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, LiveSourceResult]
) -> tuple[list[str], list[dict[str, Any]]]:
    calls: list[str] = []
    kwargs_seen: list[dict[str, Any]] = []

    def fake_collector(row: Any, **kwargs: Any) -> LiveSourceResult:
        calls.append(row.source_id)
        kwargs_seen.append(kwargs)
        return outcomes.get(row.source_id, _failure())

    monkeypatch.setattr("media_quotes.ingestion.collect.collect_live_source", fake_collector)
    return calls, kwargs_seen


def test_live_run_uses_collector_refs_and_stamps_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    outcomes = {
        "guardian": _success(cache, "guardian"),
        "bbc": _success(cache, "bbc", provenance="live_feed", route="official_feed"),
        "reuters": _success(cache, "reuters"),
    }
    calls, kwargs_seen = _install_collector(monkeypatch, outcomes)

    # Any attempt to list fixture refs means the run silently fell back to replay.
    def no_fixture_discovery(*args: object, **kwargs: object) -> list[str]:
        raise AssertionError("live run must not read fixtures")

    monkeypatch.setattr(FixtureSource, "list_refs", no_fixture_discovery)

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert sorted(calls) == sorted(_SOURCES)
    assert result.status != "failed"
    by_source = {record.source_id: record for record in result.records}
    assert by_source["guardian"].provenance == "live_feed"
    assert by_source["bbc"].provenance == "live_feed"
    assert by_source["reuters"].provenance == "live_feed"
    # Mixed collector routes keep the conservative run-level provenance.
    assert result.provenance == "live_feed"
    assert all(record.provenance != "fixture" for record in result.records)
    assert all("fixtures" not in str(record.article_url) for record in result.records)
    assert result.audit_json_path is not None
    audit_payload = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert audit_payload["version_manifest"]["fixture_replay"] is False
    assert audit_payload["version_manifest"]["source_mode"] == "live"

    cov = {item["source_id"]: item for item in result.coverage}
    assert cov["bbc"]["provenance"] == "live_feed"
    assert cov["bbc"]["discovery_route"] == "official_feed"
    assert any(
        event.get("step") == "discover" and event.get("provenance") == "live_feed"
        for event in result.events
    )

    assert kwargs_seen
    first = kwargs_seen[0]
    assert isinstance(first["policy"], FetchPolicy)
    assert isinstance(first["cache"], BlobCache)
    all_hosts = set().union(*(kwargs["extra_hosts"] for kwargs in kwargs_seen))
    assert "www.bbc.co.uk" in all_hosts  # configured content host passed to the collector


def test_one_collector_failure_is_a_disclosed_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _success(cache, "bbc"),
            "reuters": _failure(),
        },
    )

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert any(record.source_id == "guardian" for record in result.records)
    collector_gaps = [gap for gap in result.gaps if "live collector error" in gap.get("detail", "")]
    assert any(
        gap["source_id"] == "reuters" and "feed timeout" in gap["detail"] for gap in collector_gaps
    )
    assert all(gap.get("provenance") == "live_feed" for gap in collector_gaps)


def test_feedless_source_skips_collector_and_reports_no_daily_feed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    configs = _load_source_configs(settings)
    configs["reuters"] = configs["reuters"].model_copy(update={"feed_url": ""})
    monkeypatch.setattr(
        "media_quotes.ingestion.collect._load_source_configs", lambda _settings: configs
    )
    cache = BlobCache(settings.blob_dir)
    calls, _kwargs_seen = _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _success(cache, "bbc"),
            "reuters": _success(cache, "reuters"),
        },
    )

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert "reuters" not in calls
    gap = next(item for item in result.gaps if item["source_id"] == "reuters")
    assert gap["discovery_route"] == "no_daily_feed"
    assert "live collector error" not in gap["detail"]


def test_checked_mandatory_sources_without_relevant_quotes_publish_degraded_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    empty = LiveSourceResult([], [], "live_feed", "official_feed", [])
    _install_collector(
        monkeypatch,
        {"guardian": empty, "bbc": empty, "reuters": empty},
    )

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert result.status == "partial"
    assert result.digest_path is not None and result.digest_path.is_file()
    assert not any("live collector error" in gap.get("detail", "") for gap in result.gaps)
    assert {gap["source_id"] for gap in result.gaps} >= {"bbc", "reuters"}
    assert result.audit_json_path is not None
    report = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert report["checks"]["records_nonempty"] is False
    assert report["checks"]["gates_pass"] is True


def test_all_mandatory_sources_failing_has_no_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _failure(),
            "reuters": _failure(),
        },
    )

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert result.status == "failed"
    assert result.digest_path is None
    assert not list((settings.digest_dir).rglob("*.md"))
    assert result.logs_path is not None and result.logs_path.is_file()
    assert result.audit_json_path is not None and result.audit_json_path.is_file()
    assert result.store_path is not None and result.store_path.is_file()
    assert any(record.source_id == "guardian" for record in result.records)
    assert result.audit_json_path is not None
    report = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert report["artifacts"]["digest"] == ""


def test_blobs_mode_is_live_feed_not_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _success(cache, "guardian")

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="blobs")
    assert result.provenance == "live_feed"
    assert result.records and all(record.provenance == "live_feed" for record in result.records)
    assert "fixtures" not in str(result.store_path)


def test_unusable_row_never_calls_collector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    blocked = [row for row in _load_registry(settings) if row.source_id == "reuters"]
    blocked = [row.model_copy(update={"enabled": False}) for row in blocked]
    monkeypatch.setattr("media_quotes.ingestion.collect._load_registry", lambda _settings: blocked)
    calls, _ = _install_collector(monkeypatch, {})

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert calls == []
    assert result.gaps and result.gaps[0]["source_id"] == "reuters"
    assert result.gaps[0]["gap_reason"] in {"rights_blocked", "not_enabled"}
    assert result.status == "failed"
    assert result.coverage[0]["provenance"] == "live_feed"
    assert "discovery_route" in result.coverage[0]


def test_cli_live_flag_selects_live_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("media_quotes.cli.app.get_settings", lambda: settings)
    run_kwargs: dict[str, Any] = {}
    backfill_kwargs: dict[str, Any] = {}
    monkeypatch.setattr(
        "media_quotes.cli.run._do_run", lambda _settings, **kwargs: run_kwargs.update(kwargs) or 0
    )

    def fake_backfill(_settings: Any, request: Any, **kwargs: Any) -> int:
        backfill_kwargs.update(
            {"source_mode": request.source_mode, "provenance": request.provenance}
        )
        return 0

    monkeypatch.setattr("media_quotes.cli.ops._do_backfill", fake_backfill)

    assert cli.main(["run", "--live", "--date", REPORT_DATE.isoformat()]) == 0
    assert run_kwargs["source_mode"] == "live"

    assert cli.main(["run", "--from-blobs", "--date", REPORT_DATE.isoformat()]) == 0
    assert run_kwargs["source_mode"] == "blobs"

    assert (
        cli.main(
            [
                "backfill",
                "--live",
                "--from",
                "2026-11-22",
                "--to",
                "2026-11-23",
            ]
        )
        == 0
    )
    assert backfill_kwargs["source_mode"] == "live"
    assert backfill_kwargs["provenance"] == "live_feed"


def test_fixture_stamped_record_in_live_run_raises_before_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(
        "media_quotes.ingestion.collect._collect",
        lambda *args, **kwargs: ([_fixture_stamped_record()], [], [], [], 0, {}),
    )

    with pytest.raises(ConfigError, match="fixture-stamped"):
        run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert not list(tmp_path.rglob("*.jsonl"))
    assert not list(tmp_path.rglob("*.md"))
    assert not list(tmp_path.rglob("audit-*.json"))


def test_live_digest_has_no_fixture_notice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _success(cache, "bbc"),
            "reuters": _success(cache, "reuters"),
        },
    )

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert result.digest_path is not None
    text = result.digest_path.read_text(encoding="utf-8")
    assert "OFFLINE FIXTURE REPLAY" not in text
    assert "LIVE COLLECTION" in text


def test_non_fixture_default_run_id_differs_from_fixture(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    fixture_id = _run_id(REPORT_DATE, settings)
    live_id = _run_id(REPORT_DATE, settings, provenance="live_feed")
    assert live_id.startswith("run-")
    assert live_id != fixture_id


def test_live_and_archive_run_ids_differ_and_fixture_id_is_stable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    fixture_id = _run_id(REPORT_DATE, settings)
    assert fixture_id == _run_id(
        REPORT_DATE, settings, provenance="fixture", source_mode="fixtures"
    )
    live_id = _run_id(REPORT_DATE, settings, provenance="live_feed", source_mode="live")
    archive_id = _run_id(REPORT_DATE, settings, provenance="live_feed", source_mode="archive")
    assert live_id != archive_id
    assert live_id != _run_id(REPORT_DATE, settings, provenance="live_feed")


def test_archive_run_with_source_ids_covers_only_requested_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    selected = {"guardian", "reuters"}
    _forbid_discovery(monkeypatch)

    result = run_daily_pipeline(
        settings,
        report_date=REPORT_DATE,
        source_mode="archive",
        prefetched_refs={source_id: _archive_refs(cache, source_id) for source_id in selected},
        source_ids=selected,
    )

    assert {item["source_id"] for item in result.coverage} == selected
    assert {record.source_id for record in result.records} == selected
    assert all(gap["source_id"] in selected for gap in result.gaps)
    base_run_id = _run_id(
        REPORT_DATE,
        settings,
        topic_id=result.topic_id,
        provenance="live_feed",
        source_mode="archive",
    )
    assert result.run_id == _run_id(
        REPORT_DATE,
        settings,
        topic_id=result.topic_id,
        provenance="live_feed",
        source_mode="archive",
        scope=run_scope(
            "archive",
            source_ids=selected,
            provenance="live_feed",
            run_id=base_run_id,
        ),
    )


def test_live_run_without_refs_is_degraded_with_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    _install_collector(monkeypatch, {})

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    coverage = {item["source_id"]: item for item in result.coverage}
    assert coverage["guardian"]["status"] == "degraded"
    assert any(
        gap["source_id"] == "guardian" and "no articles were supplied" in gap["detail"]
        for gap in result.gaps
    )


def test_failed_gates_beat_partial_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path, persist_to_postgres=False)
    gap = {
        "source_id": "guardian",
        "gap_reason": "no_coverage",
        "detail": "none",
        "status": "degraded",
    }
    monkeypatch.setattr(
        "media_quotes.ingestion.collect._collect",
        lambda *args, **kwargs: ([], [], [gap], [], 0, {}),
    )
    from media_quotes.processing import audit as audit_mod

    original_report = audit_mod._audit_report

    def forced_gates(*args: Any, **kwargs: Any) -> dict[str, Any]:
        report = original_report(*args, **kwargs)
        report["checks"]["gates_pass"] = False
        return report

    monkeypatch.setattr(audit_mod, "_audit_report", forced_gates)
    result = run_daily_pipeline(
        settings,
        report_date=REPORT_DATE,
        run_id="status-gates",
        source_mode="fixtures",
    )
    assert result.gaps
    assert result.status == "failed"


def test_do_run_returns_failure_for_failed_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _failure(),
            "reuters": _failure(),
        },
    )

    rc = _do_run(
        settings,
        report_date=REPORT_DATE,
        dry_run=False,
        run_id=None,
        verbose=False,
        source_mode="live",
    )

    assert rc == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "made from fixture pages" not in out.lower()
    assert "verified quotes from live_feed" in out


def test_live_pipeline_writes_live_review_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from media_quotes.risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag

    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {
            "guardian": _success(cache, "guardian"),
            "bbc": _success(cache, "bbc"),
            "reuters": _success(cache, "reuters"),
        },
    )

    quote_id = "Q-20261123-0001"
    new_flag = ObsolescenceFlag(
        evidence=ObsolescenceEvidence(
            old_quote_id=quote_id,
            old_content_hash="a" * 64,
            newer_article_id="art-2",
            newer_content_hash="b" * 64,
            newer_is_first_hand=True,
            newer_rights_cleared=True,
            superseding_span="Negotiations have been paused pending security verification.",
            decision_id="dec-seed-001",
            rationale="Newer official statement supersedes earlier negotiation position.",
        ),
        confidence=0.95,
        raised_at=datetime(2026, 11, 23, 9, 0, tzinfo=UTC),
        state="pending",
    )
    monkeypatch.setattr(
        "media_quotes.risk_controls.obsolescence.propose_obsolescence",
        lambda *args, **kwargs: ObsolescenceProposal(
            flags=[new_flag], pairs_evaluated=1, pairs_skipped=0
        ),
    )

    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    fixture_queue = settings.audit_dir / "review-queue.json"
    fixture_payload = {"flags": []}
    fixture_queue.write_text(json.dumps(fixture_payload), encoding="utf-8")

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")
    assert result.provenance == "live_feed"

    live_queue = settings.audit_dir / "review-queue-live_feed.json"
    assert live_queue.is_file()
    live_ids = [
        flag["evidence"]["old_quote_id"]
        for flag in json.loads(live_queue.read_text(encoding="utf-8"))["flags"]
    ]
    assert quote_id in live_ids
    assert json.loads(fixture_queue.read_text(encoding="utf-8")) == fixture_payload

    audit = json.loads(
        (settings.audit_dir / f"audit-{REPORT_DATE.isoformat()}.json").read_text(encoding="utf-8")
    )
    assert quote_id in [flag["evidence"]["old_quote_id"] for flag in audit["review_queue"]]


def _archive_refs(cache: BlobCache, source_id: str) -> list[str]:
    article = _success(cache, source_id, route="archive").articles[0]
    return [f"fixture://{source_id}/{Path(str(article.blob_path)).name}"]


def _forbid_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("archive mode must not run live or fixture discovery")

    monkeypatch.setattr("media_quotes.ingestion.collect.collect_live_source", forbidden)
    monkeypatch.setattr(FixtureSource, "list_refs", forbidden)


def test_archive_run_uses_prefetched_refs_without_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    refs = {source_id: _archive_refs(cache, source_id) for source_id in _SOURCES}
    _forbid_discovery(monkeypatch)

    result = run_daily_pipeline(
        settings, report_date=REPORT_DATE, source_mode="archive", prefetched_refs=refs
    )

    assert result.status == "succeeded"
    assert {record.source_id for record in result.records} == set(_SOURCES)
    assert all(record.provenance == "live_feed" for record in result.records)
    assert all("fixtures" not in str(record.article_url) for record in result.records)
    assert result.provenance == "live_feed"
    assert all(item["discovery_route"] == "archive" for item in result.coverage)
    assert result.audit_json_path is not None
    manifest = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert manifest["version_manifest"]["source_mode"] == "archive"
    assert manifest["version_manifest"]["fixture_replay"] is False


def test_archive_unusable_row_is_blocked_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    blocked = [row for row in _load_registry(settings) if row.source_id == "reuters"]
    blocked = [row.model_copy(update={"enabled": False}) for row in blocked]
    monkeypatch.setattr("media_quotes.ingestion.collect._load_registry", lambda _settings: blocked)
    _forbid_discovery(monkeypatch)
    cache = BlobCache(settings.blob_dir)
    refs = {"reuters": _archive_refs(cache, "reuters")}

    result = run_daily_pipeline(
        settings, report_date=REPORT_DATE, source_mode="archive", prefetched_refs=refs
    )

    assert result.status == "failed"
    assert result.gaps[0]["source_id"] == "reuters"
    assert result.gaps[0]["gap_reason"] in {"rights_blocked", "not_enabled"}
    assert result.coverage[0]["status"] == "blocked"
    assert result.coverage[0]["discovery_route"] == "archive"


def test_archive_failed_mandatory_sources_publish_no_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _forbid_discovery(monkeypatch)

    result = run_daily_pipeline(
        settings,
        report_date=REPORT_DATE,
        source_mode="archive",
        prefetched_refs={"guardian": _archive_refs(cache, "guardian")},
    )

    assert result.status == "failed"
    assert result.digest_path is None
    assert result.audit_json_path is not None
    report = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert report["artifacts"]["digest"] == ""


def test_run_scope_is_canonical_for_complete_live_or_archive() -> None:
    assert run_scope("fixtures") is None
    assert run_scope("live") == "live-p-fixture"  # fixture provenance is never canonical
    assert run_scope("live", provenance="live_feed") is None
    assert run_scope("live", provenance="live_feed", tier=None, source_ids=set()) is None
    assert run_scope("live", provenance="manual_sample") == "live-p-manual_sample"
    assert run_scope("blobs", provenance="live_feed") == "blobs"
    assert run_scope("archive", provenance="live_feed") is None
    assert run_scope("live", provenance="live_feed", tier=2) == "live-t2"
    first = run_scope("archive", provenance="live_feed", source_ids={"reuters", "bbc"})
    second = run_scope("archive", provenance="live_feed", source_ids={"bbc", "reuters"})
    assert first == second and first is not None and first.startswith("archive-s-")
    assert len(first.rsplit("-", 1)[-1]) == 8
    assert first != run_scope("archive", provenance="live_feed", source_ids={"guardian"})


def test_source_filtered_scope_includes_run_id_hash() -> None:
    first = run_scope("archive", provenance="live_feed", source_ids={"bbc"}, run_id="run-aaa")
    second = run_scope("archive", provenance="live_feed", source_ids={"bbc"}, run_id="run-bbb")
    assert first is not None and first.startswith("archive-s-")
    assert first != second


def test_tiered_run_scope_includes_a_stable_run_id_hash() -> None:
    first = run_scope("live", provenance="live_feed", tier=1, run_id="run-aaa")
    second = run_scope("live", provenance="live_feed", tier=1, run_id="run-bbb")
    assert first is not None and first.startswith("live-t1-r-")
    assert first != second
    assert first == run_scope("live", provenance="live_feed", tier=1, run_id="run-aaa")
    assert run_scope("live", provenance="live_feed", tier=1) == "live-t1"


def test_tiered_runs_with_distinct_ids_do_not_overwrite_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.observability as observability

    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})
    tracer = MagicMock()
    tracer.start_as_current_span.return_value.__enter__.return_value = MagicMock()
    monkeypatch.setattr(observability, "get_tracer", lambda: tracer)

    day = REPORT_DATE.isoformat()
    results = [
        run_daily_pipeline(
            settings,
            report_date=REPORT_DATE,
            source_mode="live",
            tier=1,
            run_id=f"dagster-{day}-ukraine-war-live-t1-{suffix}",
        )
        for suffix in ("aaaaaaaa", "bbbbbbbb")
    ]

    assert len({result.artifact_scope for result in results}) == 2
    tracer.start_as_current_span.assert_called_with("media_quotes.pipeline.run_daily_pipeline")
    for result in results:
        scope = result.artifact_scope
        assert scope and scope.startswith("live-t1-r-")
        assert (settings.export_dir / "runs" / scope / f"quotes-{day}.jsonl").is_file()
        assert (settings.digest_dir / "runs" / scope / f"{day}.md").is_file()
        assert (settings.audit_dir / "runs" / scope / f"audit-{day}.json").is_file()


def test_run_id_changes_with_scope_but_fixture_id_is_stable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    baseline = _run_id(REPORT_DATE, settings)
    assert baseline == _run_id(REPORT_DATE, settings, scope=None)
    scoped = {
        _run_id(REPORT_DATE, settings, scope=scope)
        for scope in ("archive", "live-t2", "live-p-live_feed", "live-s-abcdef12")
    }
    assert baseline not in scoped
    assert len(scoped) == 4


def _canonical_paths(settings: Settings) -> dict[str, Path]:
    day = REPORT_DATE.isoformat()
    return {
        "export": settings.export_dir / f"quotes-{day}.jsonl",
        "digest": settings.digest_dir / f"{day}.md",
        "audit_json": settings.audit_dir / f"audit-{day}.json",
        "audit_md": settings.audit_dir / f"audit-{day}.md",
    }


def test_scoped_live_runs_never_touch_canonical_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})

    canonical = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")
    assert canonical.artifact_scope is None
    paths = _canonical_paths(settings)
    assert all(path.is_file() for path in paths.values())
    baseline = {name: path.read_bytes() for name, path in paths.items()}

    seen_ids = {canonical.run_id}
    day = REPORT_DATE.isoformat()

    def check_scoped(result: Any, expected_scope: str) -> None:
        assert result.artifact_scope == expected_scope
        assert result.status != "failed"
        assert result.run_id not in seen_ids
        seen_ids.add(result.run_id)
        assert (settings.export_dir / "runs" / expected_scope / f"quotes-{day}.jsonl").is_file()
        assert (settings.digest_dir / "runs" / expected_scope / f"{day}.md").is_file()
        assert (settings.audit_dir / "runs" / expected_scope / f"audit-{day}.json").is_file()
        assert {name: path.read_bytes() for name, path in paths.items()} == baseline

    source_scope = run_scope(
        "live",
        source_ids={"guardian"},
        provenance="live_feed",
        run_id=canonical.run_id,
    )
    assert source_scope is not None
    cases: list[tuple[dict[str, Any], str]] = [
        ({"tier": 1}, "live-t1"),  # Tier 1 is the mandatory baseline
        ({"source_ids": {"guardian"}}, source_scope),
    ]
    for kwargs, expected_scope in cases:
        check_scoped(
            run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live", **kwargs),
            expected_scope,
        )

    sample_cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {src: _success(sample_cache, src, provenance="manual_sample") for src in _SOURCES},
    )
    check_scoped(
        run_daily_pipeline(
            settings, report_date=REPORT_DATE, source_mode="live", provenance="manual_sample"
        ),
        "live-p-manual_sample",
    )

    _forbid_discovery(monkeypatch)
    archived = run_daily_pipeline(
        settings,
        report_date=REPORT_DATE,
        source_mode="archive",
        prefetched_refs={src: _archive_refs(cache, src) for src in _SOURCES},
    )
    # An unfiltered archive backfill is canonical and may replace canonical artifacts.
    assert archived.artifact_scope is None
    assert all(path.is_file() for path in paths.values())


def test_complete_live_run_missing_mandatory_coverage_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    coverage = [{"source_id": "guardian", "quotes": 1, "status": "degraded"}]

    def collect(*args: object, **kwargs: object) -> tuple[Any, ...]:
        return [], coverage, [], [], 0, {}

    monkeypatch.setattr("media_quotes.ingestion.collect._collect", collect)
    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")
    assert result.status == "failed"
    assert result.digest_path is None
    assert result.artifact_scope is None


def test_scoped_persistence_skips_digest_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    settings = _settings(tmp_path, persist_to_postgres=True)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})
    digest_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "media_quotes.db.repository.persist_digest_manifest",
        lambda *args, **kwargs: digest_calls.append(kwargs),
    )

    def constant(value: object):
        return lambda *args, **kwargs: value

    for name, value in (
        ("persist_articles_and_quotes", (1, 1)),
        ("persist_quote_classifications", 1),
        ("persist_obsolescence_flags", 0),
        ("start_pipeline_run", None),
        ("append_audit_events", None),
        ("finish_pipeline_run", None),
    ):
        monkeypatch.setattr(f"media_quotes.db.repository.{name}", constant(value))

    @contextmanager
    def fake_context(_settings: Settings):
        yield MagicMock()

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_context)

    scoped = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live", tier=2)
    assert scoped.artifact_scope is not None
    assert scoped.persistence["digest_id"] == ""
    assert digest_calls == []

    canonical = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")
    assert canonical.artifact_scope is None
    assert canonical.persistence["digest_id"] != ""
    assert len(digest_calls) == 1


def test_all_manual_sample_live_run_is_scoped_and_rewrites_event_run_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.cli.run as cli_run

    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})

    canonical = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")
    assert canonical.artifact_scope is None
    paths = _canonical_paths(settings)
    baseline = {name: path.read_bytes() for name, path in paths.items()}
    live_default_id = _run_id(
        REPORT_DATE,
        settings,
        topic_id=canonical.topic_id,
        provenance="live_feed",
        source_mode="live",
    )
    assert canonical.run_id == live_default_id

    sample_cache = BlobCache(settings.blob_dir)
    _install_collector(
        monkeypatch,
        {src: _success(sample_cache, src, provenance="manual_sample") for src in _SOURCES},
    )
    collected: dict[str, list[str]] = {"run_ids": [], "trace_ids": []}
    real_collect = cli_run._collect

    def spy_collect(settings_arg: Any, **kwargs: Any) -> Any:
        result = real_collect(settings_arg, **kwargs)
        collected["run_ids"] = [str(event.get("run_id")) for event in result[3]]
        collected["trace_ids"] = [
            str(event["trace_id"]) for event in result[3] if event.get("trace_id")
        ]
        return result

    monkeypatch.setattr("media_quotes.ingestion.collect._collect", spy_collect)

    result = run_daily_pipeline(
        settings, report_date=REPORT_DATE, source_mode="live", provenance="manual_sample"
    )

    assert result.provenance == "manual_sample"
    assert result.artifact_scope == "live-p-manual_sample"
    assert result.run_id != live_default_id
    assert result.status != "failed"
    day = REPORT_DATE.isoformat()
    assert (settings.export_dir / "runs" / result.artifact_scope / f"quotes-{day}.jsonl").is_file()
    assert (settings.digest_dir / "runs" / result.artifact_scope / f"{day}.md").is_file()
    assert (settings.audit_dir / "runs" / result.artifact_scope / f"audit-{day}.json").is_file()
    assert {name: path.read_bytes() for name, path in paths.items()} == baseline

    assert collected["run_ids"] and set(collected["run_ids"]) == {result.run_id}
    assert {event["run_id"] for event in result.events} == {result.run_id}
    assert collected["trace_ids"]
    assert [
        event["trace_id"]
        for event in result.events
        if event.get("trace_id") in collected["trace_ids"]
    ] == collected["trace_ids"]


def test_blob_run_settling_to_live_feed_rewrites_coverage_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that settles its provenance must not persist coverage with the provisional id."""
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    settings = _settings(tmp_path, persist_to_postgres=True)
    provisional = _run_id(REPORT_DATE, settings, provenance="fixture")
    actual = _run_id(REPORT_DATE, settings, provenance="live_feed")
    assert provisional != actual

    live_record = _fixture_stamped_record().model_copy(update={"provenance": "live_feed"})
    coverage = [
        {
            "source_id": "guardian",
            "step": "coverage",
            "run_id": provisional,
            "trace_id": provisional,
        }
    ]
    events = [{"step": "coverage", "run_id": provisional, "trace_id": provisional}]
    monkeypatch.setattr(
        "media_quotes.ingestion.collect._collect",
        lambda *args, **kwargs: ([live_record], coverage, [], events, 0, {}),
    )

    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "media_quotes.db.repository.append_audit_events",
        lambda _session, rows, **_kwargs: persisted.extend(rows),
    )

    def constant(value: object):
        return lambda *args, **kwargs: value

    for name, value in (
        ("persist_articles_and_quotes", (0, 0)),
        ("persist_quote_classifications", 0),
        ("persist_obsolescence_flags", 0),
        ("persist_digest_manifest", "digest-id"),
        ("start_pipeline_run", None),
        ("delete_audit_events_for_run", 0),
        ("finish_pipeline_run", None),
    ):
        monkeypatch.setattr(f"media_quotes.db.repository.{name}", constant(value))

    @contextmanager
    def fake_context(_settings: Settings):
        yield MagicMock()

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_context)

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="fixtures")

    assert result.run_id == actual
    assert all(item["run_id"] == actual and item["trace_id"] == actual for item in result.coverage)
    persisted_coverage = [event for event in persisted if event.get("step") == "coverage"]
    assert persisted_coverage
    assert all(
        event["run_id"] == actual and event["trace_id"] == actual for event in persisted_coverage
    )


def test_live_collection_forwards_configured_article_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert Settings(_env_file=None).live_article_limit == 5
    settings = _settings(tmp_path, live_article_limit=7)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _calls, kwargs_seen = _install_collector(
        monkeypatch, {src: _success(cache, src) for src in _SOURCES}
    )

    run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    assert len(kwargs_seen) == len(_SOURCES)
    assert all(kwargs["limit"] == 7 for kwargs in kwargs_seen)


def test_empty_explicit_source_selection_is_rejected_before_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    calls, _ = _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})

    with pytest.raises(ConfigError, match="source_ids cannot be empty"):
        run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live", source_ids=set())

    assert calls == []
    assert not list(tmp_path.rglob("*.jsonl"))
    assert not list(tmp_path.rglob("*.md"))
    assert not list(tmp_path.rglob("audit-*.json"))
    assert not (settings.export_dir / "runs").exists()


def test_one_malformed_ref_does_not_drop_later_articles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    good_ref = _archive_refs(cache, "guardian")[0]
    missing_ref = "fixture://guardian/does-not-exist.html"
    _forbid_discovery(monkeypatch)

    result = run_daily_pipeline(
        settings,
        report_date=REPORT_DATE,
        source_mode="archive",
        prefetched_refs={"guardian": [missing_ref, good_ref]},
        source_ids={"guardian"},
    )

    assert any(record.source_id == "guardian" for record in result.records)
    assert any(
        gap["source_id"] == "guardian"
        and "fetch_parse error" in gap.get("detail", "")
        and missing_ref in gap["detail"]
        for gap in result.gaps
    )
    error_events = [
        event
        for event in result.events
        if event.get("step") == "fetch_parse" and event.get("status") == "error"
    ]
    assert len(error_events) == 1
    assert error_events[0]["error_type"] == "FileNotFoundError"
    cov = next(item for item in result.coverage if item["source_id"] == "guardian")
    assert cov["expected_articles"] == 2
    assert cov["processed"] == 1
    assert cov["status"] == "degraded"


def test_article_config_error_is_not_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    row = next(item for item in _load_registry(settings) if item.source_id == "guardian")
    window_start, _ = _window(REPORT_DATE, settings)

    class BadAdapter:
        mode = "live"

        def fetch(self, ref: str) -> bytes:
            raise ConfigError("quote id space exhausted")

        def policy_flags(self) -> dict[str, Any]:
            return {}

    monkeypatch.setattr(
        "media_quotes.ingestion.collect.build_adapter", lambda *args, **kwargs: BadAdapter()
    )
    with pytest.raises(ConfigError, match="quote id space exhausted"):
        _process_source(
            row,
            settings=settings,
            run_id="r",
            window_start=window_start,
            report_date=REPORT_DATE,
            used_quote_ids=set(),
            source_mode="blobs",
            refs=["fixture://guardian/broken.html"],
        )


def test_digest_inference_failure_does_not_block_artifacts_or_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    settings = _settings(tmp_path, persist_to_postgres=True)
    _only_sources(monkeypatch, settings)
    cache = BlobCache(settings.blob_dir)
    _install_collector(monkeypatch, {src: _success(cache, src) for src in _SOURCES})

    seen_sections: list[str] = []

    class RaisingProvider:
        def infer(self, *, section_id: str, section_name: str, quote_texts: Any) -> str:
            seen_sections.append(section_id)
            raise RuntimeError("provider down")

    monkeypatch.setattr(
        "media_quotes.ai.llm.make_provider", lambda *args, **kwargs: RaisingProvider()
    )

    def constant(value: object):
        return lambda *args, **kwargs: value

    for name, value in (
        ("persist_articles_and_quotes", (1, 1)),
        ("persist_quote_classifications", 1),
        ("persist_obsolescence_flags", 0),
        ("start_pipeline_run", None),
        ("append_audit_events", None),
        ("finish_pipeline_run", None),
    ):
        monkeypatch.setattr(f"media_quotes.db.repository.{name}", constant(value))

    @contextmanager
    def fake_context(_settings: Settings):
        yield MagicMock()

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_context)

    result = run_daily_pipeline(settings, report_date=REPORT_DATE, source_mode="live")

    # Inference failures surface as failed gates; artifacts are still published/disclosed.
    assert result.status == "failed"
    assert result.digest_path is not None and result.digest_path.is_file()
    digest = result.digest_path.read_text(encoding="utf-8")
    marker = "_Section inference unavailable (provider error); quotes above are unaffected._"
    assert marker in digest
    assert "STAND-IN INFERENCE" not in digest
    assert seen_sections and len(seen_sections) == len(set(seen_sections))  # no retry

    assert result.logs_path is not None and result.logs_path.is_file()
    logs = [
        json.loads(line)
        for line in result.logs_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    failed = [event for event in logs if event.get("step") == "digest_inference"]
    assert len(failed) == len(seen_sections)
    assert all(event["status"] == "failed" and "error_type" in event for event in failed)
    assert any(event.get("step") == "digest_inference" for event in result.events)

    assert result.audit_json_path is not None and result.audit_json_path.is_file()
    audit = json.loads(result.audit_json_path.read_text(encoding="utf-8"))
    assert audit["checks"]
    assert result.persistence["digest_id"] != ""


def test_original_quote_text_keeps_published_en_dash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export keeps the published span even when the candidate folds the dash."""
    from media_quotes.ingestion import collect as ingest

    settings = _settings(tmp_path)
    row = next(r for r in _load_registry(settings) if r.source_id == "reuters")
    raw_quote = "Talks \u2013 and support \u2013 continued overnight in Kyiv."
    folded_quote = raw_quote.replace("\u2013", "-")
    text = (
        "Ukraine and Kyiv discussed air defence talks. "
        "Minister Anna Smith said that " + raw_quote + " The briefing ended."
    )
    start = text.index(raw_quote)

    class DashAdapter:
        mode = "fixture_replay"

        def fetch(self, ref: str) -> bytes:
            return b"dash-fixture"

        def parse_metadata(self, raw: bytes, source_url: str | None = None) -> dict[str, Any]:
            return {
                "article_text": text,
                "canonical_url": "https://example.invalid/dash",
                "title": "Dash test",
                "byline": "Jane Reporter",
                "publication_date": REPORT_DATE.isoformat(),
                "tags": ["Ukraine"],
                "quote_spans": [
                    {
                        "quote_text": raw_quote,
                        "char_start": start,
                        "char_end": start + len(raw_quote),
                        "speaker": "Anna Smith",
                        "attribution_span": "said",
                        "section_id": "war_intensity",
                    }
                ],
            }

        def policy_flags(self) -> dict[str, Any]:
            return dict(row.policy_flags)

        def extract_quotes(self, article_text: str) -> list[dict[str, Any]]:
            return [
                {
                    "quote_text": folded_quote,
                    "char_start": start,
                    "char_end": start + len(folded_quote),
                }
            ]

    monkeypatch.setattr(
        "media_quotes.ingestion.collect.build_adapter", lambda *args, **kwargs: DashAdapter()
    )
    records, coverage, *_ = ingest._process_source(
        row,
        settings=settings,
        run_id="run-dash",
        window_start=REPORT_DATE,
        report_date=REPORT_DATE,
        used_quote_ids=set(),
        refs=["fixture://dash"],
    )
    assert records, coverage
    assert records[0].quote_text_original == raw_quote
    assert records[0].quote_text_original != folded_quote


def test_byline_is_never_stamped_as_a_speaker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Byline fallback can attribute a quote, but must not become its speaker."""
    from media_quotes.ingestion import collect as ingest

    settings = _settings(tmp_path)
    row = next(r for r in _load_registry(settings) if r.source_id == "reuters")
    quote = "Officials confirmed the timetable for the new aid package."
    text = (
        "Ukraine and Kyiv discussed air defence talks. "
        "Jane Reporter wrote that " + quote + " The briefing ended."
    )
    start = text.index(quote)

    class BylineAdapter:
        mode = "fixture_replay"

        def fetch(self, ref: str) -> bytes:
            return b"byline-fixture"

        def parse_metadata(self, raw: bytes, source_url: str | None = None) -> dict[str, Any]:
            return {
                "article_text": text,
                "canonical_url": "https://example.invalid/byline",
                "title": "Byline test",
                "byline": "Jane Reporter",
                "publication_date": REPORT_DATE.isoformat(),
                "tags": ["Ukraine"],
                "quote_spans": [
                    {
                        "quote_text": quote,
                        "char_start": start,
                        "char_end": start + len(quote),
                        "speaker": "Jane Reporter",
                        "attribution_span": "wrote",
                    }
                ],
            }

        def policy_flags(self) -> dict[str, Any]:
            return dict(row.policy_flags)

        def extract_quotes(self, article_text: str) -> list[dict[str, Any]]:
            return [{"quote_text": quote, "char_start": start, "char_end": start + len(quote)}]

    monkeypatch.setattr(
        "media_quotes.ingestion.collect.build_adapter", lambda *args, **kwargs: BylineAdapter()
    )
    records, coverage, *_ = ingest._process_source(
        row,
        settings=settings,
        run_id="run-byline",
        window_start=REPORT_DATE,
        report_date=REPORT_DATE,
        used_quote_ids=set(),
        refs=["fixture://byline"],
    )
    assert records, coverage
    assert records[0].speaker == ""
    assert records[0].speaker_resolved is False
