"""Pure topic rule evaluation: deterministic, explainable, no network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from media_quotes.governance.relevance import TopicDecision, evaluate_topic, load_topic_rules


def _rule(**overrides: object) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "rule_id": "ukraine-war",
        "version": "2026-11-v1",
        "locales": ["en", "uk", "ru"],
        "anchors": ["ukraine", "russia"],
        "supporting_terms": ["war", "invasion"],
        "exclusions": ["sport", "football"],
        "weights": {"anchor": 2.0, "support": 1.0},
        "accept_threshold": 3.0,
        "uncertain_band": 1.0,
    }
    rule.update(overrides)
    return rule


def _article(
    title: str, *, body: str = "", tags: tuple[str, ...] = (), url: str = ""
) -> dict[str, Any]:
    return {
        "article_text": body,
        "title": title,
        "canonical_url": url,
        "tags": list(tags),
    }


ROOT = Path(__file__).resolve().parents[3]


def _production_rule() -> dict[str, Any]:
    rules = load_topic_rules(ROOT / "data/topic_rules.json")
    return next(iter(rules.values()))


@pytest.mark.parametrize(
    "body",
    [
        "Ukraine and Ukraine. Russia and the minister discussed a war-risk insurance mechanism.",
        "Ukraine and Kyiv. Russia is preparing a new mass strike.",
        "Ukraine and Ukraine. Russia will join technical talks.",
    ],
)
def test_production_rule_accepts_war_specific_support(body: str) -> None:
    decision = evaluate_topic(_production_rule(), _article("Ukraine update", body=body))

    assert decision.status == "accepted"


@pytest.mark.parametrize(
    "off_topic",
    [
        "North Korea expels the Swiss envoy.",
        "Kazakhstan boosts AI cooperation with Russia.",
        "Wildlife researchers lost satellite tracking.",
    ],
)
def test_production_rule_rejects_approved_off_topic_headlines(off_topic: str) -> None:
    body = (
        "Ukraine and Russia. Sanctions and peace talks. "
        "Ukraine and Russia. Sanctions and peace talks."
    )

    decision = evaluate_topic(_production_rule(), _article(off_topic, body=body))

    assert decision.status == "rejected"
    assert "exclusion_in_headline_rejects" in decision.reasons


@pytest.mark.parametrize(
    "off_topic",
    [
        "North Korea expels the Swiss envoy.",
        "Kazakhstan boosts AI cooperation with Russia.",
        "Wildlife researchers lost satellite tracking.",
    ],
)
def test_production_rule_downgrades_body_only_off_topic_mentions(off_topic: str) -> None:
    body = (
        "Ukraine and Russia. Sanctions and peace talks. "
        "Ukraine and Russia. Sanctions and peace talks. "
        f"{off_topic}"
    )

    decision = evaluate_topic(_production_rule(), _article("Ukraine update", body=body))

    assert decision.status == "uncertain"
    assert "exclusion_downgrades" in decision.reasons


def test_production_rule_rejects_exclusion_in_url() -> None:
    body = "Ukraine and Russia. Sanctions and peace talks. " * 2

    decision = evaluate_topic(
        _production_rule(),
        _article("Ukraine update", body=body, url="https://example.invalid/ai"),
    )

    assert decision.status == "rejected"
    assert "exclusion_in_headline_rejects" in decision.reasons


def test_accepted_article_records_evidence(tmp_path: Path) -> None:
    rule_path = tmp_path / "rules.json"
    rule_path.write_text(json.dumps({"ukraine-war": _rule()}), encoding="utf-8")

    rules = load_topic_rules(rule_path)
    decision = evaluate_topic(
        rules["ukraine-war"],
        _article("Russia's war in Ukraine", tags=("Ukraine",)),
    )

    assert isinstance(decision, TopicDecision)
    assert decision.status == "accepted"
    assert decision.rule_id == "ukraine-war"
    assert decision.rule_version == "2026-11-v1"
    assert {"russia", "ukraine", "war"} <= set(decision.matched_terms)
    assert any(reason.startswith("anchor:") for reason in decision.reasons)
    assert decision.score >= 3.0


def test_off_topic_and_substring_false_positives_are_rejected() -> None:
    rule = _rule(anchors=["ros"], supporting_terms=["war"], exclusions=[])
    decision = evaluate_topic(rule, _article("Russian war headlines"))

    assert decision.status == "rejected"
    assert "ros" not in decision.matched_terms
    assert "no_anchor" in decision.reasons


def test_anchor_without_support_is_uncertain() -> None:
    decision = evaluate_topic(_rule(), _article("Ukraine politics briefing"))

    assert decision.status == "uncertain"
    assert "no_supporting_term" in decision.reasons
    assert "ukraine" in decision.matched_terms


def test_exclusions_never_allow_publication() -> None:
    decision = evaluate_topic(
        _rule(), _article("War in Ukraine", body="Football tournament report")
    )

    assert decision.status in {"rejected", "uncertain"}
    assert any(reason.startswith("exclusion:") for reason in decision.reasons)


def test_unicode_casefold_and_word_boundaries() -> None:
    ukrainian_rule = _rule(
        anchors=["україна", "україні"],
        supporting_terms=["війна"],
        exclusions=[],
    )
    decision = evaluate_topic(ukrainian_rule, _article("Війна в Україні"))

    assert decision.status == "accepted"
    assert set(decision.matched_terms) == {"україні", "війна"}


def test_single_rule_document_with_banded_thresholds_loads(tmp_path: Path) -> None:
    rule = _rule(uncertain_band={"lower": 1, "upper": 2.9})
    rule["weights"]["supporting_term"] = 1
    rule_path = tmp_path / "single.json"
    rule_path.write_text(json.dumps(rule), encoding="utf-8")

    rules = load_topic_rules(rule_path)

    assert list(rules) == ["ukraine-war"]
    decision = evaluate_topic(rules["ukraine-war"], _article("War in Ukraine"))
    assert decision.status == "accepted"


def test_body_frequency_rejects_incidental_war_mention() -> None:
    rule = _rule(
        min_body_anchor_hits=2,
        min_body_support_terms=2,
        strong_body_anchor_hits=6,
    )
    decision = evaluate_topic(
        rule,
        _article("Local tax debate", body="The war in Ukraine affected the local economy."),
    )

    assert decision.status == "rejected"
    assert "body_anchor_below_minimum" in decision.reasons


def test_body_frequency_requires_support_unless_anchor_is_strong() -> None:
    rule = _rule(
        min_body_anchor_hits=2,
        min_body_support_terms=2,
        strong_body_anchor_hits=6,
    )
    weak = evaluate_topic(
        rule,
        _article("Energy bills", body="Russia's invasion of Ukraine raised prices."),
    )
    strong = evaluate_topic(
        rule,
        _article(
            "Historic talks",
            body=("Ukraine and Russia. " * 4) + "The leaders discussed war.",
        ),
    )

    assert weak.status == "rejected"
    assert "body_support_below_minimum" in weak.reasons
    assert strong.status == "accepted"


def test_rule_files_are_strict_and_decisions_are_replayable(tmp_path: Path) -> None:
    rule_path = tmp_path / "rules.json"
    rule_path.write_text('{"bad": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        load_topic_rules(rule_path)

    mismatched = tmp_path / "mismatch.json"
    mismatched.write_text('{"other": ' + json.dumps(_rule()) + "}", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match rule_id"):
        load_topic_rules(mismatched)

    article = _article("Russia's war in Ukraine", body="Sanctions tighten", url="/ukraine")
    assert evaluate_topic(_rule(), article) == evaluate_topic(_rule(), article)
