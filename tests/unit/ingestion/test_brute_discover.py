"""Tests for the shared brute-sitemap helpers."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, ClassVar

import pytest

from media_quotes.config import Settings
from media_quotes.ingestion import brute

_ALLOWED = frozenset({"www.reuters.com"})
_TEMPLATE = "https://www.reuters.com/sitemap/{ym}/{dd}/{part}/"
_PAGE = b"""<html><body>
<a href="/world/europe/ukraine-front-2026-10-01/">Russia Ukraine war front line</a>
<a href="/world/europe/football-2026-10-01/">Football results</a>
<a href="/world/europe/ukraine-front-2026-10-01/">Duplicate link</a>
<a href="/business/ukraine-sanctions-2026-10-01/">Business Ukraine</a>
<a href="https://evil.example/world/ukraine-2026-10-01/">Other host</a>
</body></html>"""
_EMPTY = b"<html><body>We don't have any articles published on this day.</body></html>"


def test_iter_sitemap_urls_formats_and_bounds() -> None:
    urls = list(brute.iter_sitemap_urls(_TEMPLATE, date(2026, 10, 1), date(2026, 10, 2), 2))
    assert [url for _, _, url in urls] == [
        "https://www.reuters.com/sitemap/2026-10/01/1/",
        "https://www.reuters.com/sitemap/2026-10/01/2/",
        "https://www.reuters.com/sitemap/2026-10/02/1/",
        "https://www.reuters.com/sitemap/2026-10/02/2/",
    ]
    assert urls[0][0] == "2026-10-01"


def test_parse_article_links_filters_and_dedupes() -> None:
    links = brute.parse_article_links(
        _PAGE, "https://www.reuters.com/sitemap/2026-10/01/1/", _ALLOWED
    )
    assert [link["url"] for link in links] == [
        "https://www.reuters.com/world/europe/ukraine-front-2026-10-01/",
        "https://www.reuters.com/world/europe/football-2026-10-01/",
    ]
    assert links[0]["title"] == "Russia Ukraine war front line"


def test_page_is_empty() -> None:
    assert brute.page_is_empty(_EMPTY)
    assert not brute.page_is_empty(_PAGE)


def test_topic_screen_is_conservative() -> None:
    class Pack:
        def all_quick_keywords(self) -> tuple[str, ...]:
            return ("ukraine",)

    screen = brute.build_topic_screen(Pack())  # type: ignore[arg-type]
    assert screen is not None
    assert screen("Ukraine front line")
    assert not screen("Football results")


def test_brute_discover_default_is_dry_run_without_network_discovery(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    monkeypatch.setattr(brute_discover, "get_settings", lambda: Settings(_env_file=None))

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("default dry-run must not call network discovery")

    monkeypatch.setattr(brute_discover, "discover_historical_articles", forbidden)
    assert brute_discover.main(["--from", "2026-10-01", "--to", "2026-10-02"]) == 0
    assert "candidate_pages" in capsys.readouterr().out


def test_brute_discover_execute_runs_discovery_and_writes_manifest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    settings = Settings(_env_file=None).model_copy(update={"output_dir": tmp_path})
    monkeypatch.setattr(brute_discover, "get_settings", lambda: settings)
    seen: list[dict[str, Any]] = []
    configs: list[Any] = []

    class Result:
        sitemaps_fetched = 2
        candidates: ClassVar[list[Any]] = []
        errors: ClassVar[list[str]] = []

    def fake_discover(_row: Any, config: Any, **kwargs: Any) -> Result:
        configs.append(config)
        seen.append(kwargs)
        return Result()

    monkeypatch.setattr(brute_discover, "discover_historical_articles", fake_discover)
    out = tmp_path / "out"
    assert (
        brute_discover.main(
            ["--from", "2026-10-01", "--to", "2026-10-02", "--execute", "--out", str(out)]
        )
        == 0
    )
    assert seen and seen[0]["start"] == date(2026, 10, 1)
    # The approved route (and its URL) is reused instead of minting a CLI route.
    assert [route.route_id for route in configs[0].routes] == ["route-reuters-ukraine-brute"]
    assert configs[0].routes[0].discovery_url == _TEMPLATE
    assert (out / "discovery-reuters-2026-10-01-2026-10-02.json").is_file()
    assert "pages_fetched" in capsys.readouterr().out


def test_brute_discover_rejects_source_without_approved_brute_route(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    from media_quotes.source_configs import load_source_config

    settings = Settings(_env_file=None)
    monkeypatch.setattr(brute_discover, "get_settings", lambda: settings)

    config = load_source_config("reuters", settings.sources_dir)
    unapproved = config.model_copy(
        update={"routes": [route.model_copy(update={"approved": False}) for route in config.routes]}
    )
    monkeypatch.setattr(brute_discover, "load_source_config", lambda *a, **k: unapproved)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("unapproved brute route must not reach discovery")

    monkeypatch.setattr(brute_discover, "discover_historical_articles", forbidden)

    with pytest.raises(SystemExit) as exc:
        brute_discover.main(["--from", "2026-10-01", "--to", "2026-10-02", "--execute"])
    assert exc.value.code == 2
    assert "no approved brute route" in capsys.readouterr().err


def test_brute_discover_execute_rejects_wrong_topic(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    monkeypatch.setattr(brute_discover, "get_settings", lambda: Settings(_env_file=None))
    with pytest.raises(SystemExit) as exc:
        brute_discover.main(
            [
                "--from",
                "2026-10-01",
                "--to",
                "2026-10-02",
                "--execute",
                "--topic",
                "not-a-topic",
            ]
        )
    assert exc.value.code == 2
    assert "no approved brute route for topic 'not-a-topic'" in capsys.readouterr().err


def test_brute_discover_execute_rejects_wrong_url_template(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    monkeypatch.setattr(brute_discover, "get_settings", lambda: Settings(_env_file=None))

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("mismatched template must not reach discovery")

    monkeypatch.setattr(brute_discover, "discover_historical_articles", forbidden)
    with pytest.raises(SystemExit) as exc:
        brute_discover.main(
            [
                "--from",
                "2026-10-01",
                "--to",
                "2026-10-02",
                "--execute",
                "--url-template",
                "https://www.reuters.com/sitemap/other/{ym}/{dd}/{part}/",
            ]
        )
    assert exc.value.code == 2
    assert "exactly match" in capsys.readouterr().err


def test_brute_discover_execute_rejects_missing_topic_pack(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.diagnostics import brute_discover

    monkeypatch.setattr(brute_discover, "get_settings", lambda: Settings(_env_file=None))

    def missing_pack(*_args: Any, **_kwargs: Any) -> Any:
        raise FileNotFoundError("topic pack missing")

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("missing topic pack must not reach discovery")

    monkeypatch.setattr(brute_discover, "load_topic_pack", missing_pack)
    monkeypatch.setattr(brute_discover, "discover_historical_articles", forbidden)
    with pytest.raises(SystemExit) as exc:
        brute_discover.main(["--from", "2026-10-01", "--to", "2026-10-02", "--execute"])
    assert exc.value.code == 2
    assert "topic pack missing" in capsys.readouterr().err
