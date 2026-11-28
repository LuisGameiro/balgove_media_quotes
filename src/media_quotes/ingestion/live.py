"""Shared live feed discovery and article download.

Both ``mq fetch`` and the diagnostic script use this helper, so the T0 gate, host allowlist,
blob caching and client reuse are implemented once. Nothing here parses an article body —
callers decide what to do with the downloaded bytes.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urljoin, urlparse

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import ParseError

from ..adapters import BlobCache, parse_rss_feed, parse_sitemap_xml
from ..adapters.sitemap import parse_sitemap_index_locs
from ..enums import AcquisitionProvenance
from ..exceptions import SourceNotPermitted
from .fetch import (
    TokenBucket,
    allowed_hosts_for,
    assert_fetch_permitted,
    fetch_bytes,
)

if TYPE_CHECKING:
    from ..registry import SourceRegistryRow
    from ..source_configs import SourceConfig
    from ..topics import TopicPack
    from .fetch import FetchPolicy

# shortcut: bound sitemap-index walking; raise the cap for sources with larger index trees.
_MAX_SITEMAP_INDEX_DOCS = 100


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    """Bounded backoff for 429/503; prefer the server's Retry-After when numeric."""
    raw = response.headers.get("retry-after", "").strip()
    try:
        return min(5.0, max(0.0, float(raw)))
    except ValueError:
        return min(5.0, 0.5 * float(2**attempt))


@dataclass(frozen=True, slots=True)
class FetchedArticle:
    """One downloaded article, or the error that prevented it."""

    url: str
    title: str
    raw: bytes
    sha256: str
    blob_path: str
    error: str = ""
    provenance: AcquisitionProvenance = "live_feed"
    discovered_via: str = "official_feed"


@dataclass(frozen=True, slots=True)
class LiveSourceResult:
    """Outcome of one source's live collection, including its discovery route and errors."""

    articles: list[FetchedArticle]
    discovered: list[dict[str, str]]
    provenance: AcquisitionProvenance
    route: str
    errors: list[str]


