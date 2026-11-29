"""Newspaper HTML + JSON-LD + Trafilatura 2.x body extractor and fixture parser."""

from __future__ import annotations

import contextlib
import html as html_lib
import json
import re
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from ..processing.extraction import ExtractionParams, RenderingFallback, extract_article, find_span
from ..text_utils import strip_markdown_links
from .quote_extractor import (
    _QUOTE_RE,
    _extract_quotes,
    _find_attribution,
    _match_quote_group,
    infer_section,
    is_topic_relevant,
    normalise_speaker_name,
)

if TYPE_CHECKING:
    from ..source_configs import ExtractorHints
    from ..topics import TopicPack

__all__ = ["extract_json_ld_metadata", "parse_newspaper_html"]

# quote_html is built before the wider attribution and final normalisation; refresh only
# the escaped attribute so the escaped quote body is never re-serialised.
_DATA_SPEAKER_RE = re.compile(r'(<span\b[^>]*\bdata-speaker=")([^"]*)(")')
# Internal provenance marker: an explicit DOM data-section must beat context inference.
_EXPLICIT_SECTION_KEY = "_explicit_section"


def _sync_quote_html_speaker(quote_html: str, speaker: str) -> str:
    escaped = html_lib.escape(speaker, quote=True)
    return _DATA_SPEAKER_RE.sub(
        lambda match: f"{match.group(1)}{escaped}{match.group(3)}", quote_html, count=1
    )


class _QuoteBuffer:
    def __init__(
        self, start: int, dom_path: str, attrs: dict[str, str], span_depth: int = 0
    ) -> None:  # pragma: no cover
        self.start = start
        self.dom_path = dom_path
        self.span_depth = span_depth
        self.parts: list[str] = []
        self.speaker = attrs.get("data-speaker", "")
        self.role = attrs.get("data-role", "")
        self.section_id = attrs.get("data-section", "")


