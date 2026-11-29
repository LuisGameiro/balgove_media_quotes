"""Targeted review fixes: bounded PDF streams, nested quote spans, URL-date retention."""

from __future__ import annotations

import zlib
from datetime import date, timedelta
from pathlib import Path

import pytest

from media_quotes.adapters.blob_cache import BlobCache
from media_quotes.adapters.html_extractor import _FixtureHTMLParser
from media_quotes.adapters.pdf_extractor import extract_pdf_text, parse_pdf_document
from media_quotes.exceptions import ConfigError
from media_quotes.risk_controls.models import RetentionPolicy


def test_pdf_flate_bomb_is_not_expanded() -> None:
    payload = b"BT\n" + b"(A repeated benign sentence for the bomb.) Tj\n" * 250_000 + b"ET\n"
    bomb = zlib.compress(payload, 9)
    assert len(payload) > 8 * 1024 * 1024
    raw = (
        b"%PDF-1.4\n1 0 obj << /Title (Bomb) >> endobj\n"
        b"2 0 obj << /Filter /FlateDecode >>\nstream\n" + bomb + b"\nendstream\nendobj\n%%EOF"
    )

    text, meta = extract_pdf_text(raw)

    assert text == ""
    assert meta["title"] == "Bomb"
    with pytest.raises(ConfigError, match="could not extract body text"):
        parse_pdf_document(raw, source_url="https://example.org/bomb.pdf")


def test_fixture_parser_nested_span_keeps_whole_quote() -> None:
    parser = _FixtureHTMLParser()
    parser.feed(
        "<html><body><article><p>"
        '<span class="quote">"We will <span>soon</span> act today"</span>'
        "</p></article></body></html>"
    )

    spans = parser.metadata()["quote_spans"]

    assert len(spans) == 1
    assert spans[0]["quote_text"] == "We will soon act today"


def test_write_url_dates_drops_entries_older_than_retention(tmp_path: Path) -> None:
    cutoff = RetentionPolicy().prune_cutoffs(date.today())[0]
    old = (cutoff - timedelta(days=1)).isoformat()
    edge = cutoff.isoformat()
    recent = (cutoff + timedelta(days=1)).isoformat()

    cache = BlobCache(tmp_path)
    cache.write_url_dates("guardian_api", {"old": old, "edge": edge, "new": recent})

    assert cache.read_url_dates("guardian_api") == {"edge": edge, "new": recent}
