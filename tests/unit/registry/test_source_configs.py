"""SourceConfig validation and serialization."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from media_quotes.source_configs import SourceConfig, load_source_config, scaffold_source_config


def test_robots_disallow_feed_url() -> None:
    from media_quotes.source_configs import robots_allows

    robots = "User-agent: *\nDisallow: /private/feed.xml\n"
    url = "https://example.com/private/feed.xml"
    assert robots_allows(robots, url) is False
    assert robots_allows(robots, "https://example.com/public/feed.xml") is True


def test_robots_group_specific_user_agent() -> None:
    from media_quotes.source_configs import probe_source_admission, robots_allows

    robots = (
        "User-agent: *\nDisallow: /\nUser-agent: MediaQuotesBot\nDisallow: /blocked\nAllow: /\n"
    )
    assert robots_allows(robots, "https://example.com/open", "MediaQuotesBot/0.1") is True
    assert robots_allows(robots, "https://example.com/blocked", "MediaQuotesBot/0.1") is False
    report = probe_source_admission(
        "https://example.com",
        feed_url="https://example.com/blocked",
        robots_txt_content=robots,
        user_agent="MediaQuotesBot/0.1",
    )
    assert report["robots_txt_ok"] is False
    assert report["admission_ready"] is False


def _config(**overrides: object) -> SourceConfig:
    payload: dict[str, object] = {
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


def test_path_prefixes_keep_case_but_strip_whitespace() -> None:
    config = _config(
        excluded_path_prefixes=[" /World/ "],
        routes=[
            {
                "route_id": "brute-main",
                "route_type": "brute",
                "topic_rule_id": "ukraine-v1",
                "path_prefixes": [" /World/ "],
            }
        ],
    )
    assert config.excluded_path_prefixes == ["/World/"]
    assert config.routes[0].path_prefixes == ["/World/"]


def test_probe_treats_an_impossible_feed_date_as_undated() -> None:
    from media_quotes.source_configs import probe_source_admission

    result = probe_source_admission(
        "https://example.com",
        feed_sample_content="<rss><item><pubDate>2026-13-40</pubDate></item></rss>",
        archive_start_date=date(2026, 10, 1),
    )
    assert result["earliest_feed_date"] is None
    assert result["archive_depth_ok"] is True
    assert result["admission_ready"] is True


def test_probe_counts_sitemap_entries_as_feed_depth() -> None:
    from media_quotes.source_configs import probe_source_admission

    for sample in (
        "<urlset><url><loc>https://example.com/a</loc></url></urlset>",
        "<sitemapindex><sitemap><loc>https://example.com/a.xml</loc></sitemap></sitemapindex>",
    ):
        result = probe_source_admission("https://example.com", feed_sample_content=sample)
        assert result["feed_entries_found"] == 1
        assert result["feed_depth_ok"] is True


def test_content_hosts_default_empty() -> None:
    config = _config()
    assert config.content_hosts == []


def test_content_hosts_accepts_hostnames_only() -> None:
    config = _config(content_hosts=[" WWW.Example.com ", "feeds.example.com"])
    assert config.content_hosts == ["www.example.com", "feeds.example.com"]
    for invalid in ("https://example.com/path", "example.com/news", "user@example.com"):
        with pytest.raises(ValidationError, match="hostnames only"):
            _config(content_hosts=[invalid])


def test_bbc_content_hosts_are_registered() -> None:
    config = load_source_config("bbc")
    assert config.content_hosts == ["www.bbc.co.uk", "feeds.bbci.co.uk"]


def test_bbc_daily_feed_stays_rss_despite_archive_sitemap_route() -> None:
    config = load_source_config("bbc")
    assert config.discovery_feed_url("ukraine-war") == "https://feeds.bbci.co.uk/news/rss.xml"
    assert any(route.route_type == "sitemapindex" for route in config.routes)
    assert "/naidheachdan/" in config.excluded_path_prefixes


def test_reuters_has_no_extra_content_hosts() -> None:
    config = load_source_config("reuters")
    assert config.content_hosts == []


def test_original_reporting_flag_defaults_to_first_hand_for_legacy_configs() -> None:
    # Legacy configs predate the field, so the model default keeps them first-hand.
    assert _config().original_reporting_flag == "first-hand"
    assert load_source_config("guardian").original_reporting_flag == "first-hand"


def test_original_reporting_flag_rejects_unknown_values() -> None:
    with pytest.raises(ValidationError):
        _config(original_reporting_flag="misreported")


def test_scaffold_serializes_new_fields(tmp_path: Path) -> None:
    path = scaffold_source_config(
        "newsource",
        source_name="New Source",
        homepage_url="https://newsource.example",
        out_dir=tmp_path,
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["content_hosts"] == []
    # A scaffolded source is never assumed to be first-hand; rights review must opt in.
    assert payload["original_reporting_flag"] == "unknown"