class _FixtureHTMLParser(HTMLParser):
    """Small stdlib parser that keeps text offsets and quoted DOM spans."""

    def __init__(self, *, topic_pack: TopicPack | None = None) -> None:  # pragma: no cover
        super().__init__(convert_charrefs=True)
        self.topic_pack = topic_pack
        self.parts: list[str] = []
        self.length = 0
        self.meta: dict[str, str] = {}
        self.canonical_url = ""
        self.title = ""
        self.byline = ""
        self.publication_name = ""
        self.quotes: list[dict[str, Any]] = []
        self._buffers: list[_QuoteBuffer] = []
        self._span_depth = 0
        self._capture: str | None = None
        self._captured: list[str] = []
        self._paragraphs = 0
        self._ignored_depth = 0

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:  # pragma: no cover
        """Track canonical/meta tags, text spans and quote buffers."""
        if tag in {"script", "style"}:
            self._ignored_depth += 1
            return
        values = {key: value or "" for key, value in attrs}
        if tag == "link" and "canonical" in values.get("rel", ""):
            self.canonical_url = values.get("href", "")
        elif tag == "meta":
            key = values.get("name") or values.get("property") or ""
            if key:
                self.meta[key.lower()] = values.get("content", "")
        if tag == "title":
            self._capture = "title"
            self._captured = []
        elif tag == "h1":
            self._capture = "h1"
            self._captured = []
            self._newline()
        elif tag == "p":
            self._paragraphs += 1
            self._newline()
        elif tag == "div":
            self._newline()
        if tag == "span":
            opening_depth = self._span_depth
            self._span_depth += 1
            if "quote" in values.get("class", "").split():
                path = f"html/body/article/p[{self._paragraphs}]/span[{len(self.quotes) + 1}]"
                self._buffers.append(_QuoteBuffer(self.length, path, values, opening_depth))

    def handle_data(self, data: str) -> None:  # pragma: no cover
        """Append text to the body, quote buffers and active capture."""
        if self._ignored_depth:
            return
        self._append(data)
        for buffer in self._buffers:
            buffer.parts.append(data)
        if self._capture:
            self._captured.append(data)

    def handle_endtag(self, tag: str) -> None:  # pragma: no cover
        """Close title/h1 capture, quote spans and ignored script/style blocks."""
        if tag in {"script", "style"}:
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if (self._capture == "title" and tag == "title") or (self._capture == "h1" and tag == "h1"):
            self.title = "".join(self._captured).strip()
            self._capture = None
        if tag in {"p", "h1", "div"}:
            self._newline()
        if tag == "span":
            self._span_depth = max(0, self._span_depth - 1)
            if self._buffers and self._buffers[-1].span_depth == self._span_depth:
                self._finish_quote(self._buffers.pop())

    def _append(self, data: str) -> None:  # pragma: no cover
        self.parts.append(data)
        self.length += len(data)

    def _newline(self) -> None:  # pragma: no cover
        if self.parts and not self.parts[-1].endswith("\n"):
            self._append("\n")

    def _finish_quote(self, buffer: _QuoteBuffer) -> None:  # pragma: no cover
        span_text = "".join(buffer.parts)
        explicit = {_EXPLICIT_SECTION_KEY: True} if buffer.section_id.strip() else {}
        quote_html = (
            f'<span data-speaker="{html_lib.escape(buffer.speaker, quote=True)}">'
            f"{html_lib.escape(span_text.strip())}</span>"
        )
        found = False
        for match in _QUOTE_RE.finditer(span_text):
            found = True
            quote_text, q_start, q_end = _match_quote_group(match)
            suffix = span_text[match.end() : match.end() + 160]
            prefix = span_text[max(0, match.start() - 160) : match.start()]
            attr_speaker, attr_span = _find_attribution(prefix, suffix)
            speaker = attr_speaker or buffer.speaker
            self.quotes.append(
                {
                    "quote_text": quote_text,
                    "char_start": buffer.start + q_start,
                    "char_end": buffer.start + q_end,
                    "dom_path": buffer.dom_path,
                    "speaker": speaker,
                    "role": buffer.role,
                    "attribution_span": attr_span or buffer.role,
                    "quote_html": quote_html,
                    "section_id": buffer.section_id
                    or infer_section(quote_text, topic_pack=self.topic_pack),
                    **explicit,
                }
            )
        if not found and span_text.strip():
            quote_text = span_text.strip()
            self.quotes.append(
                {
                    "quote_text": quote_text,
                    "char_start": buffer.start,
                    "char_end": buffer.start + len(span_text),
                    "dom_path": buffer.dom_path,
                    "speaker": buffer.speaker,
                    "role": buffer.role,
                    "attribution_span": buffer.role,
                    "quote_html": quote_html,
                    "section_id": buffer.section_id
                    or infer_section(quote_text, topic_pack=self.topic_pack),
                    **explicit,
                }
            )

    def metadata(self) -> dict[str, Any]:  # pragma: no cover
        published = (
            self.meta.get("dc.date")
            or self.meta.get("article:published_time", "")[:10]
            or self.meta.get("date")
            or self.meta.get("pubdate")
            or ""
        )
        byline = (
            self.meta.get("author")
            or self.meta.get("article:author")
            or self.meta.get("byline")
            or ""
        )
        return {
            "canonical_url": self.canonical_url or self.meta.get("og:url", ""),
            "publication_date": published,
            "title": self.title or self.meta.get("og:title", ""),
            "byline": byline,
            "publication_name": self.meta.get("publicationname")
            or self.meta.get("og:site_name")
            or "",
            "article_text": "".join(self.parts),
            "quote_spans": self.quotes,
            "extraction_method": "fixture_html_v1",
            "extractor_version": "fixture-replay-v1",
        }


