from datetime import date
from pathlib import Path
from typing import Any

import pytest

from media_quotes.adapters import (
    BlobCache,
    FixtureSource,
    SourceAdapter,
    SourceNotPermitted,
    build_adapter,
    parse_rss_feed,
    parse_sitemap_xml,
)
from media_quotes.ai.llm_live import (
    escape_quote_delimiter,
    is_refusal_text,
    validate_pinned_snapshot,
)
from media_quotes.enums import DISCOVERY_METHODS
from media_quotes.registry import load_sources_csv
from media_quotes.text_utils import normalise_text

SOURCES_CSV = Path(__file__).resolve().parents[3] / "data" / "sources.csv"
ROWS = {row.source_id: row for row in load_sources_csv(SOURCES_CSV)}


def test_factory_builds_adapter_for_every_registered_method() -> None:
    for method in DISCOVERY_METHODS:
        row = ROWS["reuters"].model_copy(update={"discovery_method": method})
        assert isinstance(build_adapter(row), SourceAdapter)


def test_blocked_source_cannot_discover() -> None:
    # All registered sources are licensed now; use a synthetic unlicensed row.
    blocked = ROWS["reuters"].model_copy(
        update={"rights_status": "blocked", "enabled": False, "license_reference": ""}
    )
    adapter = build_adapter(blocked)
    assert adapter.permitted is False
    with pytest.raises(SourceNotPermitted):
        adapter.discover(date(2026, 10, 1), date(2026, 10, 2))


def test_web_discovery_is_never_permitted() -> None:
    web_row = ROWS["ap"].model_copy(update={"discovery_method": "web"})
    adapter = SourceAdapter(web_row)
    with pytest.raises(SourceNotPermitted):
        adapter.fetch("https://example.invalid/article")


def test_policy_flags_come_from_registry_without_network() -> None:
    adapter = build_adapter(ROWS["tass"])
    assert adapter.policy_flags()["claim_only"] is True
    assert adapter.policy_flags()["source_type"] == "state-controlled"


def test_licensed_row_is_permitted() -> None:
    row = ROWS["reuters"].model_copy(
        update={
            "rights_status": "license_held",
            "access_mode": "licensed_database",
            "license_reference": "LIC-1",
            "enabled": True,
            "discovery_method": "licensed_database",
        }
    )
    adapter = build_adapter(row)
    assert adapter.permitted is True
    with pytest.raises(NotImplementedError):
        adapter.fetch("licensed://article/1")


