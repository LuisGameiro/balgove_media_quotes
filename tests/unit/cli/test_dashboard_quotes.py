"""Read-only quote browser loading, filtering and widget behavior."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import media_quotes.dashboard as dashboard
from media_quotes.dashboard import (
    browse_all_quotes,
    browse_quotes,
    collected_articles,
    coverage_from_quotes,
    filter_quotes,
    latest_digests,
    latest_quotes,
)


def _row(
    quote_id: str, *, topic_id: str = "ukraine-war", obsolete: bool = False
) -> dict[str, object]:
    return {
        "quote_id": quote_id,
        "provenance": "live_feed",
        "topic_id": topic_id,
        "publication_date": "2026-11-19",
        "source_id": "guardian",
        "source_name": "Guardian",
        "section_id": "war_intensity",
        "is_obsolete": obsolete,
        "speaker": "Jane Speaker",
        "quote_text_original": "Talks have been paused.",
        "quote_text_en": "",
        "article_name": "Ukraine briefing",
        "article_author": "Jane Reporter",
        "article_url": f"https://example.invalid/{quote_id}",
    }


def test_browse_quotes_is_topic_scoped_deduplicated_and_bounded(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    rows = [
        _row("Q-20261119-0001"),
        _row("Q-20261119-0001"),
        _row("Q-20261119-0002", topic_id="ai-policy"),
    ]
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\nnot-json\n[]\n",
        encoding="utf-8",
    )
    topic_dir = export_dir / "ai-policy"
    topic_dir.mkdir()
    (topic_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-20261119-0003", topic_id="ai-policy")) + "\n",
        encoding="utf-8",
    )

    assert [row["quote_id"] for row in browse_quotes(export_dir, topic_id="ukraine-war")] == [
        "Q-20261119-0001"
    ]
    assert [row["quote_id"] for row in browse_quotes(export_dir, topic_id="ai-policy")] == [
        "Q-20261119-0003"
    ]
    assert browse_quotes(export_dir, topic_id="missing") == []
    assert browse_quotes(export_dir, topic_id="ukraine-war", limit=0) == []


def test_browse_quotes_caps_the_default_view_at_500(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    rows = [_row(f"Q-{index:04d}") for index in range(501)]
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )
    assert len(browse_quotes(export_dir)) == 500
    assert len(browse_quotes(export_dir, limit=10)) == 10
    assert len(browse_quotes(export_dir, limit=None)) == 501


def test_browse_all_quotes_combines_runs_deduplicated_and_sorted(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    scoped = export_dir / "runs" / "live-t2"
    scoped.mkdir(parents=True)
    old = _row("Q-OLD")
    new = _row("Q-NEW")
    new["publication_date"] = "2026-11-20"
    scoped_row = _row("Q-SCOPED")
    scoped_row["publication_date"] = "2026-11-21"
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "\n".join(json.dumps(row) for row in (old, new)) + "\n", encoding="utf-8"
    )
    (scoped / "quotes-2026-11-19.jsonl").write_text(
        "\n".join(json.dumps(row) for row in (new, scoped_row)) + "\n", encoding="utf-8"
    )

    rows = browse_all_quotes(export_dir, topic_id="ukraine-war")
    assert [row["quote_id"] for row in rows] == ["Q-SCOPED", "Q-NEW", "Q-OLD"]
    assert {row["quote_id"]: row["run"] for row in rows} == {
        "Q-SCOPED": "live-t2",
        "Q-NEW": "canonical",
        "Q-OLD": "canonical",
    }
    assert sorted(row["quote_id"] for row in browse_quotes(export_dir)) == [
        "Q-NEW",
        "Q-OLD",
    ]


def test_browse_all_quotes_dedupes_by_business_key_and_keeps_canonical(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    scoped = export_dir / "runs" / "live-t2"
    scoped.mkdir(parents=True)
    canonical = _row("Q-CANON")
    scoped_copy = {**canonical, "quote_id": "Q-COPY", "publication_date": "2026-11-21"}
    scoped_row = _row("Q-SCOPED")
    scoped_row["publication_date"] = "2026-11-22"
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(canonical) + "\n", encoding="utf-8"
    )
    (scoped / "quotes-2026-11-19.jsonl").write_text(
        "\n".join(json.dumps(row) for row in (scoped_copy, scoped_row)) + "\n",
        encoding="utf-8",
    )

    rows = browse_all_quotes(export_dir, topic_id="ukraine-war")
    assert [row["quote_id"] for row in rows] == ["Q-SCOPED", "Q-CANON"]
    assert {row["quote_id"]: row["run"] for row in rows} == {
        "Q-SCOPED": "live-t2",
        "Q-CANON": "canonical",
    }


def test_browse_all_quotes_skips_fixture_provenance(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    scoped = export_dir / "runs" / "live-t2"
    scoped.mkdir(parents=True)
    fixture = {**_row("Q-FIXTURE"), "provenance": "fixture"}
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(fixture) + "\n", encoding="utf-8"
    )
    (scoped / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-LIVE")) + "\n", encoding="utf-8"
    )
    assert [row["quote_id"] for row in browse_all_quotes(export_dir)] == ["Q-LIVE"]


def test_coverage_from_quotes_counts_sources_and_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FixedDate(date):
        @classmethod
        def today(cls) -> FixedDate:
            return cls(2026, 11, 28)

    monkeypatch.setattr(dashboard, "date", FixedDate)
    rows = [
        {**_row("Q-1"), "source_id": "bbc", "publication_date": "2026-11-27"},
        {**_row("Q-2"), "source_id": "bbc", "publication_date": "2026-11-27"},
        {**_row("Q-3"), "source_id": "reuters", "publication_date": "2026-11-28"},
        {**_row("Q-4"), "source_id": "tass", "publication_date": "2020-01-01"},
    ]
    assert coverage_from_quotes(rows, days=2) == [
        {"date": "2026-11-28", "source_id": "reuters", "quotes": 1},
        {"date": "2026-11-27", "source_id": "bbc", "quotes": 2},
    ]


def test_collected_articles_dedup_sorts_and_skips_bad_meta(tmp_path: Path) -> None:
    blobs = tmp_path / "blobs"
    (blobs / "bbc").mkdir(parents=True)
    (blobs / "bbc" / "a.meta").write_text(
        json.dumps(
            {"source_id": "bbc", "title": "Old", "published": "2026-11-19", "url": "https://x/a"}
        ),
        encoding="utf-8",
    )
    (blobs / "bbc" / "b.meta").write_text(
        json.dumps(
            {"source_id": "bbc", "title": "New", "published": "2026-11-20", "url": "https://x/a"}
        ),
        encoding="utf-8",
    )
    (blobs / "bbc" / "bad.meta").write_text("not json", encoding="utf-8")
    proof = tmp_path / "proof" / "raw" / "tass"
    proof.mkdir(parents=True)
    (proof / "c.meta").write_text(
        json.dumps(
            {"source_id": "tass", "title": "Proof", "published": "2026-11-21", "url": "https://x/c"}
        ),
        encoding="utf-8",
    )

    assert [
        (row["published"], row["source_id"], row["run"]) for row in collected_articles(blobs)
    ] == [("2026-11-21", "tass", "proof"), ("2026-11-19", "bbc", "raw")]


def test_dashboard_readers_ignore_fixture_artifacts(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    fixture_dir = export_dir / "fixtures"
    fixture_dir.mkdir(parents=True)
    (fixture_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-20261119-0001")) + "\n", encoding="utf-8"
    )
    assert browse_quotes(export_dir) == []

    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-20261119-0002")) + "\n", encoding="utf-8"
    )
    assert [row["quote_id"] for row in browse_quotes(export_dir)] == ["Q-20261119-0002"]

    digest_dir = tmp_path / "digests"
    (digest_dir / "fixtures").mkdir(parents=True)
    (digest_dir / "fixtures" / "2026-11-19.md").write_text("fixture", encoding="utf-8")
    assert latest_digests(digest_dir) == []
    (digest_dir / "2026-11-19.md").write_text("live", encoding="utf-8")
    assert latest_digests(digest_dir) == [("2026-11-19", "live")]


def test_scoped_run_artifacts_are_not_browsed_as_canonical(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    scoped_export = export_dir / "runs" / "live-t2"
    scoped_export.mkdir(parents=True)
    (scoped_export / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-SCOPED")) + "\n", encoding="utf-8"
    )
    assert browse_quotes(export_dir) == []

    digest_dir = tmp_path / "digests"
    scoped_digest = digest_dir / "runs" / "archive"
    scoped_digest.mkdir(parents=True)
    (scoped_digest / "2026-11-19.md").write_text("scoped", encoding="utf-8")
    assert latest_digests(digest_dir) == []


def test_filter_quotes_matches_text_source_section_and_obsolete_state() -> None:
    rows = [
        _row("Q-20261119-0001"),
        _row("Q-20261119-0002", obsolete=True),
        {**_row("Q-20261119-0003"), "source_id": "reuters", "section_id": "other"},
    ]
    rows[1]["quote_text_original"] = "The earlier position has changed."

    assert len(filter_quotes(rows)) == 2
    assert [row["quote_id"] for row in filter_quotes(rows, text="earlier")] == []
    assert [
        row["quote_id"] for row in filter_quotes(rows, text="earlier", include_obsolete=True)
    ] == ["Q-20261119-0002"]
    assert [row["quote_id"] for row in filter_quotes(rows, source_id="reut")] == ["Q-20261119-0003"]
    assert [row["quote_id"] for row in filter_quotes(rows, section_id="war")] == ["Q-20261119-0001"]


def test_filter_quotes_supports_source_speaker_and_date_range() -> None:
    rows = [
        _row("Q1"),
        {
            **_row("Q2"),
            "source_id": "reuters",
            "source_name": "Reuters",
            "speaker": "John Doe",
            "publication_date": "2026-11-20",
        },
        {**_row("Q3"), "publication_date": "2026-11-25"},
    ]
    assert [row["quote_id"] for row in filter_quotes(rows, source_ids=("reuters",))] == ["Q2"]
    assert [row["quote_id"] for row in filter_quotes(rows, speakers=("john doe",))] == ["Q2"]
    assert [
        row["quote_id"]
        for row in filter_quotes(rows, date_start="2026-11-20", date_end="2026-11-22")
    ] == ["Q2"]
    assert [row["quote_id"] for row in filter_quotes(rows, date_start="2026-11-20")] == ["Q2", "Q3"]


def test_quotes_tab_filters_rendered_table(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    rows = [_row("Q-20261119-0001"), _row("Q-20261119-0002", obsolete=True)]
    rows[1]["quote_text_original"] = "The earlier position has changed."
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    script = (
        "from pathlib import Path\n"
        "import media_quotes.dashboard as dashboard\n"
        f"dashboard._render_quotes(Path({str(export_dir)!r}), 'ukraine-war')\n"
    )

    app = AppTest.from_string(script).run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 1

    app.text_input(key="qb_text").set_value("earlier").run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 0

    app.checkbox(key="qb_obsolete").check().run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 1
    assert app.dataframe[0].value.iloc[0]["quote_id"] == "Q-20261119-0002"


def test_quotes_tab_source_speaker_and_date_widgets(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    rows = [
        _row("Q1"),
        {
            **_row("Q2"),
            "source_id": "reuters",
            "source_name": "Reuters",
            "speaker": "John Doe",
            "publication_date": "2026-11-20",
        },
    ]
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    script = (
        "from pathlib import Path\n"
        "import media_quotes.dashboard as dashboard\n"
        f"dashboard._render_quotes(Path({str(export_dir)!r}), 'ukraine-war')\n"
    )

    app = AppTest.from_string(script).run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 2

    app.multiselect(key="qb_sources").set_value(["reuters"]).run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 1
    assert app.dataframe[0].value.iloc[0]["quote_id"] == "Q2"

    app.multiselect(key="qb_sources").set_value([]).run(timeout=15)
    app.multiselect(key="qb_speakers").set_value(["John Doe"]).run(timeout=15)
    assert not app.exception
    assert len(app.dataframe[0].value) == 1
    assert app.dataframe[0].value.iloc[0]["quote_id"] == "Q2"

    app.multiselect(key="qb_speakers").set_value([]).run(timeout=15)
    app.date_input(key="qb_dates").set_value([date(2026, 11, 19), date(2026, 11, 19)]).run(
        timeout=15
    )
    assert not app.exception
    assert len(app.dataframe[0].value) == 1
    assert app.dataframe[0].value.iloc[0]["quote_id"] == "Q1"


def test_browse_quotes_skips_legacy_rows_in_canonical_tree(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    live = _row("Q-LIVE")
    fixture = {**_row("Q-FIXTURE"), "provenance": "fixture"}
    legacy = {key: value for key, value in _row("Q-LEGACY").items() if key != "provenance"}
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in (legacy, fixture, live)), encoding="utf-8"
    )
    assert [row["quote_id"] for row in browse_quotes(export_dir)] == ["Q-LIVE"]


def test_browse_quotes_ignores_fixture_tree(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    fixture_dir = export_dir / "fixtures"
    fixture_dir.mkdir(parents=True)
    legacy = {key: value for key, value in _row("Q-LEGACY").items() if key != "provenance"}
    (fixture_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(legacy) + "\n", encoding="utf-8"
    )
    assert browse_quotes(export_dir) == []


def test_browse_quotes_leads_with_date_quote_and_speaker(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    (export_dir / "quotes-2026-11-19.jsonl").write_text(
        json.dumps(_row("Q-20261119-0001")) + "\n", encoding="utf-8"
    )
    assert list(browse_quotes(export_dir)[0])[:3] == [
        "publication_date",
        "quote_text_original",
        "speaker",
    ]


def test_latest_quotes_sorts_by_date_and_skips_obsolete() -> None:
    rows = [
        {**_row("Q-1"), "publication_date": "2026-11-18", "speaker": "Older"},
        {**_row("Q-2"), "publication_date": "2026-11-20", "speaker": "Newer"},
        {**_row("Q-3"), "publication_date": "2026-11-21", "is_obsolete": True},
    ]
    assert [row["speaker"] for row in latest_quotes(rows, 2)] == ["Newer", "Older"]


def test_overview_shows_five_newest_quotes(tmp_path: Path) -> None:
    export_dir = tmp_path / "quotes"
    export_dir.mkdir()
    rows = [
        {
            **_row(f"Q-202611{day}-0001"),
            "publication_date": f"2026-11-{day:02d}",
            "speaker": f"Speaker {day}",
        }
        for day in (11, 12, 13, 14, 15, 16)
    ]
    (export_dir / "quotes-2026-11-16.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    script = (
        "from pathlib import Path\n"
        "import media_quotes.dashboard as dashboard\n"
        f"export_dir = Path({str(export_dir)!r})\n"
        "quotes = dashboard.latest_quotes(dashboard.browse_quotes(export_dir))\n"
        "dashboard._render_overview({}, [], [], 0, 0, quotes)\n"
    )

    app = AppTest.from_string(script).run(timeout=15)
    texts = [str(element.value) for element in app.markdown]
    assert not app.exception
    assert sum("blue-badge[Speaker" in text for text in texts) == 5
    assert any("2026-11-16" in text for text in texts)
    assert any("Speaker 16" in text for text in texts)


def test_latest_digests_limit_none_loads_everything(tmp_path: Path) -> None:
    digest_dir = tmp_path / "digests"
    digest_dir.mkdir()
    for day in ("2026-11-18", "2026-11-19", "2026-11-20"):
        (digest_dir / f"{day}.md").write_text(f"digest {day}", encoding="utf-8")
    assert len(latest_digests(digest_dir, limit=None)) == 3


def test_latest_digests_skips_fixture_replay_in_canonical_tree(tmp_path: Path) -> None:
    digest_dir = tmp_path / "digests"
    digest_dir.mkdir()
    (digest_dir / "2026-11-19.md").write_text("# Digest\nOFFLINE FIXTURE REPLAY", encoding="utf-8")
    (digest_dir / "2026-11-20.md").write_text("live digest", encoding="utf-8")
    assert latest_digests(digest_dir) == [("2026-11-20", "live digest")]

    # No live digest means no digest in the dashboard, even if fixtures exist.
    (digest_dir / "2026-11-20.md").unlink()
    (digest_dir / "fixtures").mkdir()
    (digest_dir / "fixtures" / "2026-11-19.md").write_text(
        "OFFLINE FIXTURE REPLAY", encoding="utf-8"
    )
    assert latest_digests(digest_dir) == []