async def fetch_feed_documents_async(
    row: SourceRegistryRow,
    feed_url: str,
    *,
    policy: FetchPolicy,
    topic_pack: TopicPack | None,
    require_topic: bool,
    limit: int | None = None,
    extra_hosts: frozenset[str] = frozenset(),
    cache: BlobCache | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    bucket: TokenBucket | None = None,
    redirect_hosts: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, str]], list[FetchedArticle]]:
    """Fetch a feed and its articles; ``limit`` is optional and only for diagnostics."""
    if not row.usable:
        raise SourceNotPermitted(f"source '{row.source_id}' is not permitted for live fetch")
    if row.access_mode not in {"public_rss_permitted", "official_api", "licensed_database"}:
        raise SourceNotPermitted(
            f"source '{row.source_id}' access_mode {row.access_mode!r} "
            "does not permit feed discovery"
        )
    cache = cache or BlobCache()

    async def run() -> tuple[list[dict[str, str]], list[FetchedArticle]]:
        permitted_hosts = allowed_hosts_for(row) | extra_hosts
        feed_host = (urlparse(feed_url).hostname or "").lower()
        if not feed_host or feed_host not in permitted_hosts:
            raise ValueError(
                f"feed URL host {feed_host!r} is not registered for source {row.source_id!r}"
            )
        effective_hosts = permitted_hosts
        track_a_approved = bool(row.usable and row.license_reference)

        # Share one bucket across the feed and every article so the rate limit applies.
        effective_bucket = bucket or TokenBucket(policy.requests_per_second)
        # One client for the feed and every article, so the policy's connection limit applies.
        client_kwargs = policy.client_kwargs()
        if transport is not None:
            client_kwargs["transport"] = transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            feed_bytes, _ = await fetch_bytes(
                feed_url,
                row=row,
                policy=policy,
                track_a_approved=track_a_approved,
                check_dns=True,
                bucket=effective_bucket,
                allowed_hosts=effective_hosts,
                client=client,
                redirect_hosts=redirect_hosts,
            )

            async def items_from_index(index_bytes: bytes) -> list[dict[str, str]]:
                """Walk a sitemap index, bounded against cycles and runaway trees."""
                collected: list[dict[str, str]] = []
                visited: set[str] = {feed_url}
                pending: list[tuple[str, bytes]] = [(feed_url, index_bytes)]
                while pending and len(visited) <= _MAX_SITEMAP_INDEX_DOCS:
                    doc_url, doc_bytes = pending.pop(0)
                    for loc in parse_sitemap_index_locs(doc_bytes):
                        child_url = urljoin(doc_url, loc)
                        if child_url in visited:
                            continue
                        visited.add(child_url)
                        if len(visited) > _MAX_SITEMAP_INDEX_DOCS:
                            break
                        child_bytes, _ = await fetch_bytes(
                            child_url,
                            row=row,
                            policy=policy,
                            track_a_approved=track_a_approved,
                            check_dns=True,
                            bucket=effective_bucket,
                            allowed_hosts=effective_hosts,
                            client=client,
                            redirect_hosts=redirect_hosts,
                        )
                        child_sniff = child_bytes.decode("utf-8", errors="replace").lower()
                        if "<sitemapindex" in child_sniff:
                            pending.append((child_url, child_bytes))
                        elif "<urlset" in child_sniff:
                            collected.extend(
                                parse_sitemap_xml(
                                    child_bytes, topic_pack=topic_pack, require_topic=require_topic
                                )
                            )
                return collected

            sniff = feed_bytes.decode("utf-8", errors="replace").lower()
            try:
                if "<sitemapindex" in sniff:
                    items = await items_from_index(feed_bytes)
                elif "<urlset" in sniff:
                    items = parse_sitemap_xml(
                        feed_bytes, topic_pack=topic_pack, require_topic=require_topic
                    )
                else:
                    items = parse_rss_feed(
                        feed_bytes, topic_pack=topic_pack, require_topic=require_topic
                    )
            except (ParseError, DefusedXmlException) as exc:
                raise ValueError(f"invalid feed XML from {feed_url}: {exc}") from exc

            results: list[FetchedArticle] = []
            target_items = items if limit is None else items[:limit]
            for item in target_items:
                url = urljoin(feed_url, item["url"])
                try:
                    raw, digest = await fetch_bytes(
                        url,
                        row=row,
                        policy=policy,
                        track_a_approved=track_a_approved,
                        check_dns=True,
                        bucket=effective_bucket,
                        allowed_hosts=effective_hosts,
                        client=client,
                        redirect_hosts=redirect_hosts,
                    )
                    stored_digest, blob_path = cache.store(row.source_id, raw)
                    cache.store_meta(
                        row.source_id,
                        stored_digest,
                        {
                            "url": url,
                            "title": item.get("title", ""),
                            "published": item.get("publication_date") or item.get("published", ""),
                            "feed_url": feed_url,
                            "source_id": row.source_id,
                            "provenance": "live_feed",
                            "discovered_via": "official_feed",
                        },
                    )
                    results.append(
                        FetchedArticle(
                            url=url,
                            title=item.get("title", ""),
                            raw=raw,
                            sha256=digest,
                            blob_path=str(blob_path),
                        )
                    )
                except Exception as exc:  # one bad article must not abort the rest
                    results.append(
                        FetchedArticle(
                            url=url,
                            title=item.get("title", ""),
                            raw=b"",
                            sha256="",
                            blob_path="",
                            error=str(exc),
                        )
                    )
            return items, results

    return await run()


