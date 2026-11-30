"""E2 — dashboard coverage and review data come from the latest canonical audit report."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from conftest import settings_for
from media_quotes.dashboard import (
    _latest_audit,
    _mode_description,
    browse_quotes,
    coverage_by_day_matrix,
    coverage_heatmap_option,
    daily_source_coverage,
    latest_digests,
    run_scopes,
)


def test_mode_description_follows_selected_audit_provenance(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, persist_to_postgres=False)

    assert (
        _mode_description({"provenance": "live_feed", "source_mode": "live"}, settings)
        == "live_feed (live)"
    )
    assert _mode_description({"provenance": "fixture"}, settings) == (
        "synthetic fixture replay (no live evidence)"
    )


def write_audit(
    audit_dir: Path, payload: dict[str, object], day: str = "audit-2026-11-19.json"
) -> None:
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / day).write_text(json.dumps(payload), encoding="utf-8")


def test_latest_audit_selects_newest_report(tmp_path: Path) -> None:
    assert _latest_audit(tmp_path) == {}
    write_audit(
        tmp_path,
        {
            "provenance": "live_feed",
            "coverage": [{"source_id": "reuters", "status": "blocked"}],
            "review_queue": [{"quote_id": "Q"}],
        },
        day="audit-2026-11-18.json",
    )
    write_audit(
        tmp_path,
        {
            "provenance": "live_feed",
            "coverage": [{"source_id": "bbc", "status": "blocked"}],
            "review_queue": [{"quote_id": "Q2", "state": "pending"}],
        },
        day="audit-2026-11-19.json",
    )
    latest = _latest_audit(tmp_path)
    assert latest["coverage"] == [{"source_id": "bbc", "status": "blocked"}]
    assert latest["review_queue"] == [{"quote_id": "Q2", "state": "pending"}]


def test_latest_audit_prefers_live_run_over_archive_copy_of_same_day(tmp_path: Path) -> None:
    write_audit(
        tmp_path,
        {
            "provenance": "live_feed",
            "report_date": "2026-11-26",
            "source_mode": "archive",
            "coverage": [{"source_id": "bbc", "quotes": 34}],
        },
        day="audit-2026-11-26.json",
    )
    write_audit(
        tmp_path,
        {
            "provenance": "live_feed",
            "report_date": "2026-11-26",
            "source_mode": "live",
            "coverage": [
                {"source_id": "bbc", "quotes": 33},
                {"source_id": "guardian", "quotes": 27},
            ],
        },
        day="run-abc123.json",
    )
    assert len(_latest_audit(tmp_path)["coverage"]) == 2


def test_audit_report_includes_review_queue_key(tmp_path: Path) -> None:
    from media_quotes.cli.audit import _audit_report
    from media_quotes.cli.common import _parse_report_date
    from media_quotes.config import Settings

    settings = Settings(_env_file=None)
    report = _audit_report(
        settings,
        report_date=_parse_report_date(None, settings),
        run_id="r",
        records=[],
        coverage=[],
        gaps=[],
        events=[],
        rejected=0,
    )
    assert report["review_queue"] == []


def test_live_audit_is_used_and_fixture_audit_is_ignored(tmp_path: Path) -> None:
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "provenance": "live_feed",
            "report_date": "2026-11-19",
            "coverage": [{"source_id": "bbc", "quotes": 9}],
        },
    )
    assert _latest_audit(tmp_path)["provenance"] == "live_feed"
    assert daily_source_coverage(tmp_path) == [
        {"date": "2026-11-19", "source_id": "bbc", "quotes": 9}
    ]

    # Topic isolation still holds on the live tree.
    assert _latest_audit(tmp_path, topic_id="ai-policy") == {}


def test_canonical_audit_tree_skips_legacy_payloads(tmp_path: Path) -> None:
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": "2026-11-18",
            "coverage": [{"source_id": "legacy-no-provenance", "quotes": 1}],
        },
        day="audit-2026-11-18.json",
    )
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": "2026-11-19",
            "provenance": "fixture",
            "coverage": [{"source_id": "legacy-fixture", "quotes": 2}],
        },
        day="audit-2026-11-19.json",
    )
    assert _latest_audit(tmp_path) == {}
    assert daily_source_coverage(tmp_path) == []

    # Fixture trees are no longer shown in the dashboard.
    write_audit(
        tmp_path / "fixtures",
        {
            "topic_id": "ukraine-war",
            "report_date": "2026-11-17",
            "coverage": [{"source_id": "fixture-source", "quotes": 3}],
        },
        day="audit-2026-11-17.json",
    )
    assert _latest_audit(tmp_path) == {}
    assert daily_source_coverage(tmp_path) == []


def test_scoped_runs_are_not_mistaken_for_canonical_audits(tmp_path: Path) -> None:
    write_audit(
        tmp_path / "runs" / "archive",
        {
            "topic_id": "ukraine-war",
            "report_date": "2026-11-20",
            "coverage": [{"source_id": "archive-news", "quotes": 7}],
        },
        day="audit-2026-11-20.json",
    )
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": "2026-11-19",
            "provenance": "live_feed",
            "coverage": [{"source_id": "reuters", "quotes": 2}],
        },
        day="audit-2026-11-19.json",
    )
    assert _latest_audit(tmp_path)["report_date"] == "2026-11-19"
    assert daily_source_coverage(tmp_path) == [
        {"date": "2026-11-19", "source_id": "reuters", "quotes": 2}
    ]


def test_daily_source_coverage_does_not_double_count(tmp_path: Path) -> None:
    for day, quotes in (("2026-11-18", 2), ("2026-11-19", 3)):
        write_audit(
            tmp_path,
            {
                "topic_id": "ukraine-war",
                "report_date": day,
                "provenance": "live_feed",
                "coverage": [{"source_id": "guardian", "quotes": quotes}],
            },
            day=f"audit-{day}.json",
        )
        write_audit(
            tmp_path / "fixtures",
            {
                "topic_id": "ukraine-war",
                "report_date": day,
                "coverage": [{"source_id": "guardian", "quotes": 100}],
            },
            day=f"audit-{day}.json",
        )

    records = daily_source_coverage(tmp_path)
    assert records == [
        {"date": "2026-11-18", "source_id": "guardian", "quotes": 2},
        {"date": "2026-11-19", "source_id": "guardian", "quotes": 3},
    ]
    matrix = coverage_by_day_matrix(records)
    assert matrix == [
        {
            "source_id": "guardian",
            "2026-11-19": 3,
            "2026-11-18": 2,
            "total_quotes": 5,
        }
    ]


def test_coverage_heatmap_maps_sources_days_and_counts() -> None:
    option = coverage_heatmap_option(
        [
            {"source_id": "bbc", "2026-11-19": 3, "2026-11-18": 2, "total_quotes": 5},
            {"source_id": "guardian", "2026-11-19": 1, "2026-11-18": 0, "total_quotes": 1},
        ]
    )
    assert option["xAxis"]["data"] == ["2026-11-19", "2026-11-18"]
    assert option["yAxis"]["data"] == ["bbc", "guardian"]
    assert option["series"][0]["data"] == [[0, 0, 3], [1, 0, 2], [0, 1, 1], [1, 1, 0]]
    assert option["visualMap"]["max"] == 3
    assert coverage_heatmap_option([])["series"][0]["data"] == []


def test_daily_source_coverage_skips_files_outside_recent_window(tmp_path: Path) -> None:
    today = date.today()
    old_day = (today - timedelta(days=90)).isoformat()
    fresh_day = today.isoformat()
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": old_day,
            "provenance": "live_feed",
            "coverage": [{"source_id": "stale-source", "quotes": 99}],
        },
        day=f"audit-{old_day}.json",
    )
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": fresh_day,
            "provenance": "live_feed",
            "coverage": [{"source_id": "fresh-source", "quotes": 3}],
        },
        day=f"audit-{fresh_day}.json",
    )

    assert daily_source_coverage(tmp_path) == [
        {"date": fresh_day, "source_id": "fresh-source", "quotes": 3}
    ]


def test_daily_source_coverage_fails_open_on_malformed_filename(tmp_path: Path) -> None:
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": "2020-01-01",
            "provenance": "live_feed",
            "coverage": [{"source_id": "handwritten", "quotes": 1}],
        },
        day="audit-handwritten.json",
    )
    assert daily_source_coverage(tmp_path) == [
        {"date": "2020-01-01", "source_id": "handwritten", "quotes": 1}
    ]


def test_daily_source_coverage_rejects_impossible_dated_filename(tmp_path: Path) -> None:
    write_audit(
        tmp_path,
        {
            "topic_id": "ukraine-war",
            "report_date": "2020-01-01",
            "provenance": "live_feed",
            "coverage": [{"source_id": "forged", "quotes": 1}],
        },
        day="audit-2026-99-99.json",
    )
    assert daily_source_coverage(tmp_path) == []


def test_run_scopes_expose_scoped_artifacts_without_touching_canonical(tmp_path: Path) -> None:
    audit_dir = tmp_path / "audit"
    export_dir = tmp_path / "quotes"
    digest_dir = tmp_path / "digests"
    scope = "live-t1"
    write_audit(
        audit_dir / "runs" / scope,
        {"provenance": "live_feed", "coverage": [{"source_id": "scoped", "quotes": 4}]},
    )
    write_audit(
        audit_dir,
        {"provenance": "live_feed", "coverage": [{"source_id": "canonical", "quotes": 1}]},
    )
    quote_path = export_dir / "runs" / scope / "quotes-2026-11-27.jsonl"
    quote_path.parent.mkdir(parents=True, exist_ok=True)
    quote_path.write_text(
        json.dumps(
            {
                "quote_id": "Q-SCOPED",
                "provenance": "live_feed",
                "topic_id": "ukraine-war",
                "quote_text_en": "scoped quote",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    digest_path = digest_dir / "runs" / scope / "2026-11-27.md"
    digest_path.parent.mkdir(parents=True, exist_ok=True)
    digest_path.write_text("scoped digest", encoding="utf-8")

    settings = SimpleNamespace(audit_dir=audit_dir, export_dir=export_dir, digest_dir=digest_dir)
    assert run_scopes(settings) == [scope]

    scoped_audit = audit_dir / "runs" / scope
    assert _latest_audit(scoped_audit)["coverage"][0]["source_id"] == "scoped"
    assert _latest_audit(audit_dir)["coverage"][0]["source_id"] == "canonical"
    assert [row["quote_id"] for row in browse_quotes(export_dir / "runs" / scope)] == ["Q-SCOPED"]
    assert browse_quotes(export_dir) == []
    assert latest_digests(digest_dir / "runs" / scope) == [("2026-11-27", "scoped digest")]
    assert latest_digests(digest_dir) == []