class _JsonLdParser(HTMLParser):
    """ReDoS-free streaming parser for <script type="application/ld+json"> blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._in_json_ld = False
        self._current: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Begin collecting a JSON-LD <script> block."""
        if tag.lower() == "script":
            attr_dict = {k.lower(): (v or "").lower() for k, v in attrs}
            if attr_dict.get("type") == "application/ld+json":
                self._in_json_ld = True
                self._current = []

    def handle_endtag(self, tag: str) -> None:
        """Finish the active JSON-LD block and store its collected text."""
        if tag.lower() == "script" and self._in_json_ld:
            self._in_json_ld = False
            self.blocks.append("".join(self._current))
            self._current = []

    def handle_data(self, data: str) -> None:
        """Collect text inside an active JSON-LD block."""
        if self._in_json_ld:
            self._current.append(data)


def extract_json_ld_metadata(raw_html: str) -> dict[str, str]:
    """Extract NewsArticle/Article metadata from ``<script type="application/ld+json">`` blocks."""
    result: dict[str, str] = {}
    parser = _JsonLdParser()
    with contextlib.suppress(Exception):
        parser.feed(raw_html)
    for raw_block in parser.blocks:
        block = raw_block.strip()
        if not block:
            continue
        with contextlib.suppress(Exception):
            parsed = json.loads(block)
            items = parsed if isinstance(parsed, list) else [parsed]
            for item in list(items):
                if isinstance(item, dict) and "@graph" in item and isinstance(item["@graph"], list):
                    items.extend(item["@graph"])
            for item in items:
                if not isinstance(item, dict):
                    continue
                schema_type = item.get("@type", "")
                if isinstance(schema_type, str):
                    types = [schema_type]
                elif isinstance(schema_type, (list, tuple, set)):
                    types = list(schema_type)
                else:
                    types = []
                if not any("Article" in str(t) or "News" in str(t) for t in types):
                    continue
                if item.get("headline") and not result.get("title"):
                    result["title"] = str(item["headline"]).strip()
                if item.get("datePublished") and not result.get("publication_date"):
                    result["publication_date"] = str(item["datePublished"])[:10]
                if item.get("url") and not result.get("canonical_url"):
                    result["canonical_url"] = str(item["url"]).strip()
                main_entity = item.get("mainEntityOfPage")
                if (
                    isinstance(main_entity, dict)
                    and main_entity.get("@id")
                    and not result.get("canonical_url")
                ):
                    result["canonical_url"] = str(main_entity["@id"]).strip()
                author = item.get("author")
                if author and not result.get("byline"):
                    if isinstance(author, str):
                        result["byline"] = author.strip()
                    elif isinstance(author, dict) and author.get("name"):
                        result["byline"] = str(author["name"]).strip()
                    elif isinstance(author, list):
                        names = [
                            (
                                str(a["name"]).strip()
                                if isinstance(a, dict) and a.get("name")
                                else str(a).strip()
                                if isinstance(a, str)
                                else ""
                            )
                            for a in author
                        ]
                        names = [n for n in names if n]
                        if names:
                            result["byline"] = ", ".join(names)
                publisher = item.get("publisher")
                if (
                    isinstance(publisher, dict)
                    and publisher.get("name")
                    and not result.get("publication_name")
                ):
                    result["publication_name"] = str(publisher["name"]).strip()
    return result


def _params_from_hints(hints: ExtractorHints | None) -> ExtractionParams:
    if hints is None:
        return ExtractionParams()
    prune = tuple(hints.strip_selectors) if hints.strip_selectors else ()
    favor_prec = hints.favor_precision if (hints.favor_precision or hints.favor_recall) else True
    return ExtractionParams(
        include_comments=hints.include_comments,
        include_tables=hints.include_tables,
        favor_precision=favor_prec,
        favor_recall=hints.favor_recall,
        prune_xpath=prune,
    )