def test_rendered_fallback_is_rights_gated_and_opt_in(monkeypatch: Any) -> None:
    from media_quotes.adapters import base
    from media_quotes.source_configs import ExtractorHints

    seen: dict[str, Any] = {}

    def fake_parse(raw_html: str, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(base, "parse_newspaper_html", fake_parse)
    html = b"<html><article><p>Some article body text.</p></article></html>"
    hints = ExtractorHints(render_js=True)
    denied = ROWS["reuters"].model_copy(
        update={"enabled": False, "rights_status": "blocked", "license_reference": ""}
    )

    base.SourceAdapter(denied, extraction_fallback="rendered")._parse(
        html, use_trafilatura=True, source_url="https://example.invalid/a", extractor_hints=hints
    )
    assert seen["fallback"] is None

    base.SourceAdapter(
        ROWS["guardian"].model_copy(update={"enabled": True}), extraction_fallback="rendered"
    )._parse(
        html,
        use_trafilatura=True,
        source_url="https://example.invalid/a",
        extractor_hints=ExtractorHints(),
    )
    assert seen["fallback"] is None

    base.SourceAdapter(
        ROWS["guardian"].model_copy(update={"enabled": True}), extraction_fallback="rendered"
    )._parse(
        html, use_trafilatura=True, source_url="https://example.invalid/a", extractor_hints=hints
    )
    assert seen["fallback"] is not None


def test_live_html_without_article_uses_newspaper_parser(monkeypatch: Any) -> None:
    from media_quotes.adapters import base

    seen: list[bytes] = []

    def fake_parse(raw_html: str, **kwargs: Any) -> dict[str, Any]:
        seen.append(raw_html.encode())
        return {"extraction_method": "trafilatura_dom_v2"}

    monkeypatch.setattr(base, "parse_newspaper_html", fake_parse)
    html = b"<html><body><p>Live article body without an article tag.</p></body></html>"
    result = base.SourceAdapter(ROWS["guardian"])._parse(
        html, source_url="https://example.invalid/a"
    )
    assert seen == [html]
    assert result["extraction_method"] == "trafilatura_dom_v2"


def test_live_html_with_quote_span_uses_real_parser(monkeypatch: Any) -> None:
    from media_quotes.adapters import base

    seen: list[bytes] = []

    def fake_parse(raw_html: str, **kwargs: Any) -> dict[str, Any]:
        seen.append(raw_html.encode())
        return {"extraction_method": "trafilatura_dom_v2"}

    monkeypatch.setattr(base, "parse_newspaper_html", fake_parse)
    html = (
        b'<html><body><p><span class="quote">"The minister said talks would continue '
        b'next week."</span></p></body></html>'
    )
    result = base.SourceAdapter(ROWS["guardian"])._parse(
        html, source_url="https://example.invalid/a"
    )
    assert seen == [html]
    assert result["extraction_method"] == "trafilatura_dom_v2"


def test_replay_mode_routes_html_to_fixture_parser(monkeypatch: Any) -> None:
    from media_quotes.adapters import base

    def fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("replay must not use the live newspaper parser")

    monkeypatch.setattr(base, "parse_newspaper_html", fail)
    html = b"<html><body><p>Replayed article body.</p></body></html>"
    result = base.SourceAdapter(ROWS["guardian"], replay=True)._parse(html)
    assert result["extraction_method"] == "fixture_html_v1"


def test_fixture_parser_ignores_script_and_style_bodies() -> None:
    from media_quotes.adapters.html_extractor import _FixtureHTMLParser

    parser = _FixtureHTMLParser()
    parser.feed(
        "<html><head><title>Real headline</title>"
        '<script type="application/ld+json">'
        '{"headline":"SYNTHETIC FIXTURE - Other / Cross-cutting",'
        '"publisher":{"name":"New York Times APIs (synthetic fixture)"}}'
        '</script><style>.x { content: "css-only quote text here"; }</style></head>'
        '<body><article><p><span class="quote">Minister said "Every synthetic JSON quote must '
        'stay out of the published digest."</span></p></article></body></html>'
    )
    meta = parser.metadata()
    text = str(meta["article_text"])
    assert "SYNTHETIC FIXTURE" not in text
    assert "New York Times APIs" not in text
    assert "css-only quote text here" not in text
    assert str(meta["title"]) == "Real headline"
    assert len(meta["quote_spans"]) == 1
    assert "Every synthetic JSON quote must stay out of the published digest." in str(
        meta["quote_spans"][0]["quote_text"]
    )


def test_wider_retry_does_not_borrow_a_neighbouring_quotes_speaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from media_quotes.adapters import html_extractor as hx

    first = "First quote text about the war."
    second = "Second quote text about the war."
    text = (
        "John Doe said the following statement about roads. "
        f"“{first}” “{second}” More detail follows."
    )
    extracted = SimpleNamespace(
        text=text,
        metadata={},
        quality_ok=True,
        quality_reasons=[],
        used_fallback=False,
        extractor_version="test-v1",
    )

    class FakeParser:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def feed(self, _raw: str) -> None:
            pass

        def close(self) -> None:
            pass

        def metadata(self) -> dict[str, Any]:
            return {
                "title": "Test headline",
                "byline": "",
                "quote_spans": [
                    {"quote_text": first, "speaker": ""},
                    {"quote_text": second, "speaker": ""},
                ],
            }

    monkeypatch.setattr(hx, "_FixtureHTMLParser", FakeParser)
    monkeypatch.setattr(hx, "extract_article", lambda *_a, **_k: extracted)

    result = hx.parse_newspaper_html("<html><body><p>article</p></body></html>")
    spans = result["quote_spans"]
    assert len(spans) == 2
    # The first span gets its speaker from the wider paragraph context.
    assert normalise_text(str(spans[0]["speaker"])).casefold() == "john doe"
    # The second span must not inherit that cue across the neighbouring quote.
    assert not str(spans[1]["speaker"])


def _parse_with_spans(
    monkeypatch: pytest.MonkeyPatch, spans: list[dict[str, Any]], text: str
) -> list[dict[str, Any]]:
    from types import SimpleNamespace

    from media_quotes.adapters import html_extractor as hx

    extracted = SimpleNamespace(
        text=text,
        metadata={},
        quality_ok=True,
        quality_reasons=[],
        used_fallback=False,
        extractor_version="test-v1",
    )

    class FakeParser:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def feed(self, _raw: str) -> None:
            pass

        def close(self) -> None:
            pass

        def metadata(self) -> dict[str, Any]:
            return {"title": "Test headline", "byline": "", "quote_spans": spans}

    monkeypatch.setattr(hx, "_FixtureHTMLParser", FakeParser)
    monkeypatch.setattr(hx, "extract_article", lambda *_a, **_k: extracted)
    return list(hx.parse_newspaper_html("<html><body><p>article</p></body></html>")["quote_spans"])


def test_quote_html_data_speaker_follows_final_normalisation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = "First quote text about the war."
    second = "Second quote text about the war."
    text = (
        "Volodymyr Zelenskyy told reporters the situation was clear. "
        f"“{first}” “{second}” More detail follows."
    )
    stale_html = '<span data-speaker="Zelenskyy">“The quote &amp; the rest”</span>'
    spans = _parse_with_spans(
        monkeypatch,
        [
            {"quote_text": first, "speaker": "Zelenskyy", "quote_html": stale_html},
            {"quote_text": second, "speaker": "John Doe"},
        ],
        text,
    )
    assert spans[0]["speaker"] == "Volodymyr Zelenskyy"
    assert (
        spans[0]["quote_html"]
        == '<span data-speaker="Volodymyr Zelenskyy">“The quote &amp; the rest”</span>'
    )
    # Text-only spans never had quote_html and must not gain one.
    assert "quote_html" not in spans[1]


def test_surface_speaker_is_preserved_when_name_is_normalized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from media_quotes.adapters import html_extractor as hx

    quote = "A quote long enough to be considered real."
    monkeypatch.setattr(hx, "normalise_speaker_name", lambda *_a, **_k: "Dmitry Peskov")
    spans = _parse_with_spans(
        monkeypatch,
        [{"quote_text": quote, "speaker": "Peskov"}],
        f"Peskov said “{quote}” today.",
    )
    assert spans[0]["speaker"] == "Dmitry Peskov"
    assert spans[0]["speaker_surface"] == "Peskov"


def test_quote_html_speaker_attribute_escapes_final_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from media_quotes.adapters import html_extractor as hx

    quote = "A quote long enough to be considered real."
    monkeypatch.setattr(hx, "normalise_speaker_name", lambda *_a, **_k: 'A "B" & <C>')
    spans = _parse_with_spans(
        monkeypatch,
        [
            {
                "quote_text": quote,
                "speaker": "Old Name",
                "quote_html": '<span data-speaker="Old Name">“Safe &amp; escaped”</span>',
            }
        ],
        f"Someone said “{quote}” today.",
    )
    assert spans[0]["speaker"] == 'A "B" & <C>'
    assert (
        spans[0]["quote_html"]
        == '<span data-speaker="A &quot;B&quot; &amp; &lt;C&gt;">“Safe &amp; escaped”</span>'
    )


def test_explicit_dom_section_beats_context_inference(monkeypatch: pytest.MonkeyPatch) -> None:
    """A DOM data-section is authoritative even when the body screams another section."""
    from types import SimpleNamespace

    from media_quotes.adapters import html_extractor as hx
    from media_quotes.topics import load_topic_pack

    quote = "Air defence systems will arrive before winter."
    raw_html = (
        "<html><head><title>Front line update</title></head><body><article>"
        "<p>Missile strikes and shelling on the front line continue. "
        f'<span class="quote" data-section="international_support">“{quote}”</span>'
        "</p></article></body></html>"
    )
    extracted = SimpleNamespace(
        text=f"Front line shelling continues. “{quote}” Fighting goes on.",
        metadata={},
        quality_ok=True,
        quality_reasons=[],
        used_fallback=False,
        extractor_version="test-v1",
    )
    monkeypatch.setattr(hx, "extract_article", lambda *_a, **_k: extracted)
    result = hx.parse_newspaper_html(raw_html, topic_pack=load_topic_pack("ukraine-war"))

    spans = result["quote_spans"]
    assert len(spans) == 1
    assert spans[0]["section_id"] == "international_support"
    assert hx._EXPLICIT_SECTION_KEY not in spans[0]


def test_fixture_source_list_refs_and_read(tmp_path: Path) -> None:
    source_dir = tmp_path / "test-source"
    source_dir.mkdir(parents=True)
    (source_dir / "doc1.html").write_text("<p>Doc 1</p>", encoding="utf-8")
    (source_dir / "doc2.json").write_text("{}", encoding="utf-8")
    (source_dir / "ignored.txt").write_text("ignore", encoding="utf-8")

    fs = FixtureSource(root=tmp_path)
    refs = fs.list_refs("test-source")
    assert refs == [
        "fixture://test-source/doc1.html",
        "fixture://test-source/doc2.json",
    ]
    content = fs.read("fixture://test-source/doc1.html")
    assert content == b"<p>Doc 1</p>"

    # Nonexistent folder returns empty list
    assert fs.list_refs("nonexistent-source") == []


def test_fixture_source_path_traversal_and_invalid_refs(tmp_path: Path) -> None:
    fs = FixtureSource(root=tmp_path)
    # Missing scheme
    with pytest.raises(ValueError, match="not a fixture ref"):
        fs.read("https://example.com/file.html")
    # Invalid characters / source id
    with pytest.raises(ValueError, match="invalid fixture ref"):
        fs.read("fixture://invalid$source/doc.html")
    with pytest.raises(ValueError, match="invalid fixture ref"):
        fs.read("fixture://source/../escape.html")
    with pytest.raises(ValueError, match="invalid fixture source id"):
        fs.list_refs("../escape")

    source_dir = tmp_path / "valid-src"
    source_dir.mkdir()
    # Missing file inside valid source dir
    with pytest.raises(FileNotFoundError, match="fixture not found"):
        fs.read("fixture://valid-src/missing.html")


def test_fixture_source_symlink_stays_in_its_source(tmp_path: Path) -> None:
    fs = FixtureSource(root=tmp_path)
    first = tmp_path / "source-a"
    second = tmp_path / "source-b"
    first.mkdir()
    second.mkdir()
    (second / "secret.html").write_text("<p>secret</p>", encoding="utf-8")
    try:
        (first / "link.html").symlink_to(second / "secret.html")
    except OSError as exc:  # Windows may deny symlink creation without developer mode.
        pytest.skip(f"symlinks unavailable: {exc}")
    with pytest.raises(ValueError, match="escapes the fixture source"):
        fs.read("fixture://source-a/link.html")
    assert fs.list_refs("source-a") == []


def test_blob_cache_store_and_read(tmp_path: Path) -> None:
    cache = BlobCache(root=tmp_path)
    data = b"<h1>Article Title</h1><p>Body text</p>"
    digest, path = cache.store("guardian", data)
    assert path.is_file()
    assert cache.read("guardian", digest) == data

    # Idempotent second store returns existing file immediately
    digest2, path2 = cache.store("guardian", data)
    assert digest2 == digest
    assert path2 == path

    # Validation guards
    with pytest.raises(ValueError, match="invalid source id"):
        cache.store("bad/source", data)
    with pytest.raises(ValueError, match="invalid suffix"):
        cache.store("guardian", data, suffix=".exe;rm -rf")
    with pytest.raises(ValueError, match="invalid source_id or sha256 digest"):
        cache.read("guardian", "not-a-sha256")
    with pytest.raises(FileNotFoundError, match="blob not found"):
        cache.read("guardian", "a" * 64)


def test_rss_and_sitemap_payload_limits() -> None:
    tiny_rss = (
        '<?xml version="1.0"?><rss><channel>'
        "<item><title>Item 1</title><link>https://example.com/1</link></item>"
        "<item><title>Item 2</title><link>https://example.com/2</link></item>"
        "</channel></rss>"
    )
    # max_items cap
    items = parse_rss_feed(tiny_rss, max_items=1)
    assert len(items) == 1
    assert items[0]["url"] == "https://example.com/1"

    # max_bytes cap
    with pytest.raises(ValueError, match="exceeds size limit"):
        parse_rss_feed(tiny_rss, max_bytes=10)

    tiny_sitemap = (
        '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        "<url><loc>https://example.com/a</loc></url>"
        "<url><loc>https://example.com/b</loc></url>"
        "</urlset>"
    )
    entries = parse_sitemap_xml(tiny_sitemap, max_items=1)
    assert len(entries) == 1
    assert entries[0]["url"] == "https://example.com/a"

    with pytest.raises(ValueError, match="exceeds size limit"):
        parse_sitemap_xml(tiny_sitemap, max_bytes=10)


def test_escape_quote_delimiter_and_refusal_heuristics() -> None:
    # Delimiter escaping
    assert escape_quote_delimiter("<quote>hello</quote>") == "&lt;quote>hello&lt;/quote>"
    assert (
        escape_quote_delimiter("<QUOTE attr='1'>test</QUOTE>")
        == "&lt;QUOTE attr='1'>test&lt;/QUOTE>"
    )
    assert escape_quote_delimiter("Normal text without tags") == "Normal text without tags"

    # Refusal heuristic precision
    assert is_refusal_text("I refuse to answer this.") is True
    assert is_refusal_text("As an AI model, I cannot complete this task.") is True
    assert is_refusal_text("I must refuse to fulfill this request.") is True

    # Valid news content discussing refusal is NOT flagged as model refusal
    assert is_refusal_text('{"summary": "The minister refused to sign the treaty."}') is False
    assert (
        is_refusal_text("The minister refused to sign the treaty at yesterday's summit.") is False
    )
    assert is_refusal_text("", message_refusal="explicit refusal") is True

    # Pin validation
    assert (
        validate_pinned_snapshot("openai/gpt-4o-mini-2024-07-18") == "openai/gpt-4o-mini-2024-07-18"
    )
    from media_quotes.exceptions import ConfigError

    for bad in ("", "unset", "latest", "null", "none"):
        with pytest.raises(ConfigError, match="must be pinned"):
            validate_pinned_snapshot(bad)
