"""Helpers for brute-force dated sitemap discovery (e.g. Reuters HTML pages).

Discovery only: extract article links and screen topic terms. The actual walk lives
in ``ingestion/archive.py`` so the CLI and backfill cannot diverge.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlparse

from ..governance.relevance import _folded, term_patterns
from ..text_utils import normalise_text

if TYPE_CHECKING:
    from ..topics import TopicPack

_EMPTY_MARKER = "we don't have any articles published on this day"


def build_topic_screen(topic_pack: TopicPack | None) -> Callable[[str], bool] | None:
    """Cheap, conservative screening: a miss guarantees the full topic gate rejects.

    Compiles every anchor/supporting/quick term once. Acceptance requires a term hit
    in the text the gate sees, so a text with none of these terms cannot be accepted.
    """
    if topic_pack is None:
        return None
    patterns: list[str] = []
    for term in topic_pack.all_quick_keywords():
        patterns.extend(term_patterns(term))
    if not patterns:
        return None
    screen = re.compile("|".join(patterns))

    def matches(text: str) -> bool:
        lowered = normalise_text(text).casefold()
        return bool(screen.search(lowered) or screen.search(_folded(text)))

    return matches


def format_sitemap_url(template: str, day: date, part: int) -> str:
    """Format one candidate sitemap URL for a day and part number."""
    return template.format(
        ym=day.strftime("%Y-%m"),
        dd=day.strftime("%d"),
        year=day.year,
        month=day.month,
        day=day.day,
        part=part,
    )


def iter_sitemap_urls(
    template: str, start: date, end: date, max_part: int
) -> Iterator[tuple[str, int, str]]:
    """Yield (publication date, part, URL) for every candidate sitemap page."""
    current = start
    while current <= end:
        for part in range(1, max_part + 1):
            yield current.isoformat(), part, format_sitemap_url(template, current, part)
        current += timedelta(days=1)


def page_is_empty(raw: bytes) -> bool:
    """Reuters shows a fixed sentence when a sitemap page has no articles."""
    return _EMPTY_MARKER in raw.decode("utf-8", errors="replace").lower()


class _LinkParser(HTMLParser):
    """Collect anchor href/text pairs with the standard library (no extra dependencies)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href = ""
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href:
            self.links.append((self._href, " ".join("".join(self._text).split())))
            self._href = ""
            self._text = []


def parse_article_links(
    raw: bytes, base_url: str, allowed_hosts: frozenset[str], path_prefix: str = "/world/"
) -> list[dict[str, str]]:
    """Extract article links, keeping only registered hosts and the requested section."""
    parser = _LinkParser()
    parser.feed(raw.decode("utf-8", errors="replace"))
    parser.close()
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    for href, title in parser.links:
        url = urljoin(base_url, href.strip())
        parsed = urlparse(url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in allowed_hosts:
            continue
        if path_prefix and not parsed.path.startswith(path_prefix):
            continue
        if url in seen:
            continue
        seen.add(url)
        links.append({"url": url, "title": title})
    return links
