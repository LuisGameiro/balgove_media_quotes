"""Admission probe edge cases that must not turn a valid document into a failure."""

from __future__ import annotations

import socket
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

import media_quotes.ingestion.fetch as fetch
from conftest import settings_for
from media_quotes.ingestion.admission import probe_source_live
from media_quotes.source_configs import SourceConfig

_FEED_XML = """<rss><channel>
<item><title>Front line</title><link>https://www.example.com/article</link>
<pubDate>2026-10-01 00:00:00 GMT</pubDate></item>
</channel></rss>"""


def _config() -> SourceConfig:
    return SourceConfig(
        source_id="probe-news",
        source_name="Probe News",
        homepage_url="https://www.example.com",
        feed_url="https://www.example.com/feed.xml",
        tier=3,
        cadence_hours=24,
        country_region="Global",
        source_type="independent",
        language="en",
        rights_status="pending_counsel_review",
        access_mode="pending_review",
        discovery_method="web",
        archive_start_date=date(2026, 10, 1),
        content_hosts=["www.example.com"],
    )


def test_malformed_content_length_keeps_a_valid_feed_admissible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", resolve)

    def handler(request: httpx.Request) -> httpx.Response:
        body = {
            "/robots.txt": "User-agent: *\nAllow: /\n",
            "/feed.xml": _FEED_XML,
            "/article": (
                '<html><body><p>"The front line remains unstable today."</p></body></html>'
            ),
        }.get(request.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-length": "not-a-number"}, text=body)

    report = probe_source_live(
        _config(),
        settings=settings_for(tmp_path, report_date=date(2026, 11, 24)),
        topic_id="ukraine-war",
        transport=httpx.MockTransport(handler),
    )

    assert report["feed_entries_found"] == 1
    assert report["feed_depth_ok"] is True
    assert report["admission_ready"] is True
    assert report["errors"] == []


def test_probe_gates_every_get_with_one_bucket_and_locks_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import media_quotes.ingestion.admission as admission
    from media_quotes.ingestion.fetch import TokenBucket

    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", resolve)

    buckets: list[TokenBucket] = []
    gated: list[float] = []

    class SpyBucket(TokenBucket):
        def __init__(self, rate_per_second: float) -> None:
            super().__init__(rate_per_second)
            buckets.append(self)

        def allow(self, now: float) -> bool:
            gated.append(now)
            return True

    monkeypatch.setattr(admission, "TokenBucket", SpyBucket)

    real_write = admission.atomic_write_text
    lock_held: list[bool] = []

    def spy_write(path: Path, text: str) -> None:
        lock_held.append(path.with_name(f".{path.name}.lock").exists())
        real_write(path, text)

    monkeypatch.setattr(admission, "atomic_write_text", spy_write)

    def handler(request: httpx.Request) -> httpx.Response:
        body = {
            "/robots.txt": "User-agent: *\nAllow: /\n",
            "/feed.xml": _FEED_XML,
            "/article": '<html><body><p>"The front line remains unstable today."</p></body></html>',
        }.get(request.url.path)
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404)

    report = probe_source_live(
        _config(),
        settings=settings_for(tmp_path, report_date=date(2026, 11, 24)),
        topic_id="ukraine-war",
        transport=httpx.MockTransport(handler),
    )

    assert report["network_calls"] == 3
    assert len(buckets) == 1
    assert len(gated) == 3  # robots, feed and sample share the same gate
    assert lock_held == [True]
    report_path = Path(report["report_path"])
    assert not report_path.with_name(f".{report_path.name}.lock").exists()


def test_robots_skipped_candidate_is_not_first_hand_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", resolve)

    def handler(request: httpx.Request) -> httpx.Response:
        body = {
            "/robots.txt": "User-agent: *\nDisallow: /\n",
            "/feed.xml": _FEED_XML,
        }.get(request.url.path)
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404)

    report = probe_source_live(
        _config(),
        settings=settings_for(tmp_path, report_date=date(2026, 11, 24)),
        topic_id="ukraine-war",
        transport=httpx.MockTransport(handler),
    )

    assert report["network_calls"] == 2  # robots + feed; sample skipped for robots
    assert report["sample_url"] == ""
    assert report["errors"]
    assert any("robots.txt disallows" in error for error in report["errors"])
    assert report["first_hand_check_ok"] is False
    assert report["admission_ready"] is False
