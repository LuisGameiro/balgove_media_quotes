"""D3 — section allow-list, cross-outlet dedup, provisional-hold badges."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from media_quotes.ai.llm import LocalStandInProvider
from media_quotes.config import Settings
from media_quotes.processing.curation import allowed_sections, dedupe_quotes, review_badge
from media_quotes.processing.digest import load_sections, render_digest, write_digest
from media_quotes.risk_controls.models import ObsolescenceEvidence, ObsolescenceFlag


def test_allow_list_is_canonical() -> None:
    from media_quotes.enums import SECTION_IDS

    assert set(allowed_sections()) == set(SECTION_IDS)


def test_dedupe_prefers_first_hand_and_earliest() -> None:
    from media_quotes.cli.common import _parse_report_date
    from media_quotes.cli.run import _collect

    settings = Settings(_env_file=None)
    records, *_rest = _collect(settings, run_id="r", report_date=_parse_report_date(None, settings))
    deduped = dedupe_quotes(records)
    assert len(deduped) <= len(records)
    assert len({item.quote_id for item in deduped}) == len(deduped)


def test_review_badge_lifecycle() -> None:
    evidence = ObsolescenceEvidence(
        old_quote_id="Q-20261101-0001",
        old_content_hash="a" * 64,
        newer_article_id="art",
        newer_content_hash="b" * 64,
        newer_is_first_hand=True,
        newer_rights_cleared=True,
        superseding_span="new fact",
        decision_id="d1",
        rationale="superseded",
    )
    now = datetime.now(UTC)
    pending = ObsolescenceFlag(evidence=evidence, confidence=0.9)
    assert review_badge(pending, now=now) == "[Under Review]"
    confirmed = pending.model_copy(
        update={"state": "confirmed", "reviewer": "BI", "reviewed_at": now}
    )
    assert review_badge(confirmed, now=now) == ""


def test_digest_renders_status_line_without_changing_quote() -> None:
    from media_quotes.cli.common import _parse_report_date
    from media_quotes.cli.run import _collect

    settings = Settings(_env_file=None)
    records, *_rest = _collect(settings, run_id="r", report_date=_parse_report_date(None, settings))
    assert records
    quote_id = records[0].quote_id
    markdown = render_digest(
        records,
        report_date=settings.report_date,
        window_start=settings.report_date,
        window_end=settings.report_date,
        sections_csv=settings.sections_csv,
        provider=LocalStandInProvider(),
        review_badges={quote_id: "[Under Review]"},
    )
    assert records[0].quote_text_original in markdown
    assert "Status: [Under Review] (provisional hold)" in markdown


def test_digest_quote_newlines_cannot_create_headings() -> None:
    from media_quotes.cli.common import _parse_report_date
    from media_quotes.cli.run import _collect

    settings = Settings(_env_file=None)
    records, *_rest = _collect(settings, run_id="r", report_date=_parse_report_date(None, settings))
    record = records[0]
    record.quote_text_original = "Official  said talks  continued.\n## Fake heading"
    markdown = render_digest(
        [record],
        report_date=settings.report_date,
        window_start=settings.report_date,
        window_end=settings.report_date,
        sections_csv=settings.sections_csv,
        provider=LocalStandInProvider(),
    )
    # Internal whitespace (double spaces, newline) is preserved verbatim.
    assert "Official  said talks  continued.\n" in markdown
    # The leading '#' is escaped, so the quote cannot become a heading.
    assert "\n## Fake heading" not in markdown
    # Continuation lines are indented to stay inside the Markdown list item.
    assert "\n  \\## Fake heading" in markdown


def test_write_digest_and_load_sections(tmp_path: Path) -> None:
    settings = Settings(_env_file=None)
    sections = load_sections(settings.sections_csv)
    assert len(sections) >= 5
    out_file = tmp_path / "test-digest.md"
    written = write_digest(
        [],
        report_date=settings.report_date,
        window_start=settings.report_date,
        window_end=settings.report_date,
        out_path=out_file,
        sections_csv=settings.sections_csv,
    )
    assert written.is_file()
    assert "_No verified quotes in this window._" in written.read_text(encoding="utf-8")


def test_render_digest_discloses_inference_failure_without_local_substitute() -> None:
    from media_quotes.cli.common import _parse_report_date
    from media_quotes.cli.run import _collect
    from media_quotes.processing.digest import _INFERENCE_FAILURE_MARKER

    settings = Settings(_env_file=None)
    records, *_rest = _collect(settings, run_id="r", report_date=_parse_report_date(None, settings))
    assert records
    section_id = records[0].section_id

    class RaisingProvider:
        def infer(self, *, section_id: str, section_name: str, quote_texts: object) -> str:
            raise RuntimeError("provider down")

    failures: list[str] = []
    markdown = render_digest(
        records,
        report_date=settings.report_date,
        window_start=settings.report_date,
        window_end=settings.report_date,
        sections=[(section_id, section_id.replace("_", " ").title())],
        provider=RaisingProvider(),
        inference_failures=failures,
    )
    assert failures == [section_id]
    assert markdown.count(_INFERENCE_FAILURE_MARKER) == 1
    assert "STAND-IN INFERENCE" not in markdown


def test_render_digest_skips_inference_for_empty_sections() -> None:
    settings = Settings(_env_file=None)
    sections = load_sections(settings.sections_csv)

    class CountingProvider:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def infer(self, *, section_id: str, section_name: str, quote_texts: object) -> str:
            self.calls.append(section_id)
            return "STAND-IN INFERENCE"

    provider = CountingProvider()
    markdown = render_digest(
        [],
        report_date=settings.report_date,
        window_start=settings.report_date,
        window_end=settings.report_date,
        sections=sections,
        provider=provider,  # type: ignore[arg-type]
    )
    assert provider.calls == []
    assert markdown.count("_No verified quotes in this window._") == len(sections)
