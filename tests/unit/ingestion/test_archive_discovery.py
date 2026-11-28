"""Pass 3: rights-gated historical archive discovery from approved source routes."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest

from media_quotes.adapters import BlobCache
from media_quotes.exceptions import SourceNotPermitted
from media_quotes.ingestion import archive as archive_module
from media_quotes.ingestion.archive import (
    ArchiveDiscoveryResult,
    HistoricalArticle,
    discover_historical_articles,
)
from media_quotes.ingestion.fetch import FetchPolicy, TokenBucket
from media_quotes.ingestion.live import fetch_url_documents
from media_quotes.source_configs import SourceConfig, SourceRouteConfig

START = date(2026, 10, 1)
END = date(2026, 11, 30)
POLICY = FetchPolicy(requests_per_second=1000.0)
HOME = "https://www.example.com"


@pytest.fixture(autouse=True)
def _global_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """check_dns=True in fetch_url_documents must stay offline."""

    def fake_getaddrinfo(host: str, port: int, **kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def _route(
    route_id: str,
    url: str,
    *,
    route_type: str = "rss",
    topic_id: str = "ukraine",
    approved: bool = True,
) -> SourceRouteConfig:
    return SourceRouteConfig(
        route_id=route_id,
        route_type=route_type,
        discovery_url=url,
        topic_rule_id=f"{topic_id}-v1",
        topic_id=topic_id,
        approved=approved,
        license_reference="LIC-ARCHIVE-1",
    )


def _config(routes: list[SourceRouteConfig]) -> SourceConfig:
    return SourceConfig(
        source_id="archive-news",
        source_name="Archive News",
        homepage_url=f"{HOME}/",
        feed_url="https://feeds.example.com/rss.xml",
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
        routes=routes,
    )


def _transport(
    pages: Mapping[str, bytes | str], requested: list[str] | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        # DNS pinning connects to the validated IP but keeps the original name in Host.
        # Reconstruct that original URL so pages stay keyed by configured hostnames.
        parts = urlsplit(str(request.url))
        try:
            ipaddress.ip_address(parts.hostname or "")
        except ValueError:
            url = str(request.url)
        else:
            url = urlunsplit(
                (
                    parts.scheme,
                    request.headers.get("Host", parts.netloc),
                    parts.path,
                    parts.query,
                    parts.fragment,
                )
            )
        if requested is not None:
            requested.append(url)
        body = pages.get(url)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, content=body.encode() if isinstance(body, str) else body)

    return httpx.MockTransport(handler)


def _discover(
    config: SourceConfig,
    transport: httpx.AsyncBaseTransport,
    *,
    limit: int = 1000,
    max_sitemaps: int = 25,
) -> ArchiveDiscoveryResult:
    return discover_historical_articles(
        config.to_registry_row(),
        config,
        start=START,
        end=END,
        topic_id="ukraine",
        policy=POLICY,
        limit=limit,
        max_sitemaps=max_sitemaps,
        transport=transport,
    )


def _rss(*entries: tuple[str, str, str]) -> str:
    items = []
    for url, title, published in entries:
        pub = f"<pubDate>{published}</pubDate>" if published else ""
        items.append(f"<item><title>{title}</title><link>{url}</link>{pub}</item>")
    return f"<rss><channel>{''.join(items)}</channel></rss>"


def _urlset(*entries: tuple[str, str]) -> str:
    urls = []
    for url, lastmod in entries:
        mod = f"<lastmod>{lastmod}</lastmod>" if lastmod else ""
        urls.append(f"<url><loc>{url}</loc>{mod}</url>")
    return (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(urls) + "</urlset>"
    )


def _sitemapindex(*locs: str) -> str:
    entries = "".join(f"<sitemap><loc>{loc}</loc></sitemap>" for loc in locs)
    return (
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + entries
        + "</sitemapindex>"
    )


def test_sitemapindex_recursion() -> None:
    index = f"{HOME}/sitemap.xml"
    child = f"{HOME}/sitemap-a.xml"
    nested_index = f"{HOME}/sitemap-index-2.xml"
    grandchild = f"{HOME}/sitemap-b.xml"
    pages = {
        index: _sitemapindex(child, nested_index),
        child: _urlset(("https://www.example.com/news/a", "2026-10-05")),
        nested_index: _sitemapindex(grandchild),
        grandchild: _urlset(("https://www.example.com/news/b", "2026-11-02")),
    }
    requested: list[str] = []
    config = _config([_route("sitemap-main", index, route_type="sitemap")])

    result = _discover(config, _transport(pages, requested))

    assert result.errors == []
    assert result.sitemaps_fetched == 4
    assert [c.url for c in result.candidates] == [
        "https://www.example.com/news/a",
        "https://www.example.com/news/b",
    ]
    assert [c.discovery_url for c in result.candidates] == [child, grandchild]
    assert set(requested) == {index, child, nested_index, grandchild}


def test_excluded_path_prefixes_drop_sport_and_video_before_fetch() -> None:
    feed = "https://feeds.example.com/archive.xml"
    pages = {
        feed: _rss(
            ("https://www.example.com/news/ukraine", "Ukraine", "2026-10-05"),
            ("https://www.example.com/sport/football", "Sport", "2026-10-05"),
            ("https://www.example.com/news/videos/clip", "Video", "2026-10-05"),
        )
    }
    config = _config([_route("rss-main", feed)]).model_copy(
        update={"excluded_path_prefixes": ["/sport/", "/news/videos/"]}
    )

    result = _discover(config, _transport(pages))

    assert result.errors == []
    assert [c.url for c in result.candidates] == ["https://www.example.com/news/ukraine"]


def test_titled_entries_are_not_gated_in_shared_discovery() -> None:
    from media_quotes.topics import load_topic_pack

    feed = "https://feeds.example.com/archive.xml"
    pages = {
        feed: _rss(
            ("https://www.example.com/news/ukraine", "Ukraine war front line", "2026-10-05"),
            ("https://www.example.com/news/cake", "Best cake recipes", "2026-10-05"),
            ("https://www.example.com/news/untitled", "", "2026-10-05"),
        )
    }
    config = _config([_route("rss-main", feed)])
    result = discover_historical_articles(
        config.to_registry_row(),
        config,
        start=START,
        end=END,
        topic_id="ukraine",
        policy=POLICY,
        limit=100,
        transport=_transport(pages),
        topic_pack=load_topic_pack("ukraine-war"),
    )

    # Topic filtering belongs to the brute route and the pipeline, not shared discovery.
    assert [c.url for c in result.candidates] == [
        "https://www.example.com/news/ukraine",
        "https://www.example.com/news/cake",
        "https://www.example.com/news/untitled",
    ]


def test_stale_sitemap_children_are_skipped_when_opted_in() -> None:
    index = f"{HOME}/sitemap.xml"
    stale = f"{HOME}/stale.xml"
    fresh = f"{HOME}/fresh.xml"
    nested = f"{HOME}/nested-index.xml"
    nested_stale = f"{HOME}/nested-stale.xml"
    nested_fresh = f"{HOME}/nested-fresh.xml"

    def index_xml(*children: tuple[str, str]) -> str:
        entries = "".join(
            f"<sitemap><loc>{loc}</loc><lastmod>{lastmod}</lastmod></sitemap>"
            for loc, lastmod in children
        )
        return (
            '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + entries
            + "</sitemapindex>"
        )

    pages = {
        index: index_xml(
            (stale, "2026-09-01T00:00:00Z"),
            (fresh, "2026-10-05T00:00:00Z"),
            (nested, "2026-10-06T00:00:00Z"),
        ),
        stale: _urlset(("https://www.example.com/news/old", "2026-10-02")),
        fresh: _urlset(("https://www.example.com/news/new", "2026-10-05")),
        nested: index_xml(
            (nested_stale, "2026-09-02T00:00:00Z"),
            (nested_fresh, "2026-10-07T00:00:00Z"),
        ),
        nested_stale: _urlset(("https://www.example.com/news/old-2", "2026-10-02")),
        nested_fresh: _urlset(("https://www.example.com/news/new-2", "2026-10-07")),
    }
    requested: list[str] = []
    config = _config([_route("sitemap-main", index, route_type="sitemap")]).model_copy(
        update={"skip_stale_sitemap_children": True}
    )

    result = _discover(config, _transport(pages, requested))

    assert [c.url for c in result.candidates] == [
        "https://www.example.com/news/new",
        "https://www.example.com/news/new-2",
    ]
    assert stale not in requested
    assert nested_stale not in requested  # stale filtering also applies inside nested indexes
    assert fresh in requested
    assert nested_fresh in requested
    assert result.sitemaps_fetched == 4


def test_date_filtering_keeps_in_range_and_undated_candidates() -> None:
    feed = "https://feeds.example.com/archive.xml"
    pages = {
        feed: _rss(
            ("https://www.example.com/news/old", "Old", "2026-09-30"),
            ("https://www.example.com/news/in", "In", "2026-10-15"),
            ("https://www.example.com/news/future", "Future", "2026-12-01"),
            ("https://www.example.com/news/undated", "Undated", ""),
        )
    }
    config = _config([_route("rss-main", feed)])

    result = _discover(config, _transport(pages))

    assert result.errors == []
    assert result.sitemaps_fetched == 0
    assert [c.url for c in result.candidates] == [
        "https://www.example.com/news/in",
        "https://www.example.com/news/undated",
    ]
    assert [c.published for c in result.candidates] == ["2026-10-15", ""]


def test_rss_archive_uses_only_approved_topic_routes() -> None:
    good = "https://feeds.example.com/archive.xml"
    other_topic = "https://feeds.example.com/other.xml"
    unapproved = "https://feeds.example.com/blocked.xml"
    pages = {
        good: _rss(("https://www.example.com/news/good", "Good", "2026-10-10")),
        other_topic: _rss(("https://www.example.com/news/other", "Other", "2026-10-10")),
        unapproved: _rss(("https://www.example.com/news/blocked", "Blocked", "2026-10-10")),
    }
    routes = [
        _route("rss-good", good),
        _route("rss-other", other_topic, topic_id="other"),
        _route("rss-blocked", unapproved, approved=False),
    ]
    requested: list[str] = []

    result = _discover(_config(routes), _transport(pages, requested))

    assert requested == [good]
    assert result.errors == []
    assert len(result.candidates) == 1
    candidate: HistoricalArticle = result.candidates[0]
    assert candidate.source_id == "archive-news"
    assert candidate.url == "https://www.example.com/news/good"
    assert candidate.title == "Good"
    assert candidate.published == "2026-10-10"
    assert candidate.discovery_url == good


def test_child_sitemap_host_is_rejected_before_fetch() -> None:
    index = f"{HOME}/sitemap.xml"
    evil = "https://evil.example.org/sitemap.xml"
    good = f"{HOME}/sitemap-good.xml"
    pages = {
        index: _sitemapindex(evil, good),
        evil: _urlset(("https://evil.example.org/news/x", "2026-10-05")),
        good: _urlset(("https://www.example.com/news/y", "2026-10-06")),
    }
    requested: list[str] = []
    config = _config([_route("sitemap-main", index, route_type="sitemap")])

    result = _discover(config, _transport(pages, requested))

    assert [c.url for c in result.candidates] == ["https://www.example.com/news/y"]
    assert result.sitemaps_fetched == 2
    assert evil not in requested
    assert any("child sitemap" in error and "evil.example.org" in error for error in result.errors)


def test_private_ip_discovery_url_is_rejected_before_transport_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def private_dns(host: str, port: int, **kwargs: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port))]

    monkeypatch.setattr(socket, "getaddrinfo", private_dns)
    feed = "https://feeds.example.com/archive.xml"
    requested: list[str] = []

    result = _discover(_config([_route("rss-main", feed)]), _transport({}, requested))

    assert requested == []
    assert result.candidates == []
    assert any("non-global IP" in error for error in result.errors)


def test_private_ip_child_sitemap_is_not_fetched(monkeypatch: pytest.MonkeyPatch) -> None:
    index = f"{HOME}/sitemap.xml"
    child = "https://feeds.example.com/sitemap-private.xml"

    def dns(host: str, port: int, **kwargs: object) -> list[tuple[object, ...]]:
        ip = "93.184.216.34" if host == "www.example.com" else "10.0.0.7"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", dns)
    requested: list[str] = []
    pages = {
        index: _sitemapindex(child),
        child: _urlset(("https://www.example.com/news/x", "2026-10-05")),
    }
    config = _config([_route("sitemap-main", index, route_type="sitemap")])

    result = _discover(config, _transport(pages, requested))

    assert index in requested
    assert child not in requested
    assert result.sitemaps_fetched == 1
    assert any("child sitemap" in error and "non-global IP" in error for error in result.errors)


def test_dedupe_and_limit() -> None:
    sitemap = f"{HOME}/sitemap.xml"
    pages = {
        sitemap: _urlset(
            ("https://www.example.com/news/a", "2026-10-01"),
            ("https://www.example.com/news/a", "2026-10-02"),
            ("https://www.example.com/news/b", "2026-10-03"),
            ("https://www.example.com/news/c", "2026-10-04"),
        )
    }
    config = _config([_route("sitemap-main", sitemap, route_type="sitemap")])
    transport = _transport(pages)

    deduped = _discover(config, transport, limit=100)
    assert [c.url for c in deduped.candidates] == [
        "https://www.example.com/news/a",
        "https://www.example.com/news/b",
        "https://www.example.com/news/c",
    ]

    limited = _discover(config, transport, limit=2)
    assert [c.url for c in limited.candidates] == [
        "https://www.example.com/news/a",
        "https://www.example.com/news/b",
    ]


def test_unsupported_api_route_and_json_payload_are_errors() -> None:
    api = f"{HOME}/api/articles"
    json_feed = f"{HOME}/feed.json"
    pages = {api: '{"articles": []}', json_feed: '{"items": []}'}
    routes = [
        _route("api-route", api, route_type="api"),
        _route("json-route", json_feed),
    ]

    result = _discover(_config(routes), _transport(pages))

    assert result.candidates == []
    assert any("unsupported route type 'api'" in error for error in result.errors)
    assert any(
        "unsupported discovery payload" in error and "feed.json" in error for error in result.errors
    )


def test_provenance_stamping_through_fetch_url_documents(tmp_path: Path) -> None:
    url = "https://www.example.com/news/archive"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>archive article</html>")

    cache = BlobCache(tmp_path)
    row = _config([]).to_registry_row()
    items = [{"url": url, "title": "Archive story", "published": "2026-10-15"}]

    articles = fetch_url_documents(
        row,
        items,
        policy=POLICY,
        cache=cache,
        transport=httpx.MockTransport(handler),
        provenance="live_feed",
        discovered_via="archive",
    )

    assert len(articles) == 1
    article = articles[0]
    assert article.error == ""
    assert article.provenance == "live_feed"
    assert article.discovered_via == "archive"
    meta = cache.read_meta(row.source_id, article.sha256)
    assert meta["provenance"] == "live_feed"
    assert meta["discovered_via"] == "archive"

    defaults = fetch_url_documents(
        row,
        items,
        policy=POLICY,
        cache=cache,
        transport=httpx.MockTransport(handler),
    )
    assert defaults[0].provenance == "live_feed"
    assert defaults[0].discovered_via == "official_feed"


def test_unusable_row_is_refused_before_any_network_call() -> None:
    feed = "https://feeds.example.com/archive.xml"
    config = _config([_route("rss-main", feed)])
    row = config.to_registry_row().model_copy(update={"enabled": False})
    assert not row.usable
    requested: list[str] = []
    pages = {feed: _rss(("https://www.example.com/news/a", "A", "2026-10-15"))}
    transport = _transport(pages, requested)

    with pytest.raises(SourceNotPermitted, match="not permitted for archive discovery"):
        discover_historical_articles(
            row,
            config,
            start=START,
            end=END,
            topic_id="ukraine",
            policy=POLICY,
            transport=transport,
        )

    assert requested == []


_BRUTE_TEMPLATE = "https://www.example.com/sitemap/{ym}/{dd}/{part}/"
_BRUTE_PAGE = """<html><body>
<a href="/world/europe/ukraine-front-2026-10-01/">Ukraine front line report</a>
<a href="/business/sanctions-2026-10-01/">Ukraine sanctions widen</a>
<a href="/sport/football-2026-10-01/">Football results</a>
</body></html>"""
_BRUTE_EMPTY = b"<html><body>We don't have any articles published on this day.</body></html>"


class _UkrainePack:
    """Duck-typed topic pack matching the gate and screening call shapes."""

    def all_quick_keywords(self) -> tuple[str, ...]:
        return ("ukraine",)

    def is_relevant(
        self, text: str, *, title: str = "", url: str = "", tags: tuple[str, ...] = ()
    ) -> bool:
        return "ukraine" in f"{text} {url}".lower()


def _brute_route(path_prefixes: list[str], *, max_articles_per_day: int = 0) -> SourceRouteConfig:
    return SourceRouteConfig(
        route_id="brute-main",
        route_type="brute",
        discovery_url=_BRUTE_TEMPLATE,
        topic_rule_id="ukraine-v1",
        topic_id="ukraine",
        approved=True,
        license_reference="LIC-ARCHIVE-1",
        path_prefixes=path_prefixes,
        max_articles_per_day=max_articles_per_day,
    )


def _discover_window(
    config: SourceConfig,
    transport: httpx.AsyncBaseTransport,
    start: date,
    end: date,
    *,
    topic_pack: object | None = None,
    page_fetcher: object | None = None,
) -> ArchiveDiscoveryResult:
    return discover_historical_articles(
        config.to_registry_row(),
        config,
        start=start,
        end=end,
        topic_id="ukraine",
        policy=POLICY,
        transport=transport,
        topic_pack=topic_pack,  # type: ignore[arg-type]
        page_fetcher=page_fetcher,  # type: ignore[arg-type]
    )


def test_brute_route_walks_parts_filters_sections_and_continues_after_empty_page() -> None:
    page_two = (
        "<html><body>"
        '<a href="/world/ukraine-drones-2026-10-02/">Ukraine drone strikes</a>'
        '<a href="/markets/oil-2026-10-02/">Oil prices slip</a>'
        "</body></html>"
    )
    late_page = (
        "<html><body>"
        '<a href="/world/ukraine-late-2026-10-01/">Ukraine late update</a>'
        "</body></html>"
    )
    pages = {
        "https://www.example.com/sitemap/2026-10/01/1/": _BRUTE_PAGE,
        "https://www.example.com/sitemap/2026-10/01/2/": _BRUTE_EMPTY,
        "https://www.example.com/sitemap/2026-10/01/3/": late_page,
        "https://www.example.com/sitemap/2026-10/02/1/": page_two,
        "https://www.example.com/sitemap/2026-10/02/2/": _BRUTE_EMPTY,
    }
    requested: list[str] = []
    config = _config([_brute_route(["/world/", "/business/"])])

    result = _discover_window(
        config,
        _transport(pages, requested),
        date(2026, 10, 1),
        date(2026, 10, 2),
        topic_pack=_UkrainePack(),
    )

    assert all("failed to fetch" in error for error in result.errors)
    assert result.sitemaps_fetched == 5
    # The sport link fails the section prefix; the markets link fails the topic screen.
    assert [c.url for c in result.candidates] == [
        "https://www.example.com/world/europe/ukraine-front-2026-10-01/",
        "https://www.example.com/business/sanctions-2026-10-01/",
        "https://www.example.com/world/ukraine-late-2026-10-01/",
        "https://www.example.com/world/ukraine-drones-2026-10-02/",
    ]
    assert [c.published for c in result.candidates] == [
        "2026-10-01",
        "2026-10-01",
        "2026-10-01",
        "2026-10-02",
    ]
    assert all(c.discovery_url in pages for c in result.candidates)
    assert any("/01/3/" in url for url in requested)  # empty part 2 did not end the day


def test_brute_route_without_topic_pack_keeps_all_section_links() -> None:
    pages = {
        "https://www.example.com/sitemap/2026-10/01/1/": _BRUTE_PAGE,
        "https://www.example.com/sitemap/2026-10/01/2/": _BRUTE_EMPTY,
    }
    config = _config([_brute_route([])])

    result = _discover_window(
        config, _transport(pages), date(2026, 10, 1), date(2026, 10, 1), topic_pack=None
    )

    assert all("failed to fetch" in error for error in result.errors)
    assert len(result.candidates) == 3  # no prefixes and no gate: every link survives


def test_brute_route_records_one_gap_per_blocked_day() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, content=b"denied")

    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config, httpx.MockTransport(handler), date(2026, 10, 1), date(2026, 10, 2)
    )

    assert result.candidates == []
    # Two consecutive blocked parts end the day instead of retrying all twenty.
    assert len(result.errors) == 4
    assert all("failed to fetch" in error for error in result.errors)
    assert result.sitemaps_fetched == 0


def test_brute_route_tries_part_two_after_part_one_is_blocked() -> None:
    pages = {
        "https://www.example.com/sitemap/2026-10/01/2/": (
            '<html><body><a href="/world/ukraine-live-2026-10-01/">Ukraine live updates</a>'
            "</body></html>"
        ),
        "https://www.example.com/sitemap/2026-10/01/3/": _BRUTE_EMPTY,
    }
    requested: list[str] = []
    transport = _transport(pages, requested)

    def handler(request: httpx.Request) -> httpx.Response:
        if "/sitemap/2026-10/01/1/" in str(request.url):
            return httpx.Response(401, content=b"denied")
        return transport.handle_request(request)

    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config,
        httpx.MockTransport(handler),
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=_UkrainePack(),
    )

    assert [c.url for c in result.candidates] == [
        "https://www.example.com/world/ukraine-live-2026-10-01/"
    ]
    assert "401" in result.errors[0]  # part 1 blocked, part 2 recovered
    assert requested == [
        "https://www.example.com/sitemap/2026-10/01/2/",
        "https://www.example.com/sitemap/2026-10/01/3/",
        "https://www.example.com/sitemap/2026-10/01/4/",
    ]  # part 3 empty, part 4 fails: two misses end the day


def test_brute_route_stops_after_two_off_topic_pages() -> None:
    football = (
        '<html><body><a href="/world/football-2026-10-01/">Football results</a></body></html>'
    )
    pages = {
        "https://www.example.com/sitemap/2026-10/01/1/": football,
        "https://www.example.com/sitemap/2026-10/01/2/": football,
        "https://www.example.com/sitemap/2026-10/01/3/": (
            '<html><body><a href="/world/ukraine-late-2026-10-01/">Ukraine late update</a>'
            "</body></html>"
        ),
    }
    requested: list[str] = []
    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config,
        _transport(pages, requested),
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=_UkrainePack(),
    )

    assert result.candidates == []
    assert requested == [
        "https://www.example.com/sitemap/2026-10/01/1/",
        "https://www.example.com/sitemap/2026-10/01/2/",
    ]  # off-topic pages end the day; part 3 is never fetched


def test_brute_screen_drops_irrelevant_links_before_body_fetch() -> None:
    calls: list[str] = []

    class CountingPack(_UkrainePack):
        def is_relevant(
            self, text: str, *, title: str = "", url: str = "", tags: tuple[str, ...] = ()
        ) -> bool:
            calls.append(title)
            return super().is_relevant(text, title=title, url=url, tags=tags)

    football_links = "".join(
        f'<a href="/world/football-{index}-2026-10-01/">Football results {index}</a>'
        for index in range(200)
    )
    pages = {
        "https://www.example.com/sitemap/2026-10/01/1/": (
            f"<html><body>{football_links}"
            '<a href="/world/ukraine-2026-10-01/">Ukraine front line</a></body></html>'
        ),
        "https://www.example.com/sitemap/2026-10/01/2/": _BRUTE_EMPTY,
    }
    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config,
        _transport(pages),
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=CountingPack(),
    )

    assert [c.url for c in result.candidates] == [
        "https://www.example.com/world/ukraine-2026-10-01/"
    ]
    assert calls == []  # the conservative screen replaces the full gate before body fetch


def test_brute_route_day_cap_stops_fetching_more_candidates() -> None:
    links = "".join(
        f'<a href="/world/ukraine-{index}-2026-10-01/">Ukraine story {index}</a>'
        for index in range(10)
    )
    pages = {"https://www.example.com/sitemap/2026-10/01/1/": f"<html><body>{links}</body></html>"}
    requested: list[str] = []
    config = _config([_brute_route(["/world/"], max_articles_per_day=2)])

    result = _discover_window(
        config,
        _transport(pages, requested),
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=_UkrainePack(),
    )

    assert len(result.candidates) == 2
    assert requested == ["https://www.example.com/sitemap/2026-10/01/1/"]


def test_long_brute_window_is_not_truncated_by_the_sitemap_budget() -> None:
    football = '<html><body><a href="/world/football/">Football results</a></body></html>'
    fetched = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        fetched[0] += 1
        return httpx.Response(200, content=football.encode())

    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config,
        httpx.MockTransport(handler),
        date(2026, 10, 1),
        date(2026, 11, 29),
        topic_pack=_UkrainePack(),
    )

    assert result.candidates == []
    assert not any("sitemap limit" in error for error in result.errors)
    assert fetched[0] == 120  # two off-topic pages a day, no cap before the last day


def test_injected_page_fetcher_is_used_for_discovery() -> None:
    seen: list[str] = []

    def fetcher(url: str) -> bytes:
        seen.append(url)
        return _BRUTE_PAGE.encode("utf-8") if url.endswith("/1/") else _BRUTE_EMPTY

    config = _config([_brute_route(["/world/"])])

    result = _discover_window(
        config,
        _transport({}),  # httpx would 404; the injected fetcher must be used instead
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=_UkrainePack(),
        page_fetcher=fetcher,
    )

    assert [c.url for c in result.candidates] == [
        "https://www.example.com/world/europe/ukraine-front-2026-10-01/"
    ]
    assert seen == [
        "https://www.example.com/sitemap/2026-10/01/1/",
        "https://www.example.com/sitemap/2026-10/01/2/",
        "https://www.example.com/sitemap/2026-10/01/3/",
    ]


def test_discovery_uses_supplied_shared_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    rss = _rss(("https://www.example.com/news/a", "A", "2026-10-15")).encode("utf-8")

    async def fake_fetch_bytes(url: str, **kwargs: object) -> tuple[bytes, str]:
        seen.append(kwargs["bucket"])
        return rss, "abc"

    monkeypatch.setattr(archive_module, "fetch_bytes", fake_fetch_bytes)
    bucket = TokenBucket(rate_per_second=1000.0)
    feed = "https://feeds.example.com/archive.xml"
    config = _config([_route("rss-main", feed)])

    result = discover_historical_articles(
        config.to_registry_row(),
        config,
        start=START,
        end=END,
        topic_id="ukraine",
        policy=POLICY,
        transport=_transport({}),
        bucket=bucket,
    )

    assert [c.url for c in result.candidates] == ["https://www.example.com/news/a"]
    assert seen and all(item is bucket for item in seen)


def test_injected_page_fetcher_is_used_for_article_bodies(tmp_path: Path) -> None:
    url = "https://www.example.com/news/ukraine"
    cache = BlobCache(tmp_path)
    row = _config([]).to_registry_row()

    articles = fetch_url_documents(
        row,
        [{"url": url, "title": "Ukraine front", "published": "2026-10-01"}],
        policy=POLICY,
        cache=cache,
        page_fetcher=lambda _url: b"<html>browser article</html>",
        transport=httpx.MockTransport(lambda _request: httpx.Response(404)),
    )

    assert articles[0].error == ""
    assert articles[0].raw == b"<html>browser article</html>"
    assert Path(articles[0].blob_path).is_file()


def test_brute_route_ends_day_when_page_adds_no_new_urls() -> None:
    later = (
        "<html><body>"
        '<a href="/world/ukraine-later-2026-10-01/">Ukraine later report</a>'
        "</body></html>"
    )
    pages = {
        "https://www.example.com/sitemap/2026-10/01/1/": _BRUTE_PAGE,
        "https://www.example.com/sitemap/2026-10/01/2/": _BRUTE_PAGE,  # all links already seen
        "https://www.example.com/sitemap/2026-10/01/3/": later,
    }
    requested: list[str] = []
    config = _config([_brute_route(["/world/", "/business/"])])

    result = _discover_window(
        config,
        _transport(pages, requested),
        date(2026, 10, 1),
        date(2026, 10, 1),
        topic_pack=_UkrainePack(),
    )

    assert [c.url for c in result.candidates] == [
        "https://www.example.com/world/europe/ukraine-front-2026-10-01/",
        "https://www.example.com/business/sanctions-2026-10-01/",
    ]
    assert requested == [
        "https://www.example.com/sitemap/2026-10/01/1/",
        "https://www.example.com/sitemap/2026-10/01/2/",
    ]  # day advances without waiting for a failed page
