"""Offline branch-coverage tests for admission validation and config loading.

Covers parse/validation/fallback paths in source_configs, ingestion.admission and
source_topics using in-memory configs, temp files and httpx.MockTransport only.
"""

from __future__ import annotations

import csv
import json
import socket
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

import media_quotes.ingestion.fetch as fetch
from conftest import settings_for
from media_quotes.config import Settings
from media_quotes.ingestion.admission import _configured_feed_url, probe_source_live
from media_quotes.registry import EXPECTED_COLUMNS
from media_quotes.source_configs import (
    ExtractorHints,
    SourceConfig,
    SourceRouteConfig,
    _csv_bool_str,
    _csv_paywalled_str,
    load_registry_rows,
    load_routes_from_sources,
    load_source_config,
    load_source_config_file,
    load_source_configs,
    probe_source_admission,
    scaffold_source_config,
    sync_sources_to_csv,
)
from media_quotes.source_topics import (
    SourceTopicRoute,
    load_source_topic_routes,
    validate_topic_configuration,
)

TOPIC = "ukraine-war"
HOME = "https://www.example.com"
FEED = "https://www.example.com/feed.xml"
ARTICLE_URL = "https://www.example.com/article"
REPORT_DATE = date(2026, 11, 24)
_QUOTE_HTML = (
    '<html><body><p>"The situation on the ground remains difficult '
    'and the front line is unstable today."</p></body></html>'
)