async def fetch_url_documents_async(
    row: SourceRegistryRow,
    items: list[dict[str, str]],
    *,
    policy: FetchPolicy,
    cache: BlobCache | None = None,
    extra_hosts: frozenset[str] = frozenset(),
    transport: httpx.AsyncBaseTransport | None = None,
    provenance: AcquisitionProvenance = "live_feed",
    discovered_via: str = "official_feed",
    bucket: TokenBucket | None = None,
    redirect_hosts: frozenset[str] = frozenset(),
    concurrency: int = 1,
    max_retries: int = 0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    page_fetcher: Callable[[str], bytes] | None = None,
) -> list[FetchedArticle]:
    """Fetch original publisher URLs through the rights gate, one error per article.

    ``concurrency`` and ``max_retries`` are opt-in so callers can keep sequential
    behaviour. A shared token bucket enforces the rate for every worker.
    """
    if not row.usable:
        raise SourceNotPermitted(f"source '{row.source_id}' is not permitted for live fetch")
    cache = cache or BlobCache()

    async def run() -> list[FetchedArticle]:
        permitted_hosts = allowed_hosts_for(row) | extra_hosts
        track_a_approved = bool(row.usable and row.license_reference)
        if page_fetcher is not None:
            assert_fetch_permitted(row, track_a_approved=track_a_approved)
        effective_bucket = bucket or TokenBucket(policy.requests_per_second)
        client_kwargs = policy.client_kwargs()
        if transport is not None:
            client_kwargs["transport"] = transport
        semaphore = asyncio.Semaphore(max(1, concurrency))

        def failed(url: str, title: str, exc: Exception) -> FetchedArticle:
            return FetchedArticle(
                url=url,
                title=title,
                raw=b"",
                sha256="",
                blob_path="",
                error=str(exc),
                provenance=provenance,
                discovered_via=discovered_via,
            )

        async def fetch_one(item: dict[str, str]) -> FetchedArticle:
            url = item.get("url", "")
            title = item.get("title", "")
            async with semaphore:
                for attempt in range(max_retries + 1):
                    try:
                        if page_fetcher is not None:
                            raw = await asyncio.to_thread(page_fetcher, url)
                            digest = hashlib.sha256(raw).hexdigest()
                        else:
                            raw, digest = await fetch_bytes(
                                url,
                                row=row,
                                policy=policy,
                                track_a_approved=track_a_approved,
                                check_dns=True,
                                bucket=effective_bucket,
                                allowed_hosts=permitted_hosts,
                                client=client,
                                redirect_hosts=redirect_hosts,
                            )
                        stored_digest, blob_path = cache.store(row.source_id, raw)
                        cache.store_meta(
                            row.source_id,
                            stored_digest,
                            {
                                "url": url,
                                "title": title,
                                "published": item.get("published", ""),
                                "source_id": row.source_id,
                                "provenance": provenance,
                                "discovered_via": discovered_via,
                            },
                        )
                        return FetchedArticle(
                            url=url,
                            title=title,
                            raw=raw,
                            sha256=digest,
                            blob_path=str(blob_path),
                            provenance=provenance,
                            discovered_via=discovered_via,
                        )
                    except httpx.HTTPStatusError as exc:
                        if attempt < max_retries and exc.response.status_code in {429, 503}:
                            await sleep(_retry_delay(exc.response, attempt))
                            continue
                        return failed(url, title, exc)
                    except Exception as exc:  # one bad article must not abort the rest
                        return failed(url, title, exc)
            return failed(url, title, RuntimeError("unreachable"))

        async with httpx.AsyncClient(**client_kwargs) as client:
            return list(await asyncio.gather(*(fetch_one(item) for item in items)))

    return await run()


async def collect_live_source_async(
    row: SourceRegistryRow,
    *,
    feed_url: str,
    policy: FetchPolicy,
    topic_pack: TopicPack | None = None,
    cache: BlobCache | None = None,
    source_config: SourceConfig | None = None,
    extra_hosts: frozenset[str] = frozenset(),
    transport: httpx.AsyncBaseTransport | None = None,
    limit: int | None = None,
) -> LiveSourceResult:
    """Collect every article from the official feed; no articles is a disclosed gap."""
    if not row.usable:
        raise SourceNotPermitted(f"source '{row.source_id}' is not permitted for live fetch")
    if row.access_mode not in {"public_rss_permitted", "official_api", "licensed_database"}:
        raise SourceNotPermitted(
            f"source '{row.source_id}' access_mode {row.access_mode!r} "
            "does not permit feed discovery"
        )
    hosts = extra_hosts
    if not hosts and source_config is not None:
        hosts = frozenset([*source_config.content_hosts, *source_config.redirect_hosts])
    redirect_hosts = (
        frozenset(source_config.redirect_hosts) if source_config is not None else frozenset()
    )

    errors: list[str] = []
    bucket = TokenBucket(policy.requests_per_second)
    try:
        discovered, articles = await fetch_feed_documents_async(
            row,
            feed_url,
            policy=policy,
            topic_pack=topic_pack,
            require_topic=True,
            limit=limit,
            extra_hosts=hosts,
            cache=cache,
            transport=transport,
            bucket=bucket,
            redirect_hosts=redirect_hosts,
        )
        errors.extend(article.error for article in articles if article.error)
    except Exception as exc:  # a failed feed becomes a disclosed per-source gap
        discovered, articles, errors = [], [], [str(exc)]

    official_feed = LiveSourceResult(
        articles=articles,
        discovered=discovered,
        provenance="live_feed",
        route="official_feed",
        errors=errors,
    )
    return official_feed


def fetch_feed_documents(
    *args: Any, **kwargs: Any
) -> tuple[list[dict[str, str]], list[FetchedArticle]]:
    """Sync boundary wrapper for callers that are not already running an event loop."""
    return asyncio.run(fetch_feed_documents_async(*args, **kwargs))


def fetch_url_documents(*args: Any, **kwargs: Any) -> list[FetchedArticle]:
    """Sync boundary wrapper for callers that are not already running an event loop."""
    return asyncio.run(fetch_url_documents_async(*args, **kwargs))


def collect_live_source(*args: Any, **kwargs: Any) -> LiveSourceResult:
    """Sync CLI-boundary wrapper; async callers should await collect_live_source_async."""
    return asyncio.run(collect_live_source_async(*args, **kwargs))
