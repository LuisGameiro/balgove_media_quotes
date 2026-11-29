"""Extended gold-set eval: non-relevant articles, topic TP/FP and thresholds."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import settings_for
from media_quotes.ai.metering import CallMeter, record_call
from media_quotes.cli import eval as eval_cli
from media_quotes.config import Settings
from media_quotes.exceptions import BudgetExceededError
from media_quotes.governance.evaluation import AcceptanceThresholds, evaluate_metrics
from media_quotes.governance.gold_set import GoldArticle, GoldQuoteLabel, GoldSet
from media_quotes.pipeline import TopicAssessment
from media_quotes.registry import SourceRegistryRow, load_sources_csv

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _enable_legacy_sources(enabled_sources_for_tests: None) -> None:
    return None


def _settings(tmp_path: Path) -> Settings:
    return settings_for(tmp_path)


@dataclass(frozen=True, slots=True)
class FakeRoute:
    source_id: str = "reuters"
    topic_rule_id: str = "rule-v1"
    approved: bool = True
    translation_rights_confirmed: bool = True


class FakeAdapter:
    mode = "fixture_replay"

    def __init__(self, row: SourceRegistryRow) -> None:
        self._row = row

    def fetch(self, ref: str) -> bytes:
        return b"synthetic"

    def parse_metadata(self, raw: bytes) -> dict[str, Any]:
        return {
            "article_text": "Synthetic fixture article about war and diplomacy.",
            "canonical_url": "https://example.invalid/eval-topic",
            "title": "Fixture headline",
        }

    def policy_flags(self) -> dict[str, Any]:
        return dict(self._row.policy_flags)


def test_eval_counts_topic_false_positives(tmp_path: Path, monkeypatch: Any) -> None:
    settings = _settings(tmp_path)
    row = next(
        item for item in load_sources_csv(ROOT / "data/sources.csv") if item.source_id == "reuters"
    )
    gold = GoldSet(
        version="synthetic-extended",
        articles=[
            GoldArticle(
                article_ref="fixture://relevant",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=True,
            ),
            GoldArticle(
                article_ref="fixture://false-positive",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=False,
            ),
            GoldArticle(
                article_ref="fixture://true-negative",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=False,
            ),
        ],
    )
    monkeypatch.setattr(eval_cli, "load_gold_set", lambda path: gold)
    monkeypatch.setattr(eval_cli, "build_adapter", lambda *a, **k: FakeAdapter(row))
    monkeypatch.setattr(eval_cli, "_topic_gate", lambda settings: object())
    monkeypatch.setattr(eval_cli, "_select_topic_route", lambda gate, source_id: FakeRoute())

    def fake_assessment(settings: Any, gate: Any, *, ref: str, **kwargs: Any) -> Any:
        status = (
            "accepted" if ref in {"fixture://relevant", "fixture://false-positive"} else "rejected"
        )
        outcome = SimpleNamespace(
            assessment=TopicAssessment(
                status=status,
                score=0.8,
                matched_terms=("war",),
                rule_id="rule-v1",
                rule_version="v1",
                reasons=("fixture",),
            )
        )
        return outcome

    monkeypatch.setattr(eval_cli, "_gate_article", fake_assessment)

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v1")

    assert metrics["relevant_articles"] == 1
    assert metrics["non_relevant_articles"] == 2
    assert metrics["topic_true_positive"] == 1
    assert metrics["topic_false_negative"] == 0
    assert metrics["topic_false_positive"] == 1
    assert metrics["topic_true_negative"] == 1
    assert metrics["topic_false_positive_rate"] == 0.5
    assert metrics["topic_recall"] == 1.0
    assert len(metrics["topic_decisions"]) == 3
    assert [item["expected_relevant"] for item in metrics["topic_decisions"]] == [
        True,
        False,
        False,
    ]
    assert all(key in metrics for key in AcceptanceThresholds().as_dict())


@pytest.mark.parametrize(
    ("expected_title", "expected_accuracy"),
    [("Fixture headline", 1.0), ("Wrong headline", 0.0)],
)
def test_eval_measures_exact_human_metadata(
    tmp_path: Path, monkeypatch: Any, expected_title: str, expected_accuracy: float
) -> None:
    settings = _settings(tmp_path)
    row = next(
        item for item in load_sources_csv(ROOT / "data/sources.csv") if item.source_id == "reuters"
    )
    gold = GoldSet(
        version="synthetic-metadata",
        articles=[
            GoldArticle(
                article_ref="fixture://metadata",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=False,
                expected_title=expected_title,
            )
        ],
    )
    monkeypatch.setattr(eval_cli, "load_gold_set", lambda path: gold)
    monkeypatch.setattr(eval_cli, "build_adapter", lambda *a, **k: FakeAdapter(row))
    monkeypatch.setattr(eval_cli, "_topic_gate", lambda settings: object())
    monkeypatch.setattr(eval_cli, "_select_topic_route", lambda gate, source_id: FakeRoute())
    monkeypatch.setattr(
        eval_cli,
        "_gate_article",
        lambda *a, **k: SimpleNamespace(
            assessment=TopicAssessment(
                status="rejected",
                score=0.1,
                matched_terms=(),
                rule_id="rule-v1",
                rule_version="v1",
                reasons=(),
            )
        ),
    )

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v1")

    assert metrics["metadata_exact_checked"] == 1
    assert metrics["metadata_accuracy"] == expected_accuracy


def test_eval_direct_rule_decisions_are_not_duplicated(tmp_path: Path, monkeypatch: Any) -> None:
    settings = _settings(tmp_path)
    row = next(
        item for item in load_sources_csv(ROOT / "data/sources.csv") if item.source_id == "reuters"
    )
    gold = GoldSet(
        version="synthetic-direct-rule",
        articles=[
            GoldArticle(
                article_ref="fixture://direct-one",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=False,
            ),
            GoldArticle(
                article_ref="fixture://direct-two",
                source_id="reuters",
                publication_date="2026-11-20",
                relevant=False,
            ),
        ],
    )
    monkeypatch.setattr(eval_cli, "load_gold_set", lambda path: gold)
    monkeypatch.setattr(eval_cli, "build_adapter", lambda *a, **k: FakeAdapter(row))
    # No route -> the direct-rule branch runs (the path that used to double-append).
    monkeypatch.setattr(eval_cli, "_select_topic_route", lambda gate, source_id: None)

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v1")
    refs = [item["article_ref"] for item in metrics["topic_decisions"]]
    assert len(refs) == 2
    assert len(set(refs)) == 2


def test_split_eval_keeps_the_canonical_report_current(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v1", split="train")
    assert (settings.audit_dir / "eval-synthetic-v1-train.json").is_file()
    # The canonical path used by the asset check mirrors the latest split report.
    assert (settings.audit_dir / "eval-synthetic-v1.json").is_file()


def test_full_eval_requires_obsolete_labels(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v1", full=True)
    assert metrics["obsolete_precision"] == 0.0
    assert "obsolete_precision" in metrics["failed_checks"]
    assert "full_requires_live_provenance" in metrics["failed_checks"]
    assert metrics["pass"] is False
    assert metrics["consecutive_failures"] == 0
    assert metrics["obsoletion_allowed"] is True


def test_approved_live_gold_set_has_no_full_mode_label_blockers(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-feed-v3", full=True)
    assert metrics["provenance"] == "live_feed"
    assert metrics["source_mode"] == "blobs"
    assert "full_requires_live_provenance" not in metrics["failed_checks"]
    assert "full_requires_human_quote_labels" not in metrics["failed_checks"]
    assert "full_requires_negative_candidates" not in metrics["failed_checks"]
    assert "full_requires_obsolete_labels" not in metrics["failed_checks"]
    assert metrics["pass"] is False


def test_retired_anadolu_config_keeps_approved_gold_labels_evaluable(
    tmp_path: Path, monkeypatch: Any
) -> None:
    gold_dir = tmp_path / "gold_set"
    gold_dir.mkdir()
    gold = GoldSet(
        version="retired-anadolu",
        provenance="live_feed",
        articles=[
            GoldArticle(
                article_ref=(
                    "blob://anadolu/"
                    "f678f0342f84bedcb2f8e3d5cea062b060839a12f1b0fe9a7efb2f4f785d1ab5.html"
                ),
                source_id="anadolu",
                publication_date="2026-11-26",
                relevant=True,
            )
        ],
        negative_candidates=[],
    )
    (gold_dir / "retired-anadolu.json").write_text(gold.model_dump_json(indent=2), encoding="utf-8")
    settings = _settings(tmp_path).model_copy(
        update={"gold_set_dir": gold_dir, "blob_dir": ROOT / "var/output/raw"}
    )
    seen_sources: list[str] = []
    real_build_adapter = eval_cli.build_adapter

    def recording_build_adapter(row: SourceRegistryRow, *args: Any, **kwargs: Any) -> Any:
        seen_sources.append(row.source_id)
        return real_build_adapter(row, *args, **kwargs)

    monkeypatch.setattr(eval_cli, "build_adapter", recording_build_adapter)

    eval_cli.evaluate_gold_set_report(settings, gold_set="retired-anadolu")

    assert "anadolu" in seen_sources


def _write_live_blob_gold_set(
    tmp_path: Path, *, human_label: bool, provenance: str = "live_feed"
) -> tuple[Settings, str]:
    from media_quotes.adapters import BlobCache

    settings = _settings(tmp_path).model_copy(
        update={
            "blob_dir": tmp_path / "blobs",
            "fixtures_dir": tmp_path / "fixtures",
            "gold_set_dir": tmp_path / "gold_set",
        }
    )
    cache = BlobCache(settings.blob_dir)
    quote = "every additional battery protects homes across the country"
    payload = {
        "article_text": f"Officials said talks continued. A minister said {quote} this winter.",
        "quote_spans": [
            {
                "quote_text": quote,
                "speaker": "A minister",
                "attribution_span": "A minister said",
                "section_id": "war_intensity",
            }
        ],
        "canonical_url": "",
        "title": "Live blob headline",
        "byline": "A Reporter",
        "publication_date": settings.report_date.isoformat(),
    }
    digest, _ = cache.store("guardian", json.dumps(payload).encode("utf-8"), suffix=".json")
    cache.store_meta(
        "guardian",
        digest,
        {
            "url": "https://example.invalid/live-eval",
            "title": "Live blob headline",
            "provenance": provenance,
        },
    )
    gold = {
        "version": "live-blob-v1",
        "provenance": provenance,
        "articles": [
            {
                "article_ref": f"blob://guardian/{digest}.json",
                "source_id": "guardian",
                "publication_date": settings.report_date.isoformat(),
                "relevant": True,
                "quotes": [
                    {
                        "quote_text": quote,
                        "section_id": "war_intensity",
                        "human_label": human_label,
                    }
                ],
            }
        ],
        "negative_candidates": [],
        "obsolete_quote_ids": [],
    }
    settings.gold_set_dir.mkdir(parents=True, exist_ok=True)
    (settings.gold_set_dir / "live-blob-v1.json").write_text(json.dumps(gold), encoding="utf-8")
    return settings, quote


def test_live_gold_set_eval_reads_blob_and_reports_provenance(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from media_quotes.adapters import FixtureSource

    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    roots: list[Path] = []
    real_source = FixtureSource

    class SpySource(real_source):
        def __init__(self, root: Path | None = None) -> None:
            roots.append((root or settings.fixtures_dir).resolve())
            super().__init__(root)

    monkeypatch.setattr(eval_cli, "FixtureSource", SpySource)
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert metrics["provenance"] == "live_feed"
    assert metrics["source_mode"] == "blobs"
    assert roots and all(root == settings.blob_dir.resolve() for root in roots)
    assert metrics["quote_recall"] == 1.0
    assert metrics["judge_kappa"] == 0.0
    assert "judge calibration pending" in metrics["judge_note"]
    assert "judge_kappa" in metrics["failed_checks"]
    assert metrics["pass"] is False
    assert metrics["topic_decisions"][0]["article_ref"].startswith("blob://")


def test_live_blob_replay_does_not_enable_production_source(
    tmp_path: Path, monkeypatch: Any
) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    row = next(
        item for item in load_sources_csv(ROOT / "data/sources.csv") if item.source_id == "guardian"
    ).model_copy(update={"enabled": False})
    monkeypatch.setattr(eval_cli, "_load_registry", lambda _settings: [row])
    seen_enabled: list[bool] = []
    real_build_adapter = eval_cli.build_adapter

    def spy_build_adapter(adapter_row: SourceRegistryRow, *args: Any, **kwargs: Any) -> Any:
        seen_enabled.append(adapter_row.enabled)
        return real_build_adapter(adapter_row, *args, **kwargs)

    monkeypatch.setattr(eval_cli, "build_adapter", spy_build_adapter)

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert seen_enabled == [True]
    assert row.enabled is False
    assert row.usable is False
    assert metrics["quote_recall"] == 1.0


def test_live_blob_replay_does_not_bypass_rights_status(tmp_path: Path, monkeypatch: Any) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    row = next(
        item for item in load_sources_csv(ROOT / "data/sources.csv") if item.source_id == "guardian"
    ).model_copy(update={"enabled": True, "rights_status": "blocked"})
    monkeypatch.setattr(eval_cli, "_load_registry", lambda _settings: [row])

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert row.enabled is True
    assert row.usable is False
    assert metrics["quote_recall"] == 0.0


def test_live_gold_set_keeps_the_report_date_window_with_blobs(tmp_path: Path) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    metrics = eval_cli.evaluate_gold_set_report(
        settings, gold_set="live-blob-v1", report_date=date(2026, 12, 31)
    )

    assert metrics["report_date"] == "2026-12-31"  # the report stays truthful
    # Live/blob labels are not rebased: they fall outside the late report window.
    assert metrics["quote_recall"] == 0.0
    assert metrics["article_recall"] == 0.0


def test_live_full_eval_measures_judge_agreement(tmp_path: Path, monkeypatch: Any) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    settings = settings.model_copy(
        update={"ai_judge_mode": "shadow", "ai_judge_model_snapshot": "test/judge-model"}
    )

    class FakeJudge:
        def decide(self, *, task: str, context: Any) -> Any:
            assert task == "topic_relevance"
            return SimpleNamespace(verdict="confirm")

    monkeypatch.setattr("media_quotes.ai.judge.make_judge", lambda _settings: FakeJudge())
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1", full=True)

    assert metrics["judge_kappa"] == 1.0
    assert metrics["judge_calibration_items"] == 1
    assert metrics["judge_escalations"] == 0
    assert metrics["judge_model_snapshot"] == "test/judge-model"


def test_live_full_eval_one_judge_api_failure_cannot_pass_calibration(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """A balanced, otherwise-agreeing label set still fails when one judge call raises."""
    from media_quotes.adapters import BlobCache

    settings = _settings(tmp_path).model_copy(
        update={
            "blob_dir": tmp_path / "blobs",
            "fixtures_dir": tmp_path / "fixtures",
            "gold_set_dir": tmp_path / "gold_set",
            "ai_judge_mode": "shadow",
            "ai_judge_model_snapshot": "test/judge-model",
        }
    )
    cache = BlobCache(settings.blob_dir)
    quote = "every additional battery protects homes across the country"
    articles: list[dict[str, Any]] = []
    for index in range(8):
        relevant = index < 4
        verdict = "confirm" if relevant else "reject"
        url = f"https://example.invalid/{verdict}-{index}"
        payload = {
            "article_text": (
                f"Officials said talks continued {index}. A minister said {quote} this winter."
            ),
            "quote_spans": [
                {
                    "quote_text": quote,
                    "speaker": "A minister",
                    "attribution_span": "A minister said",
                    "section_id": "war_intensity",
                }
            ],
            "canonical_url": "",
            "title": f"Live blob headline {index}",
            "byline": "A Reporter",
            "publication_date": settings.report_date.isoformat(),
        }
        digest, _ = cache.store("guardian", json.dumps(payload).encode("utf-8"), suffix=".json")
        cache.store_meta(
            "guardian",
            digest,
            {"url": url, "title": f"Live blob headline {index}", "provenance": "live_feed"},
        )
        articles.append(
            {
                "article_ref": f"blob://guardian/{digest}.json",
                "source_id": "guardian",
                "publication_date": settings.report_date.isoformat(),
                "relevant": relevant,
                "quotes": [
                    {"quote_text": quote, "section_id": "war_intensity", "human_label": True}
                ],
            }
        )
    gold = {
        "version": "judge-balance-v1",
        "provenance": "live_feed",
        "articles": articles,
        "negative_candidates": [],
        "obsolete_quote_ids": ["OBS-1"],
    }
    settings.gold_set_dir.mkdir(parents=True, exist_ok=True)
    (settings.gold_set_dir / "judge-balance-v1.json").write_text(json.dumps(gold), encoding="utf-8")
    monkeypatch.setattr(
        eval_cli,
        "load_review_flags",
        lambda *_a, **_k: [
            SimpleNamespace(state="confirmed", evidence=SimpleNamespace(old_quote_id="OBS-1"))
        ],
    )

    class FakeJudge:
        def decide(self, *, task: str, context: Any) -> Any:
            assert task == "topic_relevance"
            url = str(context["article"]["canonical_url"])
            if "/reject-4" in url:
                raise RuntimeError("provider unavailable")
            return SimpleNamespace(verdict="confirm" if "/confirm-" in url else "reject")

    monkeypatch.setattr("media_quotes.ai.judge.make_judge", lambda _settings: FakeJudge())
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="judge-balance-v1", full=True)

    assert metrics["judge_calibration_items"] == 8
    assert metrics["judge_call_failures"] == 1
    assert metrics["judge_kappa"] >= AcceptanceThresholds().judge_kappa
    assert "judge_kappa" not in metrics["failed_checks"]
    assert "judge_call_failures" in metrics["failed_checks"]
    assert metrics["pass"] is False


def test_full_eval_zero_judge_budget_fails_closed(tmp_path: Path, monkeypatch: Any) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    settings = settings.model_copy(
        update={"ai_judge_mode": "shadow", "ai_judge_model_snapshot": "test/judge-model"}
    )

    class MeteringJudge:
        def decide(self, *, task: str, context: Any) -> Any:
            record_call()  # every judge call is a billable provider call
            return SimpleNamespace(verdict="confirm")

    monkeypatch.setattr("media_quotes.ai.judge.make_judge", lambda _settings: MeteringJudge())
    with pytest.raises(BudgetExceededError, match="call limit reached"):
        eval_cli.evaluate_gold_set_report(
            settings, gold_set="live-blob-v1", full=True, judge_meter=CallMeter(0)
        )


def test_eval_uses_source_config_reporting_flag(tmp_path: Path, monkeypatch: Any) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    seen: list[Any] = []
    real_verify = eval_cli.verify_quote

    def spy(candidate: Any, text: Any, row: Any, policy_flags: Any, **kwargs: Any) -> Any:
        seen.append(policy_flags.get("original_reporting_flag"))
        return real_verify(candidate, text, row, policy_flags, **kwargs)

    monkeypatch.setattr(eval_cli, "verify_quote", spy)
    monkeypatch.setattr(
        eval_cli,
        "_load_source_configs",
        lambda _settings: {
            "guardian": SimpleNamespace(original_reporting_flag="relayed wire copy")
        },
    )
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert seen == ["relayed wire copy"]
    # Relayed wire copy is not first-hand, so the labelled quote is withheld from recall.
    assert metrics["quote_recall"] == 0.0


def test_live_blob_ref_source_mismatch_fails_closed(tmp_path: Path) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    gold_path = settings.gold_set_dir / "live-blob-v1.json"
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    # The blob is stored under guardian but the label now claims a different source.
    gold["articles"][0]["source_id"] = "reuters"
    gold_path.write_text(json.dumps(gold), encoding="utf-8")

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert metrics["provenance"] == "live_feed"
    assert metrics["quote_recall"] == 0.0
    assert metrics["article_recall"] == 0.0


def test_live_full_eval_fails_closed_without_reviewed_labels(tmp_path: Path) -> None:
    settings, _quote = _write_live_blob_gold_set(tmp_path, human_label=False)
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1", full=True)

    assert metrics["provenance"] == "live_feed"
    assert "full_requires_human_quote_labels" in metrics["failed_checks"]
    assert "full_requires_obsolete_labels" in metrics["failed_checks"]
    assert "full_requires_live_provenance" not in metrics["failed_checks"]
    assert metrics["pass"] is False


def test_false_quote_rate_uses_only_evaluated_negatives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings, quote = _write_live_blob_gold_set(tmp_path, human_label=True)
    gold_path = settings.gold_set_dir / "live-blob-v1.json"
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    gold["negative_candidates"] = [
        {"quote_text": quote},
        {"quote_text": "ad"},
        {"quote_text": "click"},
    ]
    gold_path.write_text(json.dumps(gold), encoding="utf-8")
    real_verify = eval_cli.verify_quote

    def verify(candidate: Any, *args: Any, **kwargs: Any) -> Any:
        if candidate.article_id == eval_cli.uuid5(eval_cli.NAMESPACE_URL, quote):
            return SimpleNamespace(status="verified")
        return real_verify(candidate, *args, **kwargs)

    monkeypatch.setattr(eval_cli, "verify_quote", verify)

    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="live-blob-v1")

    assert metrics["false_quote_rate"] == 1.0
    assert metrics["pass"] is False


def test_eval_counts_false_positive_when_gate_accepts_off_topic(
    tmp_path: Path, monkeypatch: Any
) -> None:
    metrics = {
        "article_recall": 1.0,
        "quote_recall": 1.0,
        "span_exact_match": 1.0,
        "metadata_accuracy": 1.0,
        "section_accuracy": 1.0,
        "false_quote_rate": 0.0,
        "obsolete_precision": 1.0,
        "judge_kappa": 1.0,
        "topic_recall": 1.0,
        "topic_precision": 0.5,
        "topic_false_positive_rate": 0.5,
        "language_accuracy": 1.0,
        "category_coverage": 0.5,
    }
    result = evaluate_metrics(metrics, AcceptanceThresholds())
    assert result["failed_checks"] == [
        "category_coverage",
        "topic_false_positive_rate",
        "topic_precision",
    ]
    assert result["pass"] is False
    assert metrics["topic_false_positive_rate"] == 0.5  # input untouched


def test_fixture_eval_anchors_window_to_gold_set_date(tmp_path: Path) -> None:
    """A late --date must not push fixture labels out of the 14-day verification window."""
    settings = _settings(tmp_path)
    metrics = eval_cli.evaluate_gold_set_report(
        settings, gold_set="synthetic-v1", report_date=date(2026, 12, 31)
    )

    assert metrics["report_date"] == "2026-12-31"  # the report stays truthful
    assert metrics["article_recall"] == 1.0
    assert metrics["quote_recall"] == 1.0
    assert metrics["span_exact_match"] == 1.0
    assert metrics["metadata_accuracy"] == 1.0
    assert metrics["false_quote_rate"] == 0.0
    assert metrics["failed_checks"] == []
    assert metrics["pass"] is True


def test_live_gold_set_keeps_the_report_date_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only fixture replay rebases the window; live/blob eval stays on the report date."""
    settings = _settings(tmp_path)
    gold = GoldSet(
        version="live-window-probe",
        provenance="live_feed",
        articles=[
            GoldArticle(
                article_ref="blob://guardian/missing.json",
                source_id="guardian",
                publication_date="2026-01-01",
                relevant=True,
                quotes=[
                    GoldQuoteLabel(
                        quote_text="Frontline engagements intensified across eastern axes.",
                        section_id="war_intensity",
                        human_label=True,
                    )
                ],
            )
        ],
    )
    monkeypatch.setattr(eval_cli, "load_gold_set", lambda _path: gold)
    seen: list[date] = []
    real_window = eval_cli._window

    def spy_window(report_date: date, active_settings: Settings) -> tuple[date, date]:
        seen.append(report_date)
        return real_window(report_date, active_settings)

    monkeypatch.setattr(eval_cli, "_window", spy_window)
    # Reuse a real gold-set file path (load_gold_set is stubbed); only fixture provenance
    # rebases the window, so a live label dated 2026-01-01 must not move it.
    metrics = eval_cli.evaluate_gold_set_report(
        settings, gold_set="synthetic-v1", report_date=date(2026, 12, 31)
    )
    assert seen == [date(2026, 12, 31)]
    assert metrics["report_date"] == "2026-12-31"


def test_synthetic_v2_eval_topic_is_measured(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    metrics = eval_cli.evaluate_gold_set_report(settings, gold_set="synthetic-v2")

    assert metrics["topic_evaluated"] is True
    assert metrics["pass"] is True
    assert metrics["failed_checks"] == []