def parse_newspaper_html(
    raw_html: str,
    *,
    source_url: str = "",
    params: ExtractionParams | None = None,
    fallback: RenderingFallback | None = None,
    require_ukraine_topic: bool = False,
    topic_pack: TopicPack | None = None,
    require_topic: bool = False,
    extractor_hints: ExtractorHints | None = None,
) -> dict[str, Any]:
    """Parse real-world newspaper HTML using JSON-LD + meta tags + Trafilatura 2.x body extraction.

    Preserves exact offsets into the extracted clean article body and runs ``quality_gate()``
    to ensure ads, cookie notices, and boilerplate are stripped before quote extraction.
    """
    if raw_html.startswith("%PDF-") or (source_url and source_url.lower().endswith(".pdf")):
        from .pdf_extractor import parse_pdf_document

        return parse_pdf_document(raw_html, source_url=source_url, topic_pack=topic_pack)

    enforce_topic = require_topic or require_ukraine_topic
    extraction_params = params or _params_from_hints(extractor_hints)
    dom_parser = _FixtureHTMLParser(topic_pack=topic_pack)
    dom_parser.feed(raw_html)
    dom_parser.close()
    dom_meta = dom_parser.metadata()
    ld_meta = extract_json_ld_metadata(raw_html)

    min_chars = extractor_hints.min_text_length if extractor_hints is not None else 400
    extracted = extract_article(
        raw_html,
        params=extraction_params,
        source_url=source_url
        or ld_meta.get("canonical_url")
        or dom_meta.get("canonical_url")
        or "https://example.invalid",
        fallback=fallback,
        min_chars=min_chars,
    )

    article_text = (
        extracted.text if extracted.text.strip() else str(dom_meta.get("article_text") or "")
    )
    article_text = strip_markdown_links(article_text)
    raw_canonical = (
        ld_meta.get("canonical_url")
        or dom_meta.get("canonical_url")
        or str(extracted.metadata.get("canonical_url") or "")
    )
    canonical_url = source_url
    if raw_canonical:
        parsed_canon = urlparse(raw_canonical)
        if parsed_canon.scheme == "https" and parsed_canon.hostname:
            if not source_url:
                canonical_url = raw_canonical
            else:
                parsed_src = urlparse(source_url)
                if parsed_canon.hostname.lower() == (parsed_src.hostname or "").lower():
                    canonical_url = raw_canonical
    if not canonical_url:
        canonical_url = raw_canonical or "https://example.invalid"

    publication_date = (
        ld_meta.get("publication_date")
        or dom_meta.get("publication_date")
        or str(extracted.metadata.get("publication_date") or "")[:10]
    )
    title = (
        ld_meta.get("title")
        or str(extracted.metadata.get("title") or "")
        or dom_meta.get("title")
        or ""
    )
    byline = (
        ld_meta.get("byline")
        or dom_meta.get("byline")
        or str(extracted.metadata.get("author") or "")
    )
    publication_name = (
        ld_meta.get("publication_name")
        or dom_meta.get("publication_name")
        or str(extracted.metadata.get("publication_name") or "")
    )
    byline = byline or (extractor_hints.fallback_byline if extractor_hints is not None else "")
    topic_relevant = is_topic_relevant(
        article_text, topic_pack=topic_pack, title=title, url=canonical_url
    )
    quote_spans: list[dict[str, Any]] = []
    if not extracted.quality_ok:
        # A low-quality body is reporting only: never publish quotes from it.
        pass
    elif dom_meta.get("quote_spans"):
        last_offset = 0
        for span in dom_meta["quote_spans"]:
            found_offsets = find_span(
                article_text, str(span.get("quote_text") or ""), start_from=last_offset
            )
            if found_offsets is None:
                found_offsets = find_span(article_text, str(span.get("quote_text") or ""))
            if found_offsets is None:
                # DOM offsets belong to the source HTML, never to Trafilatura text.
                continue
            last_offset = found_offsets[1]
            realigned = dict(span)
            realigned["char_start"], realigned["char_end"] = found_offsets
            if (
                enforce_topic
                and not topic_relevant
                and not is_topic_relevant(str(span.get("quote_text") or ""), topic_pack=topic_pack)
            ):
                continue
            quote_spans.append(realigned)
        if not quote_spans:
            quote_spans = _extract_quotes(
                article_text,
                require_topic=enforce_topic,
                topic_pack=topic_pack,
            )
    else:
        if enforce_topic and not topic_relevant:
            quote_spans = []
        else:
            quote_spans = _extract_quotes(
                article_text,
                require_topic=enforce_topic,
                topic_pack=topic_pack,
            )

    # A span-local prefix can miss an attribution in the surrounding paragraph. All spans
    # here are realigned to article_text offsets, so retry with that wider context — but
    # never cross a neighbouring quote, so one quote's speaker is not reused for another.
    for index, span in enumerate(quote_spans):
        start = int(span.get("char_start") or 0)
        end = int(span.get("char_end") or 0)
        prev_end = int(quote_spans[index - 1].get("char_end") or 0) if index > 0 else 0
        next_start = (
            int(quote_spans[index + 1].get("char_start") or len(article_text))
            if index + 1 < len(quote_spans)
            else len(article_text)
        )
        speaker, attr_span = _find_attribution(
            article_text[max(prev_end, start - 240) : start],
            article_text[end : min(next_start, end + 240)],
        )
        if speaker:
            span["speaker"] = speaker
            span["attribution_span"] = attr_span

    default_section = topic_pack.default_section if topic_pack is not None else "other"
    for span in quote_spans:
        explicit_section = bool(span.pop(_EXPLICIT_SECTION_KEY, False))
        start = int(span.get("char_start") or 0)
        end = int(span.get("char_end") or start)
        if topic_pack is not None and not explicit_section:
            local_context = article_text[max(0, start - 240) : min(len(article_text), end + 240)]
            inferred = topic_pack.infer_section_with_context(
                str(span.get("quote_text") or ""), f"{title} {local_context}"
            )
            if inferred != default_section:
                span["section_id"] = inferred
        if span.get("speaker"):
            surface_speaker = str(span["speaker"])
            final_speaker = normalise_speaker_name(surface_speaker, article_text)
            span["speaker"] = final_speaker
            span["speaker_surface"] = surface_speaker
            quote_html = span.get("quote_html")
            if isinstance(quote_html, str) and quote_html:
                span["quote_html"] = _sync_quote_html_speaker(quote_html, final_speaker)

    return {
        "canonical_url": canonical_url,
        "publication_date": publication_date[:10] if publication_date else "",
        "title": title,
        "byline": byline,
        "publication_name": publication_name,
        "article_text": article_text,
        "quote_spans": quote_spans,
        "topic_relevant": topic_relevant,
        "quality_ok": extracted.quality_ok,
        "quality_reasons": list(extracted.quality_reasons),
        "used_fallback": extracted.used_fallback,
        "extraction_method": "trafilatura_dom_v2",
        "extractor_version": extracted.extractor_version,
    }


def _parse_json_fixture(decoded: str) -> dict[str, Any]:  # pragma: no cover
    payload = json.loads(decoded)
    if not isinstance(payload, dict):
        raise ValueError("JSON fixture must be an object")
    text = str(payload.get("article_text", ""))
    raw_spans = payload.get("quote_spans", [])
    if not isinstance(raw_spans, list):
        raise ValueError("JSON fixture quote_spans must be a list")
    spans: list[dict[str, Any]] = [span for span in raw_spans if isinstance(span, dict)]
    return {
        "canonical_url": str(payload.get("canonical_url", "")),
        "publication_date": str(payload.get("publication_date", "")),
        "title": str(payload.get("title", "")),
        "byline": str(payload.get("byline", "")),
        "publication_name": str(payload.get("publication_name", "")),
        "article_text": text,
        "quote_spans": spans,
        "extraction_method": "fixture_json_v1",
        "extractor_version": "fixture-replay-v1",
    }
