"""Live collector: official feeds only, with per-article failures disclosed as gaps."""

from __future__ import annotations

import inspect
import socket
from pathlib import Path

import httpx
import pytest

import media_quotes.ingestion.live as live
from media_quotes.adapters import BlobCache
from media_quotes.exceptions import SourceNotPermitted
from media_quotes.ingestion.fetch import FetchPolicy
from media_quotes.ingestion.live import (
    FetchedArticle,
    collect_live_source,
    fetch_feed_documents,
    fetch_url_documents,
)
from media_quotes.registry import SourceRegistryRow
from media_quotes.source_configs import load_source_config

BBC = load_source_config("bbc")
ROW: SourceRegistryRow = BBC.to_registry_row()
POLICY = FetchPolicy(requests_per_second=1000.0)


def as_async(fn: object) -> object:
    """Wrap a sync fake so it can replace an async collector helper."""
    if inspect.iscoroutinefunction(fn):
        return fn

    async def wrapped(*args: object, **kwargs: object) -> object:
        return fn(*args, **kwargs)  # type: ignore[operator]

    return wrapped


@pytest.fixture(autouse=True)
def _global_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """check_dns=True must stay offline; resolve every host to a global IP."""

    def fake_getaddrinfo(host: str, port: int, **kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def _article(url: str, *, error: str = "") -> FetchedArticle:
    return FetchedArticle(
        url=url,
        title="Story",
        raw=b"" if error else b"article bytes",
        sha256="" if error else "abc",
        blob_path="" if error else "blob.html",
        error=error,
        provenance="live_feed",
        discovered_via="official_feed",
    )


def test_fetched_article_provenance_and_blob_sidecar(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>article bytes</html>")

    cache = BlobCache(tmp_path)
    good_url = "https://www.bbc.co.uk/news/one"
    items = [
        {"title": "BBC story", "url": good_url, "published": "2026-11-24"},
        {"title": "Bad story", "url": "https://unregistered.example/x", "published": ""},
    ]
    articles = fetch_url_documents(
        ROW,
        items,
        policy=POLICY,
        cache=cache,
        extra_hosts=frozenset({"www.bbc.co.uk"}),
        transport=httpx.MockTransport(handler),
    )

    assert len(articles) == 2
    good, bad = articles
    assert good.error == ""
    assert good.provenance == "live_feed"
    assert good.discovered_via == "official_feed"
    assert good.raw == b"<html>article bytes</html>"
    assert Path(good.blob_path).read_bytes() == good.raw
    meta = cache.read_meta(ROW.source_id, good.sha256)
    assert meta["url"] == good_url
    assert meta["title"] == "BBC story"
    assert meta["published"] == "2026-11-24"
    assert meta["source_id"] == ROW.source_id
    assert meta["provenance"] == "live_feed"
    assert meta["discovered_via"] == "official_feed"

    # An unregistered host becomes a per-article error instead of aborting the batch.
    assert "not registered" in bad.error
    assert bad.provenance == "live_feed"
    assert bad.discovered_via == "official_feed"


def test_malformed_feed_xml_is_disclosed_as_collector_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<rss><channel><item></rss>")

    transport = httpx.MockTransport(handler)
    with pytest.raises(ValueError, match="invalid feed XML"):
        fetch_feed_documents(
            ROW,
            BBC.feed_url,
            policy=POLICY,
            topic_pack=None,
            require_topic=False,
            limit=1,
            transport=transport,
        )

    result = collect_live_source(
        ROW,
        feed_url=BBC.feed_url,
        topic_pack=None,
        policy=POLICY,
        source_config=BBC,
        transport=transport,
    )
    assert result.errors
    assert "invalid feed XML" in result.errors[0]


def test_fetch_feed_documents_walks_sitemap_index() -> None:
    """A sitemap index is followed to its child urlset; sniffing is case-insensitive."""
    index = "https://www.bbc.co.uk/sitemap-index.xml"
    child = "https://www.bbc.co.uk/sitemap-child.xml"
    article = "https://www.bbc.co.uk/news/one"
    index_xml = (
        '<SITEMAPINDEX xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<SITEMAP><LOC>{child}</LOC></SITEMAP>"
        "</SITEMAPINDEX>"
    )
    child_xml = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{article}</loc><lastmod>2026-11-24</lastmod></url>"
        "</urlset>"
    )
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        # DNS pinning rewrites the URL to an IP; the Host header keeps the original name.
        url = f"https://{request.headers.get('Host', '')}{request.url.path}"
        requested.append(url)
        if url == index:
            return httpx.Response(200, content=index_xml.encode())
        if url == child:
            return httpx.Response(200, content=child_xml.encode())
        return httpx.Response(200, content=b"<html>article</html>")

    items, articles = fetch_feed_documents(
        ROW,
        index,
        policy=POLICY,
        topic_pack=None,
        require_topic=False,
        extra_hosts=frozenset({"www.bbc.co.uk"}),
        transport=httpx.MockTransport(handler),
    )

    assert [item["url"] for item in items] == [article]
    assert [article.url for article in articles] == [article]
    assert articles[0].error == ""
    assert requested == [index, child, article]


def test_collect_live_source_uses_one_shared_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    def fake_feed(
        *args: object, **kwargs: object
    ) -> tuple[list[dict[str, str]], list[FetchedArticle]]:
        seen.append(kwargs["bucket"])
        return [], []

    monkeypatch.setattr(live, "fetch_feed_documents_async", as_async(fake_feed))
    collect_live_source(
        ROW,
        feed_url=BBC.feed_url,
        topic_pack=None,
        policy=POLICY,
        source_config=BBC,
    )
    assert len(seen) == 1


def test_collect_live_source_forwards_article_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    def fake_feed(
        *args: object, **kwargs: object
    ) -> tuple[list[dict[str, str]], list[FetchedArticle]]:
        seen.append(kwargs.get("limit"))
        return [], []

    monkeypatch.setattr(live, "fetch_feed_documents_async", as_async(fake_feed))
    collect_live_source(
        ROW,
        feed_url=BBC.feed_url,
        topic_pack=None,
        policy=POLICY,
        source_config=BBC,
        limit=5,
    )
    assert seen == [5]


def test_unusable_row_raises_source_not_permitted() -> None:
    unusable = ROW.model_copy(update={"enabled": False})
    assert not unusable.usable
    with pytest.raises(SourceNotPermitted):
        collect_live_source(
            unusable,
            feed_url=BBC.feed_url,
            topic_pack=None,
            policy=POLICY,
            source_config=BBC,
        )
