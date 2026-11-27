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
