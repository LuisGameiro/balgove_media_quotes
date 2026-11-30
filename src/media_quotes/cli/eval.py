"""Deterministic gold-set evaluation for offline fixture replay."""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, time
from typing import Any, cast
from uuid import NAMESPACE_URL, uuid5

from ..adapters import BlobCache, FixtureSource, SourceAdapter, build_adapter
from ..ai.metering import CallMeter, call_meter
from ..config import Settings
from ..enums import SECTION_IDS, AcquisitionProvenance
from ..exceptions import BudgetExceededError, ConfigError, SourceNotPermitted
from ..governance.evaluation import (
    AcceptanceThresholds,
    cohen_kappa,
    evaluate_metrics,
    obsolete_precision,
)
from ..governance.gold_set import load_gold_set, split_articles, split_for
from ..governance.relevance import evaluate_topic, load_topic_rules
from ..models import QuoteCandidate
from ..pipeline import detect_language, normalise_language_decision
from ..processing.verification import verify_quote
from ..risk_controls.obsolescence import obsoletion_allowed
from ..source_configs import load_source_configs
from ..text_utils import normalise_text, require_safe_id
from .common import (
    EXIT_FAILURE,
    EXIT_OK,
    _load_registry,
    _load_source_configs,
    _load_topic_pack,
    _window,
    _write_json,
    load_review_flags,
)
from .run import _gate_article, _select_topic_route, _topic_gate


def _ratio(numerator: int, denominator: int) -> float:  # pragma: no cover
    return round(numerator / denominator, 4) if denominator else 0.0


def _metadata_matches(metadata: Any, article: Any) -> bool:
    """Compare human-labelled title/date/byline with the extracted article metadata."""
    expected = {
        "title": str(getattr(article, "expected_title", "") or ""),
        "publication_date": str(getattr(article, "expected_publication_date", "") or ""),
        "byline": str(getattr(article, "expected_byline", "") or ""),
    }
    if not any(expected.values()):
        return True
    actual = metadata if isinstance(metadata, dict) else {}
    for key, label in expected.items():
        if not label:
            continue
        value = str(actual.get(key) or "")
        if key == "publication_date":
            if value[:10] != label[:10]:
                return False
        elif normalise_text(value).casefold() != normalise_text(label).casefold():
            return False
    return True


_BLOB_SCHEME = "blob://"


def _blob_ref_parts(ref: str) -> tuple[str, str, str]:
    """Split a ``blob://<source_id>/<sha256>[.ext]`` ref into source id, digest and suffix."""
    source_id, _, name = ref[len(_BLOB_SCHEME) :].partition("/")
    digest, dot, ext = name.partition(".")
    suffix = f".{ext}" if dot and ext else ".html"
    return source_id, digest, suffix