_ROUTES_HEADER = (
    "source_id,route_id,route_type,discovery_url,topic_rule_id,priority,"
    "fallback_route_id,approved,license_reference,translation_rights_confirmed,notes"
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _cfg(**overrides: object) -> SourceConfig:
    payload: dict[str, Any] = {
        "source_id": "example",
        "source_name": "Example News",
        "homepage_url": "https://example.com",
        "tier": 3,
        "cadence_hours": 24,
        "country_region": "Global",
        "source_type": "independent",
        "language": "en",
        "rights_status": "license_held",
        "access_mode": "official_api",
        "discovery_method": "rss",
        "archive_start_date": "2026-10-01",
    }
    payload.update(overrides)
    return SourceConfig.model_validate(payload)


def _adm_cfg(**overrides: object) -> SourceConfig:
    payload: dict[str, Any] = {
        "source_id": "probe-news",
        "source_name": "Probe News",
        "homepage_url": HOME,
        "feed_url": FEED,
        "tier": 3,
        "cadence_hours": 24,
        "country_region": "Global",
        "source_type": "independent",
        "language": "en",
        "rights_status": "pending_counsel_review",
        "access_mode": "pending_review",
        "discovery_method": "web",
        "archive_start_date": date(2026, 10, 1),
        "content_hosts": ["www.example.com"],
    }
    payload.update(overrides)
    return SourceConfig.model_validate(payload)


def _adm_settings(tmp_path: Path) -> Settings:
    return settings_for(tmp_path, report_date=REPORT_DATE, active_topic=TOPIC)


def _write_config(root: Path, config: SourceConfig) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{config.source_id}.json"
    path.write_text(json.dumps(config.model_dump(mode="json")), encoding="utf-8")
    return path


def _csv_row(cfg: SourceConfig) -> dict[str, str]:
    return {
        "source_id": cfg.source_id,
        "source_name": cfg.source_name,
        "homepage_url": cfg.homepage_url,
        "feed_url": cfg.feed_url,
        "tier": str(cfg.tier),
        "cadence_hours": str(cfg.cadence_hours),
        "country_region": cfg.country_region,
        "source_type": cfg.source_type,
        "claim_only": _csv_bool_str(cfg.claim_only),
        "language": cfg.language,
        "requires_translation": _csv_bool_str(cfg.requires_translation),
        "paywalled": _csv_paywalled_str(cfg.paywalled),
        "rights_status": cfg.rights_status,
        "access_mode": cfg.access_mode,
        "license_reference": cfg.license_reference,
        "discovery_method": cfg.discovery_method,
        "archive_start_date": cfg.archive_start_date.isoformat(),
        "enabled": _csv_bool_str(cfg.enabled),
        "tier_block": _csv_bool_str(cfg.tier_block),
        "blocker_reason": cfg.blocker_reason,
        "availability_status": cfg.availability_status,
        "notes": cfg.notes,
    }


def _write_sources_csv(path: Path, configs: list[SourceConfig]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPECTED_COLUMNS)
        writer.writeheader()
        for config in configs:
            writer.writerow(_csv_row(config))


def _write_routes_csv(path: Path, rows: list[str]) -> None:
    path.write_text("\n".join([_ROUTES_HEADER, *rows]) + "\n", encoding="utf-8")


def _route(
    source_id: str,
    route_id: str,
    *,
    topic_rule_id: str = "rules",
    fallback: str = "",
    approved: bool = False,
    license_ref: str = "LIC",
    translation: bool = False,
) -> SourceTopicRoute:
    return SourceTopicRoute(
        source_id=source_id,
        route_id=route_id,
        route_type="api",
        discovery_url="https://example.com",
        topic_rule_id=topic_rule_id,
        priority=0,
        fallback_route_id=fallback,
        approved=approved,
        license_reference=license_ref,
        translation_rights_confirmed=translation,
        notes="",
    )


@pytest.fixture(autouse=True)
def _offline_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ``check_dns=True`` for the live probe deterministic and offline."""

    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", resolve)


# ---------------------------------------------------------------------------
# source_topics
# ---------------------------------------------------------------------------


def test_load_routes_header_contract_errors(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="no header row"):
        load_source_topic_routes(empty)

    duplicate = tmp_path / "dup.csv"
    duplicate.write_text("source_id,source_id,route_id\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate column names"):
        load_source_topic_routes(duplicate)


def test_load_routes_rejects_extra_values(tmp_path: Path) -> None:
    path = tmp_path / "extra.csv"
    _write_routes_csv(
        path,
        ["guardian,rss,topic_rss,https://example.org,wwar,10,,true,LIC-1,false,notes,extra"],
    )
    with pytest.raises(ValueError, match="more values than header columns"):
        load_source_topic_routes(path)


def test_validate_topic_configuration_reports_all_contract_errors() -> None:
    routes = {
        "a": [
            _route("a", "bad-rule", topic_rule_id="missing"),
            _route("a", "bad-fallback", fallback="nope"),
            _route("a", "unlicensed", approved=True, license_ref=""),
            _route("a", "trans", translation=True, license_ref=""),
            _route("a", "cycle-a", fallback="cycle-b"),
            _route("a", "cycle-b", fallback="cycle-a"),
            _route("a", "chain-1", fallback="chain-2"),
            _route("a", "chain-2"),
        ]
    }
    rows = [
        SimpleNamespace(source_id="a", usable=False),
        SimpleNamespace(source_id="b", usable=True),
    ]
    errors = validate_topic_configuration(routes, {"rules": {}}, rows)
    joined = "\n".join(errors)
    assert "a/bad-rule: unresolved topic rule 'missing'" in joined
    assert "a/bad-fallback: unresolved fallback 'nope'" in joined
    assert "cyclic fallback route chain (cycle-a -> cycle-b -> cycle-a)" in joined
    assert "a/unlicensed: approved route has no licence reference" in joined
    assert "a/trans: translation rights confirmed without licence reference" in joined
    assert "b: no source topic routes" in joined
    assert "b: enabled source has no approved route" in joined


# ---------------------------------------------------------------------------
# source_configs: admission probe and models
# ---------------------------------------------------------------------------


def test_probe_feed_parsing_counts_and_archive_depth() -> None:
    feed = (
        "<rss><item><pubDate>2026-09-01</pubDate></item>"
        "<item><pubDate>2026-10-05</pubDate></item></rss>"
    )
    result = probe_source_admission(
        HOME,
        feed_url=f"{HOME}/feed.xml",
        feed_sample_content=feed,
        archive_start_date=date(2026, 10, 1),
    )
    assert result["feed_entries_found"] == 2
    assert result["earliest_feed_date"] == "2026-09-01"
    assert result["archive_depth_ok"] is True
    assert result["feed_depth_ok"] is True
    assert result["admission_ready"] is True

    atom = "<feed><entry><updated>2026-11-01</updated></entry></feed>"
    result = probe_source_admission(
        HOME, feed_sample_content=atom, archive_start_date=date(2026, 10, 1)
    )
    assert result["feed_entries_found"] == 1
    assert result["archive_depth_ok"] is False
    assert result["admission_ready"] is False

    mixed = "<rss><item></item><entry></entry><url></url><sitemap></sitemap></rss>"
    result = probe_source_admission(HOME, feed_sample_content=mixed)
    assert result["feed_entries_found"] == 1
    assert result["earliest_feed_date"] is None

    undated = probe_source_admission(
        HOME,
        feed_sample_content="<rss><item><pubDate>2026-13-40</pubDate></item></rss>",
        archive_start_date=date(2026, 10, 1),
    )
    assert undated["earliest_feed_date"] is None
    assert undated["archive_depth_ok"] is True

    result = probe_source_admission(HOME, feed_sample_content="<rss/>")
    assert result["feed_depth_ok"] is False


def test_probe_first_hand_check() -> None:
    result = probe_source_admission(
        HOME, sample_article_html=_QUOTE_HTML, sample_article_url=ARTICLE_URL
    )
    assert result["sample_quotes_found"] >= 1
    assert result["first_hand_check_ok"] is True

    no_quotes = probe_source_admission(
        HOME, sample_article_html="<html><body><p>Nothing quotable here.</p></body></html>"
    )
    assert no_quotes["sample_quotes_found"] == 0
    assert no_quotes["first_hand_check_ok"] is False

    absent = probe_source_admission(HOME)
    assert absent["first_hand_check_ok"] is True
    assert absent["feed_depth_ok"] is True


def test_extractor_hints_to_extraction_params() -> None:
    hints = ExtractorHints(
        adapter="custom",
        default_feed_url=f"{HOME}/feed.xml",
        favor_precision=False,
        favor_recall=True,
        include_comments=True,
        include_tables=True,
        min_text_length=50,
        fallback_byline="By Reporter",
        strip_selectors=[".ad"],
        render_js=True,
    )
    params = hints.to_extraction_params()
    assert params.favor_recall is True
    assert params.favor_precision is False
    assert params.include_comments is True
    assert params.include_tables is True


def test_route_config_path_prefixes_and_projection() -> None:
    route = SourceRouteConfig(
        route_id="r",
        route_type="brute",
        topic_rule_id="ukraine-v1",
        path_prefixes=[" /World/ "],
    )
    assert route.path_prefixes == ["/World/"]
    projected = route.to_source_topic_route("example")
    assert projected.source_id == "example"
    assert projected.route_id == "r"
    with pytest.raises(ValidationError, match="must start with '/'"):
        SourceRouteConfig(
            route_id="r", route_type="brute", topic_rule_id="ukraine-v1", path_prefixes=["World"]
        )


def test_source_config_validators() -> None:
    cfg = _cfg(
        claim_only=True,
        redirect_hosts=[" WWW.Example.com "],
        content_hosts=["FEEDS.example.com"],
        excluded_path_prefixes=[" /World/ "],
    )
    assert cfg.archive_start_date == date(2026, 10, 1)
    assert cfg.redirect_hosts == ["www.example.com"]
    assert cfg.content_hosts == ["feeds.example.com"]
    assert cfg.excluded_path_prefixes == ["/World/"]
    with pytest.raises(ValidationError, match="hostnames only"):
        _cfg(redirect_hosts=["https://example.com"])
    with pytest.raises(ValidationError, match="must start with '/'"):
        _cfg(excluded_path_prefixes=["World"])


def test_routes_for_topic_and_discovery_feed_urls() -> None:
    cfg = _cfg(
        routes=[
            {
                "route_id": "low",
                "route_type": "topic_rss",
                "topic_rule_id": "ukraine-v1",
                "topic_id": "ukraine-war",
                "discovery_url": "https://x.example/rss",
                "priority": 10,
                "approved": True,
            },
            {
                "route_id": "high",
                "route_type": "sitemap",
                "topic_rule_id": "ukraine-v2",
                "topic_id": "ukraine-war",
                "discovery_url": "https://x.example/sitemap.xml",
                "priority": 20,
                "approved": True,
            },
            {
                "route_id": "unapproved",
                "route_type": "topic_rss",
                "topic_rule_id": "ukraine-v3",
                "topic_id": "ukraine-war",
                "discovery_url": "https://x.example/unapproved.xml",
                "priority": 5,
                "approved": False,
            },
        ]
    )
    assert [r.route_id for r in cfg.routes_for_topic("ukraine-war")] == [
        "unapproved",
        "low",
        "high",
    ]
    assert [r.route_id for r in cfg.routes_for_topic(rule_id="ukraine-v1")] == ["low"]
    assert len(cfg.routes_for_topic()) == 3
    assert cfg.discovery_feed_url("ukraine-war") == "https://x.example/rss"

    assert _cfg(feed_url="https://x.example/default.xml").discovery_feed_url("other") == (
        "https://x.example/default.xml"
    )
    hinted = _cfg(extractor_hints={"default_feed_url": "https://x.example/hint.xml"})
    assert hinted.discovery_feed_url("other") == "https://x.example/hint.xml"
    only_route = _cfg(
        routes=[
            {
                "route_id": "r",
                "route_type": "web",
                "topic_rule_id": "other-v1",
                "discovery_url": "https://x.example/feed.xml",
                "approved": True,
            }
        ]
    )
    assert only_route.discovery_feed_url("unmatched") == "https://x.example/feed.xml"
    assert _cfg().discovery_feed_url() == ""


# ---------------------------------------------------------------------------
# source_configs: loading, registry, routes, sync, scaffold
# ---------------------------------------------------------------------------


def test_load_source_config_file_and_directory(tmp_path: Path) -> None:
    root = tmp_path / "sources"
    path = _write_config(root, _cfg())
    assert load_source_config_file(path).source_id == "example"

    mismatched = root / "wrong.json"
    mismatched.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        load_source_config_file(mismatched)
    mismatched.unlink()

    _write_config(root, _cfg(source_id="aaa", tier=1))
    (root / "ignored.schema.json").write_text("{}", encoding="utf-8")
    assert [c.source_id for c in load_source_configs(root)] == ["aaa", "example"]
    assert load_source_configs(tmp_path / "missing") == []


def test_load_source_config_by_id(tmp_path: Path) -> None:
    root = tmp_path / "sources"
    _write_config(root, _cfg())
    assert load_source_config("example", root).source_id == "example"
    with pytest.raises(ValueError, match="invalid source_id"):
        load_source_config("bad id!", root)
    with pytest.raises(FileNotFoundError):
        load_source_config("missing", root)


def test_load_registry_rows_with_and_without_fallback(tmp_path: Path) -> None:
    root = tmp_path / "sources"
    csv_path = tmp_path / "sources.csv"
    abc = _cfg(source_id="aaa", tier=3)
    bbb = _cfg(source_id="bbb", tier=1)
    zzz = _cfg(source_id="zzz")

    _write_sources_csv(csv_path, [zzz])
    assert [row.source_id for row in load_registry_rows(root, fallback_csv=csv_path)] == ["zzz"]
    assert load_registry_rows(root) == []

    _write_config(root, abc)
    _write_config(root, bbb)
    _write_sources_csv(csv_path, [bbb, zzz])
    assert [row.source_id for row in load_registry_rows(root, fallback_csv=csv_path)] == [
        "bbb",
        "aaa",
    ]
    assert [row.source_id for row in load_registry_rows(root)] == ["bbb", "aaa"]


def test_load_routes_from_sources_with_additive_fallback(tmp_path: Path) -> None:
    root = tmp_path / "sources"
    _write_config(
        root,
        _cfg(
            source_id="aaa",
            routes=[
                {
                    "route_id": "r1",
                    "route_type": "topic_rss",
                    "topic_rule_id": "x",
                    "priority": 10,
                    "approved": True,
                    "license_reference": "LIC",
                }
            ],
        ),
    )
    _write_config(root, _cfg(source_id="bbb"))

    routes_csv = tmp_path / "routes.csv"
    _write_routes_csv(
        routes_csv,
        [
            "aaa,r1,api,https://csv.example/other,x,5,,true,LIC-CSV,false,csv-dup",
            "bbb,r2,api,https://csv.example/bbb,x,3,,true,LIC-2,false,csv-only",
        ],
    )
    combined = load_routes_from_sources(root, fallback_csv=routes_csv)
    assert list(combined) == ["aaa", "bbb"]
    assert [r.route_id for r in combined["aaa"]] == ["r1"]
    assert combined["aaa"][0].license_reference == "LIC"  # JSON wins on collision
    assert [r.route_id for r in combined["bbb"]] == ["r2"]
    assert list(load_routes_from_sources(root)) == ["aaa"]


def test_sync_sources_to_csv(tmp_path: Path) -> None:
    root = tmp_path / "sources"
    aaa = _cfg(
        source_id="aaa",
        tier=3,
        paywalled=True,
        routes=[
            {
                "route_id": "r1",
                "route_type": "topic_rss",
                "topic_rule_id": "x",
                "priority": 10,
                "approved": True,
                "license_reference": "LIC-R",
                "translation_rights_confirmed": True,
            }
        ],
    )
    bbb = _cfg(source_id="bbb", tier=1, paywalled=None)
    _write_config(root, aaa)
    _write_config(root, bbb)

    sources_csv = tmp_path / "sources.csv"
    routes_csv = tmp_path / "routes.csv"
    _write_sources_csv(sources_csv, [bbb, _cfg(source_id="zzz")])  # bbb first; zzz is CSV-only
    assert sync_sources_to_csv(root, sources_csv=sources_csv, routes_csv=routes_csv) == (2, 1)

    sources_text = sources_csv.read_text(encoding="utf-8")
    assert sources_text.index("bbb") < sources_text.index("aaa")
    assert ",unknown," in sources_text
    routes_text = routes_csv.read_text(encoding="utf-8")
    assert "LIC-R" in routes_text

    assert _csv_bool_str(True) == "true"
    assert _csv_bool_str(False) == "false"
    assert _csv_paywalled_str(None) == "unknown"
    assert _csv_paywalled_str(False) == "false"
    assert sync_sources_to_csv(root, sources_csv=sources_csv) == (2, 0)


def test_scaffold_source_config(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid source_id"):
        scaffold_source_config(
            "Bad ID!", source_name="X", homepage_url="https://x.example", out_dir=tmp_path
        )

    target = scaffold_source_config(
        "newsource",
        source_name="  ",
        homepage_url="https://newsource.example",
        feed_url="https://newsource.example/feed.xml",
        language="FR",
        topic_id=TOPIC,
        out_dir=tmp_path,
    )
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["source_id"] == "newsource"
    assert payload["source_name"] == "NEWSOURCE"
    assert payload["requires_translation"] is True
    assert payload["rights_status"] == "pending_counsel_review"
    assert payload["routes"][0]["route_type"] == "topic_rss"
    assert payload["original_reporting_flag"] == "unknown"

    web_target = scaffold_source_config(
        "webnews", source_name="Web", homepage_url="https://web.example", out_dir=tmp_path
    )
    assert json.loads(web_target.read_text(encoding="utf-8"))["routes"][0]["route_type"] == "web"

    with pytest.raises(FileExistsError):
        scaffold_source_config(
            "newsource", source_name="X", homepage_url="https://newsource.example", out_dir=tmp_path
        )


# ---------------------------------------------------------------------------
# ingestion.admission
# ---------------------------------------------------------------------------


def test_configured_feed_url_fallbacks() -> None:
    assert _configured_feed_url(_adm_cfg(), TOPIC) == FEED
    assert (
        _configured_feed_url(
            _adm_cfg(feed_url="", extractor_hints={"default_feed_url": f"{HOME}/hint.xml"}), TOPIC
        )
        == f"{HOME}/hint.xml"
    )
    routed = _adm_cfg(
        feed_url="",
        routes=[
            {
                "route_id": "r",
                "route_type": "web",
                "topic_rule_id": f"{TOPIC}-v1",
                "discovery_url": f"{HOME}/route.xml",
                "approved": False,
            }
        ],
    )
    assert _configured_feed_url(routed, TOPIC) == f"{HOME}/route.xml"
    assert _configured_feed_url(_adm_cfg(feed_url=""), TOPIC) == ""


def test_probe_rejects_non_https_and_unregistered_host(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=""))
    http_report = probe_source_live(
        _adm_cfg(feed_url="http://www.example.com/feed.xml"),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=transport,
    )
    assert any("requires https" in error for error in http_report["errors"])
    assert http_report["feed_depth_ok"] is False

    # A URL with no hostname cannot be registered, so get() rejects it per-host.
    hostless_report = probe_source_live(
        _adm_cfg(feed_url="https:///feed.xml"),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=transport,
    )
    assert any("host is not registered" in error for error in hostless_report["errors"])


def test_probe_response_too_large(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, headers={"content-length": "999999999999"}, text="<rss/>")

    report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(handler),
    )
    assert any("response too large" in error for error in report["errors"])
    assert report["feed_depth_ok"] is False


def test_probe_sitemap_candidate_and_sample(tmp_path: Path) -> None:
    sitemap = (
        "<urlset><url><loc>https://www.example.com/article</loc>"
        "<lastmod>2026-10-01</lastmod></url></urlset>"
    )
    bodies = {
        "/robots.txt": "User-agent: *\nAllow: /\n",
        "/feed.xml": sitemap,
        "/article": _QUOTE_HTML,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = bodies.get(request.url.path)
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404)

    report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(handler),
    )
    assert report["sample_url"] == ARTICLE_URL
    assert report["network_calls"] == 3
    assert report["first_hand_check_ok"] is True
    assert report["admission_ready"] is True


def test_probe_feed_parse_failure_and_robots_disallow(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        bodies = {
            "/robots.txt": "User-agent: *\nDisallow: /\n",
            "/feed.xml": "not xml <<<",
        }
        body = bodies.get(request.url.path)
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404)

    report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(handler),
    )
    assert any("feed parse failed" in error for error in report["errors"])
    assert report["sample_url"] == ""
    assert report["admission_ready"] is False

    settings = _adm_settings(tmp_path)
    path = settings.audit_dir / "admission" / f"probe-news-{REPORT_DATE.isoformat()}.json"
    assert path.is_file()
    assert json.loads(path.read_text(encoding="utf-8"))["probe_granted_rights"] is False


def test_probe_redirect_chunk_limit_and_failed_robots(tmp_path: Path) -> None:
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url.path == "/feed.xml":
            return httpx.Response(301, headers={"location": "/other.xml"})
        return httpx.Response(404)

    redirect_report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(redirect_handler),
    )
    assert any("unexpected redirect" in error for error in redirect_report["errors"])

    small_settings = settings_for(
        tmp_path, report_date=REPORT_DATE, active_topic=TOPIC, fetch_max_bytes=100
    )

    def oversized_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="Allow: /\n")
        return httpx.Response(200, text="x" * 500)

    oversized_report = probe_source_live(
        _adm_cfg(),
        settings=small_settings,
        topic_id=TOPIC,
        transport=httpx.MockTransport(oversized_handler),
    )
    assert any("response too large" in error for error in oversized_report["errors"])

    def failed_robots_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(503)
        if request.url.path == "/feed.xml":
            return httpx.Response(200, text="<rss><item><pubDate>2026-10-01</pubDate></item></rss>")
        return httpx.Response(404)

    failed_report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(failed_robots_handler),
    )
    assert failed_report["robots_txt_ok"] is False
    assert failed_report["admission_ready"] is False
    assert any("robots.txt could not be fetched" in error for error in failed_report["errors"])


def test_probe_private_ip_is_rejected_before_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def private_dns(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port))]

    monkeypatch.setattr(fetch.socket, "getaddrinfo", private_dns)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text="")

    report = probe_source_live(
        _adm_cfg(),
        settings=_adm_settings(tmp_path),
        topic_id=TOPIC,
        transport=httpx.MockTransport(handler),
    )
    assert requests == []
    assert report["network_calls"] == 0
    assert any("non-global IP" in error for error in report["errors"])
