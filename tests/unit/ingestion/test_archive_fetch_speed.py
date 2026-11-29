"""Bounded concurrency, retry and verified-date cache for archive body fetches."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import httpx
import pytest

from media_quotes.adapters import BlobCache
from media_quotes.ingestion import live
from media_quotes.ingestion.fetch import FetchPolicy
from media_quotes.ingestion.live import fetch_url_documents
from media_quotes.registry import load_sources_csv

CSV = Path(__file__).resolve().parents[3] / "data/sources.csv"
ROW = next(row for row in load_sources_csv(CSV) if row.source_id == "guardian_api")
APPROVED = ROW.model_copy(
    update={
        "enabled": True,
        "rights_status": "api_permitted",
        "access_mode": "official_api",
        "license_reference": "TRACK-A-TEST",
    }
)
POLICY = FetchPolicy(requests_per_second=1000.0)
ITEMS = [
    {"url": f"https://example.invalid/article-{index}", "title": f"Story {index}"}
    for index in range(8)
]


@pytest.fixture(autouse=True)
def _offline_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(host: str, port: int, **kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


def test_concurrent_fetch_preserves_input_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = 0
    peak = 0

    async def fake_fetch(url: str, **kwargs: object) -> tuple[bytes, str]:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return b"<html>article</html>", "a" * 64

    monkeypatch.setattr(live, "fetch_bytes", fake_fetch)
    articles = fetch_url_documents(
        APPROVED,
        ITEMS,
        policy=POLICY,
        cache=BlobCache(tmp_path),
        extra_hosts=frozenset({"example.invalid"}),
        concurrency=4,
    )

    assert [article.url for article in articles] == [item["url"] for item in ITEMS]
    assert all(article.error == "" for article in articles)
    assert peak > 1  # the semaphore let several fetches overlap


def test_concurrent_waiters_do_not_hit_the_rate_limit(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>article</html>")

    articles = fetch_url_documents(
        APPROVED,
        ITEMS,
        policy=FetchPolicy(requests_per_second=100.0),
        cache=BlobCache(tmp_path),
        extra_hosts=frozenset({"example.invalid"}),
        transport=httpx.MockTransport(handler),
        concurrency=8,
    )

    assert len(articles) == len(ITEMS)
    assert all("rate limit" not in article.error for article in articles)


def test_429_is_retried_with_bounded_delay(tmp_path: Path) -> None:
    calls: list[str] = []
    delays: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, content=b"<html>article</html>")

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    articles = fetch_url_documents(
        APPROVED,
        ITEMS[:1],
        policy=POLICY,
        cache=BlobCache(tmp_path),
        extra_hosts=frozenset({"example.invalid"}),
        transport=httpx.MockTransport(handler),
        concurrency=2,
        max_retries=2,
        sleep=fake_sleep,
    )

    assert articles[0].error == ""
    assert len(calls) == 2
    assert delays == [0.0]


def test_401_is_not_retried(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(401)

    articles = fetch_url_documents(
        APPROVED,
        ITEMS[:1],
        policy=POLICY,
        cache=BlobCache(tmp_path),
        extra_hosts=frozenset({"example.invalid"}),
        transport=httpx.MockTransport(handler),
        max_retries=2,
    )

    assert len(calls) == 1
    assert "401" in articles[0].error


def test_url_date_index_roundtrip(tmp_path: Path) -> None:
    cache = BlobCache(tmp_path)
    assert cache.read_url_dates("guardian_api") == {}
    cache.write_url_dates(
        "guardian_api",
        {"https://example.invalid/old": "2026-09-30", "https://example.invalid/new": "2026-10-01"},
    )
    assert cache.read_url_dates("guardian_api") == {
        "https://example.invalid/old": "2026-09-30",
        "https://example.invalid/new": "2026-10-01",
    }
    with pytest.raises(ValueError, match="invalid source id"):
        cache.write_url_dates("../escape", {})