def evaluate_gold_set_report(
    settings: Settings,
    *,
    gold_set: str = "synthetic-v1",
    report_date: date | None = None,
    split: str | None = None,
    full: bool = False,
    judge_meter: CallMeter | None = None,
) -> dict[str, Any]:
    """Run deterministic gold-set evaluation and write the JSON report (shared by CLI & Dagster)."""
    require_safe_id(gold_set, "gold_set")
    effective_date = report_date or settings.report_date
    selected_split = (split or "all").strip().lower()
    if selected_split not in {"all", "train", "dev", "test"}:
        raise ValueError(f"invalid split: {split!r}; expected one of all, train, dev, test")

    path = settings.gold_set_dir / f"{gold_set}.json"
    if not path.is_file():
        raise FileNotFoundError(f"unknown gold set: {gold_set} (looked in {settings.gold_set_dir})")
    gold_data = load_gold_set(path)
    provenance: AcquisitionProvenance = gold_data.provenance
    is_fixture = provenance == "fixture"
    # Fixture labels carry their own publication dates: anchor verification to the gold set's
    # latest labelled date so a later --date cannot push every label outside the window.
    # Live/blob evaluation keeps the wall-clock report date.
    verification_date = effective_date
    if is_fixture:
        labelled_dates: list[date] = []
        for article in gold_data.articles:
            if not any(quote.human_label for quote in article.quotes):
                continue
            try:
                labelled_dates.append(date.fromisoformat(str(article.publication_date)[:10]))
            except ValueError:
                continue
        if labelled_dates:
            verification_date = max(labelled_dates)
    labelled_obsolete = set(gold_data.obsolete_quote_ids)
    confirmed_obsolete = [
        flag.evidence.old_quote_id
        for flag in load_review_flags(settings, provenance=provenance)
        if flag.state == "confirmed"
    ]
    if labelled_obsolete:
        held_out_precision = obsolete_precision(confirmed_obsolete, sorted(labelled_obsolete))
        obsolete_note = "held-out human labels"
    elif full:
        held_out_precision = 0.0
        obsolete_note = "full mode requires obsolete_quote_ids in the gold set"
    else:
        held_out_precision = 1.0
        obsolete_note = "synthetic stand-in: no obsolete labels in this gold set"
    full_blockers: list[str] = []
    if full:
        if is_fixture:
            full_blockers.append("full_requires_live_provenance")
        if not any(quote.human_label for article in gold_data.articles for quote in article.quotes):
            full_blockers.append("full_requires_human_quote_labels")
        if not labelled_obsolete:
            full_blockers.append("full_requires_obsolete_labels")
    consecutive_failures = 0
    if settings.persist_to_postgres:
        from ..db.repository import eval_recent_failures
        from ..pipeline import default_session_context

        with default_session_context(settings) as session:
            consecutive_failures = eval_recent_failures(session, gold_set)
    drift_guard_ok = obsoletion_allowed(
        obsolete_precision=held_out_precision, consecutive_failures=consecutive_failures
    )
    splits = split_articles(gold_data)
    rows = {row.source_id: row for row in _load_registry(settings)}
    source_configs = _load_source_configs(settings)
    # Retired configs are evaluation-only: approved historical labels stay measurable without
    # returning the source to active collection or route selection.
    retired_dir = settings.sources_dir.parent / "retired_sources"
    if retired_dir.is_dir():
        for config in load_source_configs(retired_dir):
            rows.setdefault(config.source_id, config.to_registry_row())
            source_configs.setdefault(config.source_id, config)
    active_pack = _load_topic_pack(settings)
    blob_cache = None if is_fixture else BlobCache(settings.blob_dir)
    window_start, _ = _window(verification_date, settings)
    now = datetime.combine(verification_date, time(12, 0), tzinfo=UTC)
    gate = _topic_gate(settings)
    rules = load_topic_rules(settings.topic_rules_path)
    judge: Any | None = None
    judge_pairs: list[tuple[str, str]] = []
    judge_items = 0
    judge_escalations = 0
    judge_call_failures = 0
    judge_model_snapshot = ""
    judge_prompt_version = str(settings.judge_prompt_version)
    judge_error = ""
    if full and not is_fixture:
        if str(settings.ai_judge_mode).strip().lower() == "off":
            judge_error = "judge disabled; calibration pending"
        else:
            try:
                from ..ai.judge import make_judge

                judge = make_judge(settings)
                judge_model_snapshot = str(settings.ai_judge_model_snapshot)
            except (ImportError, ValueError, KeyError, TypeError, ConfigError) as exc:
                judge_error = f"judge unavailable: {type(exc).__name__}: {exc}"
    labels = 0
    verified = 0
    spans_ok = 0
    metadata_ok = 0
    metadata_exact_checked = 0
    metadata_exact_ok = 0
    sections_ok = 0
    sections_checked = 0
    speaker_ok = 0
    speaker_checked = 0
    section_mismatch_controls = 0
    articles_ok = 0
    relevant_articles = 0
    non_relevant_articles = 0
    language_checked = 0
    language_attempted = 0
    expected_cells: set[tuple[str, str]] = set()
    covered_cells: set[tuple[str, str]] = set()
    topic_true_positive = 0
    topic_false_negative = 0
    topic_false_positive = 0
    topic_true_negative = 0
    topic_decisions: list[dict[str, Any]] = []

    for article in gold_data.articles:
        if (
            selected_split != "all"
            and split_for(article.article_ref, gold_data.version) != selected_split
        ):
            continue
        expected_relevant = bool(article.relevant)
        if expected_relevant:
            relevant_articles += 1
        else:
            non_relevant_articles += 1
        source_id = str(article.source_id or "")
        row = rows.get(source_id)
        ref = str(article.article_ref or "")
        adapter = None
        text = ""
        metadata: dict[str, Any] = {}
        if row is not None and ref.startswith(_BLOB_SCHEME) and blob_cache is not None:
            try:
                blob_source, digest, suffix = _blob_ref_parts(ref)
                sidecar = blob_cache.read_meta(blob_source, digest)
                # A blob only counts for this gold set if its ref names the same source as the
                # labelled article and its sidecar declares the same acquisition path;
                # a mismatch or missing provenance fails closed.
                if blob_source == source_id and str(sidecar.get("provenance") or "") == provenance:
                    raw = blob_cache.read(blob_source, digest, suffix=suffix)
                    adapter = build_adapter(
                        # Enable only this in-memory row; registry and live rights stay unchanged.
                        row.model_copy(update={"enabled": True}),
                        FixtureSource(settings.blob_dir),
                        replay=False,
                        extraction_fallback=settings.extraction_fallback,
                        topic_pack=active_pack,
                    )
                    source_url = str(sidecar.get("url") or "")
                    metadata = (
                        adapter.parse_metadata(
                            raw, source_url=source_url, allow_json_fixture=is_fixture
                        )
                        if source_url
                        else adapter.parse_metadata(raw, allow_json_fixture=is_fixture)
                    )
                    if not metadata.get("canonical_url") and sidecar.get("url"):
                        metadata["canonical_url"] = str(sidecar["url"])
                    text = str(metadata.get("article_text") or "")
            except (FileNotFoundError, ValueError, SourceNotPermitted):
                adapter = None
                text = ""
                metadata = {}
        elif row is not None and ref.startswith("fixture://") and is_fixture:
            adapter = build_adapter(
                row,
                FixtureSource(settings.fixtures_dir),
                replay=True,
                extraction_fallback=settings.extraction_fallback,
                topic_pack=active_pack,
            )
            try:
                raw = adapter.fetch(ref)
                metadata = adapter.parse_metadata(raw)
                text = str(metadata.get("article_text") or "")
            except (FileNotFoundError, ValueError):
                text = ""

        if any(
            (
                article.expected_title,
                article.expected_publication_date,
                article.expected_byline,
            )
        ):
            metadata_exact_checked += 1
            metadata_exact_ok += int(_metadata_matches(metadata, article))

        # Compare the extractor's own attribution with the gold speaker label. Fixture
        # spans are deliberately not used here: they would make this metric tautological.
        # Live metadata spans carry the same attribution/speaker normalisation used in production.
        spans: list[dict[str, Any]] = []
        if isinstance(adapter, SourceAdapter) and text:
            metadata_spans = metadata.get("quote_spans")
            spans = (
                cast(list[dict[str, Any]], metadata_spans)
                if not is_fixture and isinstance(metadata_spans, list)
                else adapter.extract_quotes(text)
            )
        extracted_speakers = {
            normalise_text(str(span.get("quote_text") or "")): normalise_text(
                str(span.get("speaker") or "")
            )
            for span in spans
        }

        # Topic decisions are recorded for relevant *and* non-relevant labelled articles.
        status = "accepted"
        outcome = None
        decision_fields: dict[str, Any] | None = None
        route = _select_topic_route(gate, source_id)
        gate_active = gate is not None and route is not None
        if adapter is not None and text and gate_active:
            outcome = _gate_article(
                settings,
                gate,
                source_id=source_id,
                metadata=metadata,
                text=text,
                canonical_url=str(metadata.get("canonical_url") or ""),
                title=str(metadata.get("title") or ref),
                ref=ref,
            )
            if outcome is not None:
                status = outcome.assessment.status
        elif adapter is None and gate_active:
            status = "rejected"
        elif adapter is not None and text and not gate_active and rules:
            # Non-relevant fixtures must still be judged against the rule, but without the
            # synthetic publisher tag used for approved topic-routed fixtures.
            rule = next(iter(rules.values()))
            direct = evaluate_topic(
                rule,
                {
                    "article_text": text,
                    "title": str(metadata.get("title") or ref),
                    "canonical_url": str(metadata.get("canonical_url") or ""),
                    "tags": [],
                },
            )
            status = direct.status
            decision_fields = {
                "article_ref": ref,
                "source_id": source_id,
                "expected_relevant": expected_relevant,
                "topic_status": status,
                "rule_id": direct.rule_id,
                "rule_version": direct.rule_version,
                "score": direct.score,
                "matched_terms": list(direct.matched_terms),
                "reasons": list(direct.reasons),
            }

        predicted_relevant = status == "accepted"
        if expected_relevant and predicted_relevant:
            topic_true_positive += 1
        elif expected_relevant:
            topic_false_negative += 1
        elif predicted_relevant:
            topic_false_positive += 1
        else:
            topic_true_negative += 1
        if decision_fields is None:
            decision_fields = {
                "article_ref": ref,
                "source_id": source_id,
                "expected_relevant": expected_relevant,
                "topic_status": status,
                "rule_id": "",
                "rule_version": "",
                "score": 0.0,
                "matched_terms": [],
                "reasons": [],
            }
        if outcome is not None:
            decision_fields.update(
                {
                    "rule_id": outcome.assessment.rule_id,
                    "rule_version": outcome.assessment.rule_version,
                    "score": outcome.assessment.score,
                    "matched_terms": list(outcome.assessment.matched_terms),
                    "reasons": list(outcome.assessment.reasons),
                }
            )
        topic_decisions.append(decision_fields)

        if judge is not None and text and adapter is not None:
            judge_items += 1
            judged_verdict = "escalate"
            try:
                with call_meter(judge_meter):
                    decision = judge.decide(
                        task="topic_relevance",
                        context={
                            "question": (
                                "Does the Russia-Ukraine war constitute a major subject of the "
                                "article, even if it also covers diplomacy, domestic policy or "
                                "security? Return confirm if the war is a major theme, reject if "
                                "it is only incidental, and escalate if unclear. Return confidence "
                                "as a number between 0 and 1."
                            ),
                            "topic_id": str(settings.active_topic),
                            "article": {
                                "article_text": text,
                                "title": str(metadata.get("title") or ref),
                                "canonical_url": str(metadata.get("canonical_url") or ""),
                                "tags": [],
                                "article_ref": ref,
                                "language": str(metadata.get("language") or ""),
                            },
                        },
                    )
                raw_verdict = str(getattr(decision, "verdict", "")).strip().lower()
                if raw_verdict in {"confirm", "confirmed"}:
                    judged_verdict = "confirm"
                elif raw_verdict in {"reject", "rejected"}:
                    judged_verdict = "reject"
            except BudgetExceededError:
                raise
            except Exception as exc:  # calibration must fail closed, not invent agreement
                judge_call_failures += 1
                judge_error = f"judge call failed: {type(exc).__name__}: {exc}"
            if judged_verdict == "escalate":
                judge_escalations += 1
            judge_pairs.append(("confirm" if expected_relevant else "reject", judged_verdict))

        # Quote-level verification is only meaningful for relevant articles.
        if not expected_relevant or not text or adapter is None or row is None:
            continue
        article_verified = 0
        by_text = {
            normalise_text(str(span.get("quote_text") or "")): span
            for span in metadata.get("quote_spans", [])
        }
        for label in article.quotes:
            quote_text = str(label.quote_text or "")
            position = text.find(quote_text)
            if not label.human_label or position < 0:
                continue
            labels += 1
            expected_speaker = normalise_text(str(label.speaker or ""))
            if expected_speaker:
                speaker_checked += 1
                actual_speaker = extracted_speakers.get(normalise_text(quote_text), "")
                speaker_ok += int(actual_speaker.casefold() == expected_speaker.casefold())
            cell = (source_id, str(label.section_id))
            expected_cells.add(cell)
            span = by_text.get(normalise_text(quote_text), {})
            candidate = QuoteCandidate(
                quote_text=quote_text,
                article_id=uuid5(NAMESPACE_URL, ref),
                char_start=position,
                char_end=position + len(quote_text),
                speaker=span.get("speaker"),
                speaker_surface=span.get("speaker_surface") or span.get("speaker"),
                attribution_span=span.get("attribution_span"),
            )
            policy_flags = dict(adapter.policy_flags())
            source_config = source_configs.get(source_id)
            policy_flags["original_reporting_flag"] = (
                source_config.original_reporting_flag if source_config else "first-hand"
            )
            result = verify_quote(
                candidate,
                text,
                row,
                policy_flags,
                metadata=metadata,
                window_start=window_start,
                window_end=verification_date,
                now=now,
            )
            if result.status != "verified":
                continue
            verified += 1
            article_verified += 1
            spans_ok += int(result.checks.get("span_match", False))
            metadata_ok += int(result.checks.get("metadata_non_empty", False))
            expected_section = str(label.section_id)
            actual_section = str(span.get("section_id") or "")
            fixture_section = next(
                (section for section in SECTION_IDS if f"-topic-{section}.html" in ref), ""
            )
            is_control = bool(fixture_section and fixture_section != expected_section)
            if is_control:
                section_mismatch_controls += 1
            else:
                sections_checked += 1
                sections_ok += int(actual_section == expected_section)
            covered_cells.add(cell)
            try:
                language = normalise_language_decision(detect_language(quote_text))
                language_attempted += 1
            except (ImportError, ValueError, TypeError):
                language = None
            # Source language is only a hint; mixed-language quotes are
            # expected. A detected, non-unknown code is the measurable success signal.
            if language is not None and language.language and language.language != "und":
                language_checked += 1
        if article_verified:
            articles_ok += 1

    if is_fixture:
        measured_kappa = 1.0
        judge_note = "deterministic stand-in: all synthetic labels agree; no judge model called"
    elif judge is None:
        measured_kappa = 0.0
        judge_note = judge_error or "judge calibration pending"
    else:
        measured_kappa = cohen_kappa(judge_pairs)
        judge_note = (
            f"measured on {judge_items} human-labelled articles; escalations={judge_escalations}"
        )

    negatives = gold_data.negative_candidates
    false_quotes = 0
    negatives_evaluated = 0
    negative_row = next(iter(rows.values()), None)
    negative_flags = dict(negative_row.policy_flags) if negative_row else {}
    for negative in negatives:
        quote_text = str(negative.quote_text or "")
        if len(normalise_text(quote_text)) < 20 or negative_row is None:
            continue
        candidate = QuoteCandidate(
            quote_text=quote_text,
            article_id=uuid5(NAMESPACE_URL, quote_text),
            char_start=0,
            char_end=len(quote_text),
        )
        # The junk gate rejects these before publish; a false quote is any one that
        # would nevertheless pass verification.
        negatives_evaluated += 1
        result = verify_quote(
            candidate,
            quote_text,
            negative_row,
            negative_flags,
            window_start=window_start,
            window_end=verification_date,
            now=now,
        )
        if result.status == "verified":
            false_quotes += 1

    # Legacy gold sets contain only relevant articles; they cannot measure false positives.
    topic_evaluated = non_relevant_articles > 0
    if not negatives:
        false_quote_rate = 0.0
    elif not negatives_evaluated:
        false_quote_rate = 1.0
    else:
        false_quote_rate = _ratio(false_quotes, negatives_evaluated)
    metrics: dict[str, Any] = {
        "gold_set_version": gold_set,
        "provenance": provenance,
        "source_mode": "fixtures" if is_fixture else "blobs",
        "report_date": effective_date.isoformat(),
        "evaluated_split": selected_split,
        "splits": {k: len(v) for k, v in splits.items()},
        "article_recall": _ratio(articles_ok, relevant_articles),
        "quote_recall": _ratio(verified, labels),
        "span_exact_match": _ratio(spans_ok, labels),
        "metadata_accuracy": (
            _ratio(metadata_exact_ok, metadata_exact_checked)
            if metadata_exact_checked
            else _ratio(metadata_ok, labels)
        ),
        "metadata_exact_checked": metadata_exact_checked,
        "metadata_exact_ok": metadata_exact_ok,
        "section_accuracy": _ratio(sections_ok, sections_checked),
        "speaker_accuracy": _ratio(speaker_ok, speaker_checked),
        "section_mismatch_controls": section_mismatch_controls,
        "false_quote_rate": false_quote_rate,
        "obsolete_precision": held_out_precision,
        "obsolete_eval_note": obsolete_note,
        "consecutive_failures": consecutive_failures,
        "obsoletion_allowed": drift_guard_ok,
        "judge_kappa": measured_kappa,
        "judge_note": judge_note,
        "judge_model_snapshot": judge_model_snapshot,
        "judge_prompt_version": judge_prompt_version,
        "judge_calibration_items": judge_items,
        "judge_escalations": judge_escalations,
        "judge_call_failures": judge_call_failures,
        "relevant_articles": relevant_articles,
        "non_relevant_articles": non_relevant_articles,
        "topic_true_positive": topic_true_positive,
        "topic_false_negative": topic_false_negative,
        "topic_false_positive": topic_false_positive,
        "topic_true_negative": topic_true_negative,
        "topic_decisions": topic_decisions,
        "topic_evaluated": topic_evaluated,
        "topic_recall": (
            _ratio(topic_true_positive, topic_true_positive + topic_false_negative)
            if topic_evaluated
            else 1.0
        ),
        "topic_precision": (
            _ratio(topic_true_positive, topic_true_positive + topic_false_positive)
            if topic_evaluated
            else 1.0
        ),
        "topic_false_positive_rate": (
            _ratio(topic_false_positive, topic_false_positive + topic_true_negative)
            if topic_evaluated
            else 0.0
        ),
        "language_accuracy": (
            _ratio(language_checked, language_attempted) if language_attempted else 0.0
        ),
        "category_coverage": (
            _ratio(len(covered_cells), len(expected_cells)) if expected_cells else 1.0
        ),
    }
    metrics = evaluate_metrics(metrics, AcceptanceThresholds())
    if judge_call_failures:
        full_blockers.append("judge_call_failures")
    if full_blockers:
        metrics["failed_checks"] = sorted([*metrics["failed_checks"], *full_blockers])
        metrics["pass"] = False
    suffix = "" if selected_split == "all" else f"-{selected_split}"
    _write_json(settings.audit_dir / f"eval-{gold_set}{suffix}.json", metrics)
    if suffix:
        # Checks read the canonical path; keep it in sync with split-specific runs.
        _write_json(settings.audit_dir / f"eval-{gold_set}.json", metrics)
    if settings.persist_to_postgres:
        from ..db.repository import record_eval_run, sync_gold_set_labels
        from ..pipeline import default_session_context

        with default_session_context(settings) as session:
            sync_gold_set_labels(session, gold_data)
            record_eval_run(
                session,
                gold_set_version=gold_set,
                report_date=effective_date,
                metrics=metrics,
                thresholds=metrics["thresholds"],
                passed=bool(metrics["pass"]),
            )
    return metrics


def _do_eval(
    settings: Settings,
    *,
    gold_set: str,
    report_date: date,
    split: str | None = None,
    full: bool = False,
) -> int:  # pragma: no cover
    try:
        metrics = evaluate_gold_set_report(
            settings, gold_set=gold_set, report_date=report_date, split=split, full=full
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_FAILURE
    except Exception as exc:
        print(f"invalid gold set {gold_set}: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    print(json.dumps(metrics, ensure_ascii=True, sort_keys=True, indent=2))
    return EXIT_OK if metrics["pass"] else EXIT_FAILURE
