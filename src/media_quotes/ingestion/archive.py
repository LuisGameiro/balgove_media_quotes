"""Pass 3 — historical archive discovery through approved, rights-gated source routes.

Discovery is metadata-only: this module never downloads article bodies, never reads fixtures,
and never falls back to Bing News or a source's current feed. Every fetched URL passes the
same HTTPS host allowlist used by live collection.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlparse

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from ..adapters import parse_rss_feed, parse_sitemap_xml
from ..adapters.rss import _parse_feed_date
from ..exceptions import SourceNotPermitted
from ..text_utils import local_xml_tag
from .brute import build_topic_screen, format_sitemap_url, page_is_empty, parse_article_links
from .fetch import TokenBucket, allowed_hosts_for, assert_url_permitted_async, fetch_bytes

if TYPE_CHECKING:
    from ..registry import SourceRegistryRow
    from ..source_configs import SourceConfig, SourceRouteConfig
    from ..topics import TopicPack
    from .fetch import FetchPolicy

_PARSE_ERRORS = (ParseError, DefusedXmlException, ValueError)

# shortcut: Reuters part numbers are not dense, so scan up to 20 parts per day.
_BRUTE_MAX_PART = 20
# shortcut: allow one failed/empty part before giving up on a day (Reuters has ≥2 pages/day).
_BRUTE_MAX_MISSES = 2


@dataclass(frozen=True, slots=True)
class HistoricalArticle:
    """One historical article URL discovered from an approved archive route."""

    source_id: str
    url: str
    title: str
    published: str
    discovery_url: str


@dataclass(frozen=True, slots=True)
class ArchiveDiscoveryResult:
    """Discovered candidates, per-route errors, and the number of sitemap documents read."""

    candidates: list[HistoricalArticle]
    errors: list[str]
    sitemaps_fetched: int


def _route_supported(route: SourceRouteConfig) -> bool:
    """Only feed/sitemap routes are machine-readable archive discovery routes."""
    return any(
        marker in route.route_type.lower() for marker in ("rss", "sitemap", "feed", "atom", "brute")
    )


def _payload_kind(text: str) -> str:
    lowered = text.lower()
    if "<sitemapindex" in lowered:
        return "sitemapindex"
    if "<urlset" in lowered:
        return "urlset"
    if "<rss" in lowered or "<feed" in lowered:
        return "rss"
    return "unsupported"


def _sitemap_index_locs(raw: bytes) -> list[tuple[str, str]]:
    """Extract child (loc, lastmod) pairs from <sitemap> entries of a sitemap index."""
    locs: list[tuple[str, str]] = []
    for elem in fromstring(raw).iter():
        if local_xml_tag(str(elem.tag)).lower() != "sitemap":
            continue
        loc = ""
        lastmod = ""
        for child in elem:
            tag = local_xml_tag(str(child.tag)).lower()
            if tag == "loc" and not loc:
                loc = (child.text or "").strip()
            elif tag == "lastmod" and not lastmod:
                lastmod = (child.text or "").strip()
        if loc:
            locs.append((loc, lastmod))
    return locs


def discover_historical_articles(
    row: SourceRegistryRow,
    config: SourceConfig,
    *,
    start: date,
    end: date,
    topic_id: str,
    policy: FetchPolicy,
    limit: int = 1000,
    max_sitemaps: int = 100,
    transport: httpx.AsyncBaseTransport | None = None,
    topic_pack: TopicPack | None = None,
    page_fetcher: Callable[[str], bytes] | None = None,
    bucket: TokenBucket | None = None,
) -> ArchiveDiscoveryResult:
    """Discover historical article URLs from approved RSS/sitemap routes for ``topic_id``."""
    if not row.usable:
        raise SourceNotPermitted(f"source '{row.source_id}' is not permitted for archive discovery")
    allowed_hosts = (
        allowed_hosts_for(row) | frozenset(config.content_hosts) | frozenset(config.redirect_hosts)
    )
    redirect_hosts = frozenset(config.redirect_hosts)
    initial_hosts = allowed_hosts - redirect_hosts
    track_a_approved = bool(row.usable and row.license_reference)
    routes = sorted(
        (r for r in config.routes if r.approved and (not r.topic_id or r.topic_id == topic_id)),
        key=lambda r: (r.priority, r.route_id),
    )
    errors: list[str] = []
    candidates: list[HistoricalArticle] = []
    seen: set[str] = set()
    visited: set[str] = set()  # sitemap-index recursion can contain cycles
    sitemaps_fetched = 0
    excluded = tuple(config.excluded_path_prefixes)
    screen = build_topic_screen(topic_pack)
    if any("brute" in route.route_type.lower() for route in routes):
        # A day can cost up to _BRUTE_MAX_PART pages; never truncate a long window.
        max_sitemaps = max(max_sitemaps, (end - start).days * _BRUTE_MAX_PART + 10)

    def child_sitemaps(raw: bytes) -> list[str]:
        """Optionally drop index children that were last modified before the window."""
        locs: list[str] = []
        for loc, lastmod in _sitemap_index_locs(raw):
            modified = _parse_feed_date(lastmod) if lastmod else None
            if config.skip_stale_sitemap_children and modified is not None and modified < start:
                continue
            locs.append(loc)
        return locs

    def add_entries(
        entries: list[dict[str, str]],
        discovery_url: str,
        *,
        day_start: int | None = None,
        day_cap: int = 0,
    ) -> None:
        for entry in entries:
            url = urljoin(discovery_url, entry.get("url", ""))
            if not url or url in seen:
                continue
            if excluded and urlparse(url).path.startswith(excluded):
                continue
            title = entry.get("title", "")
            published = entry.get("publication_date") or ""
            if published:
                try:
                    pub_date = date.fromisoformat(published)
                except ValueError:
                    pub_date = None  # undated candidates survive for post-fetch verification
                if pub_date and (pub_date < start or pub_date > end):
                    continue
            # Ceiling bounds discovery work; raise via archive_article_limit for larger archives.
            if limit > 0 and len(candidates) >= limit:
                return
            if day_start is not None and day_cap and len(candidates) - day_start >= day_cap:
                return
            seen.add(url)
            candidates.append(
                HistoricalArticle(
                    source_id=row.source_id,
                    url=url,
                    title=title,
                    published=published,
                    discovery_url=discovery_url,
                )
            )

    # Reuse a caller-supplied bucket so discovery and download share one global rate.
    effective_bucket = bucket if bucket is not None else TokenBucket(policy.requests_per_second)

    async def run() -> None:
        nonlocal sitemaps_fetched
        client_kwargs = policy.client_kwargs()
        if transport is not None:
            client_kwargs["transport"] = transport
        client = httpx.AsyncClient(**client_kwargs)

        async def permitted(url: str, *, child: bool) -> bool:
            try:
                await assert_url_permitted_async(
                    url, row, extra_hosts=allowed_hosts if child else initial_hosts, check_dns=True
                )
            except ValueError as exc:
                label = "child sitemap" if child else "discovery URL"
                errors.append(f"{label} {url!r} rejected: {exc}")
                return False
            return True

        async def fetch(url: str) -> bytes | None:
            try:
                if page_fetcher is not None:
                    return await asyncio.to_thread(page_fetcher, url)
                raw, _ = await fetch_bytes(
                    url,
                    row=row,
                    policy=policy,
                    track_a_approved=track_a_approved,
                    bucket=effective_bucket,
                    allowed_hosts=allowed_hosts,
                    client=client,
                    check_dns=True,
                    redirect_hosts=redirect_hosts,
                )
            except Exception as exc:  # one bad document must not abort the rest
                errors.append(f"failed to fetch {url!r}: {exc}")
                return None
            return raw

        async def walk_sitemap(url: str) -> None:
            nonlocal sitemaps_fetched
            if url in visited:
                return
            visited.add(url)
            if limit > 0 and len(candidates) >= limit:
                return
            if not await permitted(url, child=True):
                return
            if sitemaps_fetched >= max_sitemaps:
                errors.append(f"sitemap limit ({max_sitemaps}) reached; skipping {url!r}")
                return
            raw = await fetch(url)
            if raw is None:
                return
            sitemaps_fetched += 1
            if _payload_kind(raw.decode("utf-8", errors="replace")) == "sitemapindex":
                try:
                    for child in child_sitemaps(raw):
                        await walk_sitemap(child)
                except _PARSE_ERRORS as exc:
                    errors.append(f"invalid sitemap index at {url!r}: {exc}")
            else:
                try:
                    add_entries(parse_sitemap_xml(raw, start=start, end=end), url)
                except _PARSE_ERRORS as exc:
                    errors.append(f"invalid sitemap at {url!r}: {exc}")

        async def walk_brute_sitemap(route: SourceRouteConfig) -> None:
            """Walk dated HTML sitemap pages (e.g. Reuters ``/sitemap/{ym}/{dd}/{part}/``)."""
            nonlocal sitemaps_fetched
            prefixes = tuple(route.path_prefixes)
            day_cap = route.max_articles_per_day
            day = start
            while day <= end:
                if limit > 0 and len(candidates) >= limit:
                    return
                day_start = len(candidates)
                misses = 0
                for part in range(1, _BRUTE_MAX_PART + 1):
                    if limit > 0 and len(candidates) >= limit:
                        return
                    if day_cap and len(candidates) - day_start >= day_cap:
                        break
                    if sitemaps_fetched >= max_sitemaps:
                        errors.append(
                            f"sitemap limit ({max_sitemaps}) reached; stopping route "
                            f"{route.route_id!r}"
                        )
                        return
                    page_url = format_sitemap_url(route.discovery_url, day, part)
                    if not await permitted(page_url, child=True):
                        return  # the template host is not registered; later days repeat it
                    raw = await fetch(page_url)
                    if raw is None:
                        misses += 1
                        if misses >= _BRUTE_MAX_MISSES:
                            break
                        continue  # a later part of the same day may still be reachable
                    sitemaps_fetched += 1
                    if page_is_empty(raw):
                        misses += 1
                        if misses >= _BRUTE_MAX_MISSES:
                            break
                        continue  # part numbers are not dense; a later part may hold articles
                    page_text = raw.decode("utf-8", errors="replace")
                    if screen is not None and not screen(page_text):
                        misses += 1
                        if misses >= _BRUTE_MAX_MISSES:
                            break
                        continue  # skip HTML parsing for a page with no topic terms at all
                    links = parse_article_links(raw, page_url, allowed_hosts, path_prefix="")
                    if not links:
                        misses += 1
                        if misses >= _BRUTE_MAX_MISSES:
                            break
                        continue
                    misses = 0
                    entries: list[dict[str, str]] = []
                    for link in links:
                        url, title = link["url"], link["title"]
                        if prefixes and not urlparse(url).path.startswith(prefixes):
                            continue
                        if screen is not None and not screen(f"{url} {title}"):
                            continue
                        entries.append(
                            {"url": url, "title": title, "publication_date": day.isoformat()}
                        )
                    before = len(candidates)
                    add_entries(entries, page_url, day_start=day_start, day_cap=day_cap)
                    if entries and len(candidates) == before:
                        break  # every link was a duplicate or was rejected: day is exhausted
                day += timedelta(days=1)

        async with client:
            for route in routes:
                if limit > 0 and len(candidates) >= limit:
                    break
                if not route.discovery_url:
                    errors.append(f"route {route.route_id!r} has no discovery_url")
                    continue
                if not _route_supported(route):
                    errors.append(
                        f"unsupported route type {route.route_type!r} for route {route.route_id!r}"
                    )
                    continue
                if "brute" in route.route_type.lower():
                    await walk_brute_sitemap(route)
                    continue
                if not await permitted(route.discovery_url, child=False):
                    continue
                raw = await fetch(route.discovery_url)
                if raw is None:
                    continue
                visited.add(route.discovery_url)
                kind = _payload_kind(raw.decode("utf-8", errors="replace"))
                if kind in {"sitemapindex", "urlset"} and sitemaps_fetched >= max_sitemaps:
                    errors.append(
                        f"sitemap limit ({max_sitemaps}) reached; skipping {route.discovery_url!r}"
                    )
                    continue
                if kind == "sitemapindex":
                    sitemaps_fetched += 1
                    try:
                        for child in child_sitemaps(raw):
                            await walk_sitemap(child)
                    except _PARSE_ERRORS as exc:
                        errors.append(f"invalid sitemap index at {route.discovery_url!r}: {exc}")
                elif kind == "urlset":
                    sitemaps_fetched += 1
                    try:
                        add_entries(
                            parse_sitemap_xml(raw, start=start, end=end), route.discovery_url
                        )
                    except _PARSE_ERRORS as exc:
                        errors.append(f"invalid sitemap at {route.discovery_url!r}: {exc}")
                elif kind == "rss":
                    try:
                        add_entries(parse_rss_feed(raw, start=start, end=end), route.discovery_url)
                    except _PARSE_ERRORS as exc:
                        errors.append(f"invalid feed at {route.discovery_url!r}: {exc}")
                else:
                    errors.append(
                        f"unsupported discovery payload at {route.discovery_url!r} "
                        f"for route {route.route_id!r}"
                    )

    asyncio.run(run())
    return ArchiveDiscoveryResult(
        candidates=candidates, errors=errors, sitemaps_fetched=sitemaps_fetched
    )
