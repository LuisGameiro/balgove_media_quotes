"""Branch coverage for the CLI batch and maintenance handlers (offline fakes only)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from conftest import settings_for
from media_quotes.ai.llm_live import LLMRequest
from media_quotes.batch import custom_id
from media_quotes.batch_runner import BatchJob
from media_quotes.cli.batch import (
    _apply_results,
    _do_batch,
    _extract_text,
    _load_requests,
    _require_matching_model,
    _response_identity,
)
from media_quotes.cli.common import EXIT_FAILURE, EXIT_OK
from media_quotes.cli.maintenance import (
    _FIXTURE_COUNT_SQL,
    _FIXTURE_DELETE_SQL,
    _FIXTURE_IDS_SQL,
    _NEO4J_DELETE_CYPHER,
    JudgeSuggestion,
    _do_blob_prune,
    _do_purge_fixtures,
    _do_restore_drill,
    _do_retention,
    _do_review,
    _judge_mode,
    _judge_suggestions,
    _load_queue,
    _review_judge,
)
from media_quotes.config import Settings
from media_quotes.db.repository import DecisionCacheEntry
from media_quotes.exceptions import ConfigError
from media_quotes.pipeline import JudgeDecisionSnapshot
from media_quotes.risk_controls.models import (
    ObsolescenceEvidence,
    ObsolescenceFlag,
    ReviewState,
)

MODEL = "openai/gpt-4o-mini-2024-07-18"


# --------------------------------------------------------------------------- shared fakes


def _first_json(text: str) -> dict[str, Any]:
    value, _end = json.JSONDecoder().raw_decode(text[text.index("{") :])
    return value


def _request(cache_key: str = "k1", model: str = MODEL) -> LLMRequest:
    return LLMRequest(
        decision_type="section_inference",
        cache_key=cache_key,
        input_hash="i",
        model_snapshot=model,
        prompt_version="p1",
        schema_hash="s1",
        system_prompt="Return JSON only",
        user_prompt="<quote>data</quote>",
    )


def _requests_file(path: Path, requests: list[LLMRequest]) -> Path:
    path.write_text(
        json.dumps([item.model_dump(mode="json") for item in requests]), encoding="utf-8"
    )
    return path


@contextmanager
def _session(_settings: Settings) -> Iterator[MagicMock]:
    yield MagicMock()


class _BatchClient:
    def __init__(self, job: BatchJob | None = None, batch_id: str = "batch-1") -> None:
        self.job = job
        self.batch_id = batch_id
        self.closed = False
        self.payloads: list[dict[str, Any]] = []

    def status(self, status_id: str) -> BatchJob:
        assert self.job is not None
        return self.job

    def submit(self, payload: dict[str, Any]) -> str:
        self.payloads.append(payload)
        return self.batch_id

    def close(self) -> None:
        self.closed = True


def _client_factory(
    monkeypatch: pytest.MonkeyPatch, *, job: BatchJob | None = None, batch_id: str = "batch-1"
) -> list[_BatchClient]:
    made: list[_BatchClient] = []

    def factory(_settings: Settings) -> _BatchClient:
        client = _BatchClient(job=job, batch_id=batch_id)
        made.append(client)
        return client

    monkeypatch.setattr("media_quotes.cli.batch.OpenRouterBatchClient", factory)
    return made


def _pipeline_spy(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict[str, Any]]]:
    runs: dict[str, list[dict[str, Any]]] = {"start": [], "finish": []}
    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _session)
    monkeypatch.setattr(
        "media_quotes.db.repository.start_pipeline_run",
        lambda _session, **kwargs: runs["start"].append(kwargs),
        raising=False,
    )
    monkeypatch.setattr(
        "media_quotes.db.repository.finish_pipeline_run",
        lambda _session, **kwargs: runs["finish"].append(kwargs),
        raising=False,
    )
    return runs


# --------------------------------------------------------------------------- batch helpers


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ("not-a-dict", None),
        ({"error": "bad"}, None),
        ({}, None),
        ({"response": "not-dict"}, None),
        ({"response": {"status_code": 500}}, None),
        ({"response": {"status_code": 200, "body": "string"}}, None),
        ({"response": {"status_code": 200, "body": {"error": "bad"}}}, None),
        ({"response": {"status_code": 200, "body": {"refusal": True}}}, None),
        ({"response": {"status_code": 200, "body": {"status": "incomplete"}}}, None),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"status": "completed", "output_text": "ok"},
                }
            },
            "ok",
        ),
        (
            {"response": {"status_code": 200, "body": {"status": "success", "output_text": "ok"}}},
            "ok",
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"incomplete_details": {"reason": "max"}, "output_text": "partial"},
                }
            },
            None,
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {
                        "output": [
                            42,
                            {
                                "content": [
                                    {"type": "output_text", "text": "Hello "},
                                    {"type": "other", "text": "ignored"},
                                    {"type": "output_text", "text": 7},
                                    {"type": "output_text", "text": "World"},
                                ]
                            },
                        ]
                    },
                }
            },
            "Hello World",
        ),
        ({"response": {"status_code": 200, "body": {"output_text": "direct"}}}, "direct"),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"choices": [{"finish_reason": "content_filter"}]},
                }
            },
            None,
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"choices": [{"finish_reason": "stop", "message": "not-a-dict"}]},
                }
            },
            None,
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"choices": [{"finish_reason": "stop", "message": {"refusal": "no"}}]},
                }
            },
            None,
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {"choices": [{"finish_reason": "stop", "message": {"content": 5}}]},
                }
            },
            None,
        ),
        (
            {
                "response": {
                    "status_code": 200,
                    "body": {
                        "choices": [{"finish_reason": "stop", "message": {"content": "chat"}}]
                    },
                }
            },
            "chat",
        ),
        ({"response": {"status_code": 200, "body": {}}}, None),
    ],
)
def test_extract_text_all_shapes(result: object, expected: str | None) -> None:
    assert _extract_text(result) == expected  # type: ignore[arg-type]


def test_load_requests_accepts_array_and_rejects_object(tmp_path: Path) -> None:
    path = _requests_file(tmp_path / "requests.json", [_request("k1"), _request("k2")])
    assert [item.cache_key for item in _load_requests(path)] == ["k1", "k2"]

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
    with pytest.raises(ConfigError, match="must be a JSON array"):
        _load_requests(bad)


def test_response_identity_prefers_body_model_and_result_id() -> None:
    result = {"response": {"body": {"model": MODEL}, "id": "r-1"}}
    assert _response_identity(result) == (MODEL, "r-1")
    assert _response_identity({"id": "fallback"}) == ("", "fallback")
    assert _response_identity({}) == ("", "")


def test_require_matching_model_accepts_and_rejects() -> None:
    _require_matching_model([_request("k1"), _request("k2")], MODEL)
    with pytest.raises(ConfigError, match="BATCH_MODEL_SNAPSHOT"):
        _require_matching_model([_request("k1", "other/model")], MODEL)


def test_apply_results_only_caches_valid_matching_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    written: list[DecisionCacheEntry] = []
    commits: list[int] = []
    session = MagicMock()
    session.commit.side_effect = lambda: commits.append(1)

    @contextmanager
    def session_context(_settings: Settings) -> Iterator[MagicMock]:
        yield session

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", session_context)
    monkeypatch.setattr(
        "media_quotes.db.repository.upsert_decision_cache",
        lambda _session, entry, **_kwargs: written.append(entry),
        raising=False,
    )
    monkeypatch.setattr(
        "media_quotes.cli.batch.contains_instruction_override", lambda text: "INJECT" in text
    )
    monkeypatch.setattr("media_quotes.cli.batch.is_refusal_text", lambda text: "REFUSE" in text)

    request = _request("k1")
    cid = custom_id(request.cache_key)

    def result(text: str | None, *, model: str | None = MODEL) -> dict[str, Any]:
        body: dict[str, Any] = {} if text is None else {"output_text": text}
        if model is not None:
            body["model"] = model
        return {"custom_id": cid, "response": {"body": body}}

    results = [
        result("A valid outcome text.", model=MODEL),
        {"custom_id": "unknown-id", "response": {"body": {"output_text": "x"}}},
        result(None),
        result("Text with no model identity.", model=None),  # exact non-empty model match required
        result("Another model's text.", model="other/model"),
        result("SENTINEL_REFUSE"),
        result("SENTINEL_INJECT"),
    ]
    applied, unmatched, failed = _apply_results(settings_for(tmp_path), results, [request])
    assert (applied, unmatched, failed) == (1, 3, 3)
    assert len(written) == 1
    assert written[0].cache_key == "k1"
    assert len(commits) == 1


@pytest.mark.parametrize(("status", "expected"), [("completed", EXIT_OK), ("failed", EXIT_FAILURE)])
def test_batch_status_reports_job_state(
    status: str,
    expected: int,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = BatchJob(id="batch-1", status=status, request_counts={}, results=[])
    made = _client_factory(monkeypatch, job=job)
    rc = _do_batch(
        settings_for(tmp_path),
        requests_path=tmp_path / "requests.json",
        max_cost=None,
        execute=False,
        status_id="batch-1",
        dry_run=True,
    )
    assert rc == expected
    assert json.loads(capsys.readouterr().out)["status"] == status
    assert made[-1].closed

    # A non-completed job is not applied even when --apply was requested.
    failed = BatchJob(id="batch-1", status="failed", request_counts={}, results=[])
    _client_factory(monkeypatch, job=failed)
    live = settings_for(tmp_path, persist_to_postgres=True)
    assert (
        _do_batch(
            live,
            requests_path=tmp_path / "requests.json",
            max_cost=None,
            execute=True,
            status_id="batch-1",
            dry_run=False,
            apply=True,
        )
        == EXIT_FAILURE
    )
    capsys.readouterr()


def test_batch_apply_guards_require_execute_and_postgres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path)
    with pytest.raises(ConfigError, match="--execute"):
        _do_batch(
            settings,
            requests_path=tmp_path / "requests.json",
            max_cost=None,
            execute=False,
            status_id="batch-1",
            dry_run=True,
            apply=True,
        )
    _client_factory(
        monkeypatch, job=BatchJob(id="batch-1", status="completed", request_counts={}, results=[])
    )
    with pytest.raises(ConfigError, match="PERSIST_TO_POSTGRES"):
        _do_batch(
            settings,
            requests_path=tmp_path / "requests.json",
            max_cost=None,
            execute=True,
            status_id="batch-1",
            dry_run=False,
            apply=True,
        )


@pytest.mark.parametrize(
    ("applied", "unmatched", "failed", "expected"),
    [(2, 0, 0, EXIT_OK), (2, 1, 0, EXIT_FAILURE), (2, 0, 1, EXIT_FAILURE)],
)
def test_batch_apply_writes_results_and_pipeline_run(
    applied: int,
    unmatched: int,
    failed: int,
    expected: int,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = _pipeline_spy(monkeypatch)
    monkeypatch.setattr(
        "media_quotes.cli.batch._apply_results", lambda *_args: (applied, unmatched, failed)
    )
    path = _requests_file(tmp_path / "requests.json", [_request()])
    job = BatchJob(
        id="batch-1",
        status="completed",
        request_counts={},
        results=[{"custom_id": custom_id("k1")}],
    )
    made = _client_factory(monkeypatch, job=job)
    settings = settings_for(tmp_path, persist_to_postgres=True, batch_model_snapshot=MODEL)

    rc = _do_batch(
        settings,
        requests_path=path,
        max_cost=None,
        execute=True,
        status_id="batch-1",
        dry_run=False,
        apply=True,
    )
    out, err = capsys.readouterr()
    assert rc == expected
    assert f"Applied {applied} batch result(s)" in out
    assert made[-1].closed
    assert runs["start"][0]["stats"] == {
        "applied": applied,
        "unmatched": unmatched,
        "failed": failed,
    }
    assert runs["finish"][0]["status"] == ("failed" if unmatched or failed else "succeeded")
    if unmatched or failed:
        assert "were not applied" in err
    else:
        assert "were not applied" not in err


def test_batch_dry_run_writes_payload_with_and_without_ceiling(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _requests_file(tmp_path / "requests.json", [_request()])
    written: list[Path] = []
    monkeypatch.setattr(
        "media_quotes.cli.batch.write_batch_file", lambda _payload, out: written.append(out)
    )
    settings = settings_for(tmp_path, batch_model_snapshot=MODEL)

    for max_cost in (None, 1.0):
        rc = _do_batch(
            settings,
            requests_path=path,
            max_cost=max_cost,
            execute=False,
            status_id=None,
            dry_run=True,
        )
        assert rc == EXIT_OK
        report = _first_json(capsys.readouterr().out)
        assert report["dry_run"] is True
        assert report["requests"] == 1
        assert report["model"] == MODEL
        assert written[-1] == path.with_suffix(".batch.json")


def test_batch_submit_requires_model_and_cost(tmp_path: Path) -> None:
    path = tmp_path / "requests.json"
    with pytest.raises(ConfigError, match="BATCH_MODEL_SNAPSHOT"):
        _do_batch(
            settings_for(tmp_path),
            requests_path=path,
            max_cost=1.0,
            execute=True,
            status_id=None,
            dry_run=False,
        )
    with pytest.raises(ConfigError, match="--max-cost"):
        _do_batch(
            settings_for(tmp_path, batch_model_snapshot=MODEL),
            requests_path=path,
            max_cost=None,
            execute=True,
            status_id=None,
            dry_run=False,
        )


def test_batch_submit_records_run_when_persistence_enabled(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _requests_file(tmp_path / "requests.json", [_request()])
    made = _client_factory(monkeypatch, batch_id="batch-42")
    runs = _pipeline_spy(monkeypatch)

    settings = settings_for(tmp_path, batch_model_snapshot=MODEL)
    assert (
        _do_batch(
            settings,
            requests_path=path,
            max_cost=1.0,
            execute=True,
            status_id=None,
            dry_run=False,
        )
        == EXIT_OK
    )
    out, err = capsys.readouterr()
    assert "Submitted batch batch-42" in out
    assert "cannot cap provider spend" in err
    assert made[-1].payloads and made[-1].closed
    assert runs["start"] == []

    settings = settings_for(tmp_path, batch_model_snapshot=MODEL, persist_to_postgres=True)
    assert (
        _do_batch(
            settings,
            requests_path=path,
            max_cost=1.0,
            execute=True,
            status_id=None,
            dry_run=False,
        )
        == EXIT_OK
    )
    capsys.readouterr()
    assert runs["start"][0]["stats"]["batch_id"] == "batch-42"
    assert runs["finish"][0]["run_id"] == "batch-batch-42"


# --------------------------------------------------------------------------- maintenance helpers


def _flag(quote_id: str, state: ReviewState = "pending") -> ObsolescenceFlag:
    return ObsolescenceFlag(
        evidence=ObsolescenceEvidence(
            old_quote_id=quote_id,
            old_content_hash="a" * 64,
            newer_article_id="art-2",
            newer_content_hash="b" * 64,
            newer_is_first_hand=True,
            newer_rights_cleared=True,
            superseding_span="Updated ceasefire statement.",
            decision_id="dec-1",
            rationale="Superseded by newer official statement.",
        ),
        confidence=0.92,
        state=state,
        raised_at=datetime.now(UTC),
    )


def _write_queue(tmp_path: Path, flags: list[ObsolescenceFlag]) -> tuple[Settings, Path]:
    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    path = settings.audit_dir / "review-queue.json"
    path.write_text(
        json.dumps({"flags": [item.model_dump(mode="json") for item in flags]}), encoding="utf-8"
    )
    return settings, path


def _decision(verdict: str = "confirmed", actor: str = "test-judge") -> JudgeDecisionSnapshot:
    return JudgeDecisionSnapshot(
        task="obsolescence_review",
        verdict=verdict,
        confidence=0.95,
        rationale="judge rationale",
        actor=actor,
        model_snapshot=MODEL,
        prompt_version="judge-v1",
        input_hash="in",
        output_hash="out",
        escalation_reason="",
    )


def _install_judge(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: str = "advisory",
    verdict: str = "confirmed",
    actor: str = "ai-judge",
    fail: bool = False,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def ask(_judge: object, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        if fail:
            raise RuntimeError("judge offline")
        return {}

    decision = _decision(verdict, actor)
    monkeypatch.setattr("media_quotes.cli.maintenance._judge_mode", lambda _s: mode)
    monkeypatch.setattr(
        "media_quotes.cli.maintenance.make_judge", lambda _s: object(), raising=False
    )
    monkeypatch.setattr("media_quotes.cli.maintenance.ask_judge", ask, raising=False)
    monkeypatch.setattr(
        "media_quotes.cli.maintenance.normalise_judge_decision", lambda _v: decision, raising=False
    )
    monkeypatch.setattr(
        "media_quotes.cli.maintenance.judge_obsolescence_verdict",
        lambda item: item.verdict,
        raising=False,
    )
    return calls


def test_load_queue_falls_back_for_non_object_payload(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    settings.audit_dir.mkdir(parents=True, exist_ok=True)
    (settings.audit_dir / "review-queue.json").write_text(
        json.dumps(["not", "a", "dict"]), encoding="utf-8"
    )
    assert _load_queue(settings) == {"flags": []}


def test_judge_suggestions_cover_success_and_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_for(Path("."))
    flag = _flag("Q-J")
    calls = _install_judge(monkeypatch)
    suggestions = _judge_suggestions(settings, object(), [flag])
    assert calls[0]["task"] == "obsolescence_review"
    assert suggestions["Q-J"].verdict == "confirmed"
    assert isinstance(suggestions["Q-J"], JudgeSuggestion)
    assert suggestions["Q-J"].as_json()["actor"] == "ai-judge"

    failed = _install_judge(monkeypatch, fail=True)
    fallback = _judge_suggestions(settings, object(), [flag])["Q-J"]
    assert failed
    assert fallback.verdict == "escalated"  # _decision verdict from _install_judge
    assert fallback.decision.rationale == "judge unavailable: judge offline"
    assert fallback.decision.escalation_reason == "judge offline"


def test_review_judge_handles_modes_and_judge_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = settings_for(tmp_path)
    assert _judge_mode(settings) == "off"

    monkeypatch.setattr("media_quotes.cli.maintenance._judge_mode", lambda _s: "off")
    assert _review_judge(settings) is None

    monkeypatch.setattr("media_quotes.cli.maintenance._judge_mode", lambda _s: "advisory")

    def broken(_settings: Settings) -> object:
        raise ValueError("no key")

    monkeypatch.setattr("media_quotes.cli.maintenance.make_judge", broken, raising=False)
    assert _review_judge(settings) is None

    monkeypatch.setattr(
        "media_quotes.cli.maintenance.make_judge", lambda _s: "judge", raising=False
    )
    assert _review_judge(settings) == "judge"


def test_review_list_includes_ai_judge_suggestion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings, _path = _write_queue(tmp_path, [_flag("Q-L")])
    _install_judge(monkeypatch)
    assert _do_review(settings, action="list") == EXIT_OK
    items = json.loads(capsys.readouterr().out)
    assert items[0]["ai_judge"]["verdict"] == "confirmed"

    monkeypatch.setattr("media_quotes.cli.maintenance._judge_suggestions", lambda *_args: {})
    assert _do_review(settings, action="list") == EXIT_OK
    assert "ai_judge" not in json.loads(capsys.readouterr().out)[0]


def test_review_decide_in_decision_mode_uses_judge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings, path = _write_queue(tmp_path, [_flag("Q-A"), _flag("Q-B")])
    calls = _install_judge(monkeypatch, mode="decision", verdict="rejected")
    assert _do_review(settings, action="decide", quote_id="Q-A") == EXIT_OK
    assert len(calls) == 1  # only the flag being decided is sent to the judge

    flags = json.loads(path.read_text(encoding="utf-8"))["flags"]
    chosen = next(item for item in flags if item["evidence"]["old_quote_id"] == "Q-A")
    other = next(item for item in flags if item["evidence"]["old_quote_id"] == "Q-B")
    assert chosen["state"] == "rejected"
    assert chosen["reviewer"] == "ai-judge"
    assert chosen["reason_code"] == "ai-judge"
    assert "[ai-judge:ai-judge]" in chosen["evidence"]["rationale"]
    assert other["state"] == "pending"


def test_review_decide_advisory_prints_suggestion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings, path = _write_queue(tmp_path, [_flag("Q-ADV")])
    _install_judge(monkeypatch, mode="advisory", verdict="rejected")
    assert _do_review(settings, action="decide", quote_id="Q-ADV", verdict="confirmed") == EXIT_OK
    out = capsys.readouterr().out
    assert "ai-judge advisory:" in out
    assert json.loads(path.read_text(encoding="utf-8"))["flags"][0]["state"] == "confirmed"


def test_review_decide_error_paths(tmp_path: Path) -> None:
    settings, path = _write_queue(tmp_path, [])
    with pytest.raises(ConfigError, match="unknown review action"):
        _do_review(settings, action="nonsense")  # type: ignore[arg-type]
    with pytest.raises(ConfigError, match="--quote-id"):
        _do_review(settings, action="decide", quote_id=None)
    assert _do_review(settings, action="decide", quote_id="Q-MISSING") == EXIT_FAILURE

    path.write_text(
        json.dumps({"flags": [_flag("Q-DONE", state="confirmed").model_dump(mode="json")]}),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid verdict"):
        _do_review(settings, action="decide", quote_id="Q-DONE", verdict="bogus")  # type: ignore[arg-type]
    with pytest.raises(ConfigError):
        _do_review(settings, action="decide", quote_id="Q-DONE", verdict="rejected")


def test_review_seed_new_and_existing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings, path = _write_queue(tmp_path, [])
    assert _do_review(settings, action="seed", quote_id="Q-SEED") == EXIT_OK
    assert "review flag seeded: Q-SEED -> pending" in capsys.readouterr().out
    assert (
        json.loads(path.read_text(encoding="utf-8"))["flags"][0]["evidence"]["old_quote_id"]
        == "Q-SEED"
    )

    assert _do_review(settings, action="seed", quote_id="Q-SEED") == EXIT_OK
    assert "already exists: Q-SEED" in capsys.readouterr().out


def test_review_decide_persists_flag_when_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings, _path = _write_queue(tmp_path, [_flag("Q-P")])
    persisted: list[list[ObsolescenceFlag]] = []
    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _session)
    monkeypatch.setattr(
        "media_quotes.db.repository.persist_obsolescence_flags",
        lambda _session, flags: persisted.append(flags),
        raising=False,
    )
    live = settings.model_copy(update={"persist_to_postgres": True})
    assert _do_review(live, action="decide", quote_id="Q-P", verdict="confirmed") == EXIT_OK
    assert len(persisted) == 1


class _Rows:
    def __init__(self, values: list[str]) -> None:
        self.values = values

    def scalars(self) -> _Rows:
        return self

    def all(self) -> list[str]:
        return self.values


class _SqlSession:
    def execute(self, _statement: object) -> _Rows:
        return _Rows(["art-1.json", "art-2.json", ""])


@contextmanager
def _rows_session(_settings: Settings) -> Iterator[_SqlSession]:
    yield _SqlSession()


def _broken_session(_settings: Settings) -> object:
    raise OSError("db down")


def _install_prune(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "media_quotes.governance.blob_prune.load_tombstones",
        lambda _path: {"digests": []},
        raising=False,
    )

    def prune(
        settings: Settings,
        *,
        today: date,
        tombstones: dict[str, Any],
        dry_run: bool,
        referenced: frozenset[str],
    ) -> dict[str, Any]:
        calls.append({"dry_run": dry_run, "referenced": referenced, "today": today})
        return {"deleted": [], "dry_run": dry_run}

    monkeypatch.setattr("media_quotes.governance.blob_prune.prune_blobs", prune, raising=False)
    return calls


def test_blob_prune_all_guards_and_reference_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _install_prune(monkeypatch)
    tombstones = tmp_path / "tombstones.json"
    offline = settings_for(tmp_path)

    assert _do_blob_prune(offline, tombstones_path=tombstones, execute=False) == EXIT_OK
    assert calls[-1]["dry_run"] is True
    assert calls[-1]["referenced"] == frozenset()

    assert _do_blob_prune(offline, tombstones_path=tombstones, execute=True) == EXIT_FAILURE
    assert "ack-no-references" in capsys.readouterr().err

    assert (
        _do_blob_prune(
            offline, tombstones_path=tombstones, execute=True, acknowledge_unverified=True
        )
        == EXIT_OK
    )
    assert calls[-1]["dry_run"] is False

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _rows_session)
    live = settings_for(tmp_path, persist_to_postgres=True)
    assert _do_blob_prune(live, tombstones_path=tombstones, execute=False) == EXIT_OK
    assert calls[-1]["referenced"] == frozenset({"art-1", "art-2"})

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _broken_session)
    assert _do_blob_prune(live, tombstones_path=tombstones, execute=True) == EXIT_FAILURE
    assert "refusing to prune" in capsys.readouterr().err
    assert len(calls) == 3


def test_retention_offline_dry_run_and_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    offline = settings_for(tmp_path)
    assert _do_retention(offline, dry_run=True) == EXIT_OK
    assert "no detach plan is fabricated" in capsys.readouterr().out
    assert _do_retention(offline, dry_run=False) == EXIT_OK
    assert "Live retention job is not available" in capsys.readouterr().out

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _rows_session)
    monkeypatch.setattr(
        "media_quotes.db.repository.audit_partition_health",
        lambda _session: {
            "partition_months": [date(2026, 10, 1)],
            "default_partition_rows": 0,
            "default_partition_months": [],
        },
        raising=False,
    )
    monkeypatch.setattr(
        "media_quotes.db.repository.measure_longest_transaction_seconds",
        lambda _session: 0.0,
        raising=False,
    )
    monkeypatch.setattr(
        "media_quotes.db.repository.measure_index_bloat_ratio",
        lambda _session: 0.10,
        raising=False,
    )
    live = settings_for(tmp_path, persist_to_postgres=True, report_date=date(2026, 11, 19))
    assert _do_retention(live, dry_run=False) == EXIT_OK
    out = capsys.readouterr().out
    assert "Observed 1 physical audit partition(s) in Postgres." in out
    report = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert report["partition_months_observed"] is True


def _export_row(content_hash: str) -> dict[str, Any]:
    return {
        "quote_id": "Q-20261118-0001",
        "quote_text_original": "Valid quote text here.",
        "quote_html": "",
        "quote_text_en": "",
        "source_id": "reuters",
        "source_name": "Reuters",
        "publication_name": "Reuters fixture",
        "source_tier": 1,
        "source_country_region": "Global",
        "source_type": "independent",
        "rights_status": "blocked",
        "access_mode": "scraped_prohibited",
        "license_reference": "",
        "discovery_method": "sitemap",
        "claim_only": False,
        "original_reporting_flag": "first-hand",
        "source_language": "en",
        "publication_date": "2026-11-18",
        "article_name": "Test article",
        "article_author": "Reporter",
        "article_url": "https://example.com/test",
        "extraction_date": "2026-11-18T12:00:00Z",
        "section_id": "war_intensity",
        "is_obsolete": False,
        "obsolete_reason": "",
        "content_hash": content_hash,
        "verification": {
            "verbatim_match": True,
            "metadata_verified": True,
            "method": "nfc_exact_span_v1",
            "verified_at": "2026-11-18T12:00:00Z",
        },
        "notes": "",
    }


def _write_export(path: Path, *, content_hash: str = "a" * 64) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_export_row(content_hash)) + "\n", encoding="utf-8")
    return path


def test_restore_drill_auto_reference_uses_requested_dated_export(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    root = settings.export_dir / "fixtures"
    current = _write_export(root / "quotes-2026-11-19.jsonl")
    reference = _write_export(root / "quotes-2026-11-18.jsonl")
    assert _do_restore_drill(settings) == EXIT_OK
    out = capsys.readouterr().out
    assert "PASS" in out
    assert str(current) in out and str(reference) in out


def test_restore_drill_with_existing_current_and_explicit_reference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    root = settings.export_dir / "fixtures"
    current = _write_export(root / "quotes-2026-11-19.jsonl")
    reference = _write_export(root / "quotes-2026-11-18.jsonl")
    assert _do_restore_drill(settings, reference=reference) == EXIT_OK
    out = capsys.readouterr().out
    assert "PASS" in out
    assert str(current) in out


def test_restore_drill_falls_back_to_newest_exports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _do_restore_drill(settings_for(tmp_path)) == EXIT_FAILURE
    assert "requires two exports" in capsys.readouterr().out

    settings = settings_for(tmp_path, report_date=date(2026, 11, 27))
    root = settings.export_dir / "fixtures"
    current = _write_export(root / "quotes-2026-11-19.jsonl")
    reference = _write_export(root / "quotes-2026-11-18.jsonl")
    assert _do_restore_drill(settings) == EXIT_OK
    out = capsys.readouterr().out
    assert "PASS" in out
    assert str(current) in out and str(reference) in out

    # A distinct, explicit reference still falls through to the integrity check.
    assert _do_restore_drill(settings, reference=reference) == EXIT_OK
    assert "PASS" in capsys.readouterr().out

    assert _do_restore_drill(settings, reference=current) == EXIT_FAILURE
    assert "missing export" in capsys.readouterr().out


def test_restore_drill_reports_missing_and_changed_exports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = settings_for(tmp_path, report_date=date(2026, 11, 19))
    root = settings.export_dir / "fixtures"
    _write_export(root / "quotes-2026-11-19.jsonl")
    assert _do_restore_drill(settings, reference=root / "quotes-absent.jsonl") == EXIT_FAILURE
    assert "missing export" in capsys.readouterr().out

    reference = _write_export(root / "quotes-2026-11-18.jsonl", content_hash="c" * 64)
    assert _do_restore_drill(settings, reference=reference) == EXIT_FAILURE
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "hash_changed:Q-20261118-0001" in out


class _FakeResult:
    def __init__(
        self, *, scalar: int = 0, rows: list[str] | None = None, rowcount: int = 0
    ) -> None:
        self.scalar_value = scalar
        self.rows = rows or []
        self.rowcount = rowcount

    def scalar(self) -> int:
        return self.scalar_value

    def scalars(self) -> _Rows:
        return _Rows(self.rows)


class _PurgeSqlSession:
    def __init__(self, counts: dict[str, int], ids: list[str]) -> None:
        self.counts = dict(counts)
        self.ids = list(ids)
        self.statements: list[str] = []
        self.commits = 0

    def execute(self, statement: object) -> _FakeResult:
        sql = str(statement)
        self.statements.append(sql)
        for name, count_sql in _FIXTURE_COUNT_SQL.items():
            if sql == count_sql:
                return _FakeResult(scalar=self.counts[name])
        if sql == _FIXTURE_IDS_SQL:
            return _FakeResult(rows=self.ids)
        for name, delete_sql in _FIXTURE_DELETE_SQL:
            if sql == delete_sql:
                return _FakeResult(rowcount=self.counts[name])
        raise AssertionError(f"unexpected SQL: {sql}")

    def commit(self) -> None:
        self.commits += 1


class _CypherSummary:
    notifications: tuple[object, ...] = ()


class _CypherResult:
    def __init__(self, rows: list[dict[str, int]]) -> None:
        self.rows = rows

    def data(self) -> list[dict[str, int]]:
        return self.rows

    def consume(self) -> _CypherSummary:
        return _CypherSummary()  # no ERROR notifications: write completed cleanly


class _GraphSession:
    def __init__(self, count: int) -> None:
        self.count = count
        self.statements: list[tuple[str, dict[str, Any]]] = []

    def run(self, cypher: str, **params: Any) -> _CypherResult:
        self.statements.append((cypher, params))
        return _CypherResult([] if "DETACH DELETE" in cypher else [{"count": self.count}])

    def close(self) -> None:
        return None


class _Driver:
    def __init__(self, session: _GraphSession) -> None:
        self.session_obj = session
        self.closed = False

    def session(self, database: str | None = None) -> _GraphSession:
        return self.session_obj

    def close(self) -> None:
        self.closed = True


COUNTS = {
    "quotes": 3,
    "articles": 2,
    "quote_classifications": 4,
    "obsolescence_flags": 1,
    "digests": 2,
}
IDS = ["Q-1", "Q-2", "Q-3"]


def _graph_settings(tmp_path: Path) -> Settings:
    return settings_for(
        tmp_path,
        persist_to_postgres=True,
        sync_to_neo4j=True,
        neo4j_password=SecretStr("secret"),
    )


def _install_purge(
    monkeypatch: pytest.MonkeyPatch,
    *,
    counts: dict[str, int] | None = None,
    ids: list[str] | None = None,
) -> tuple[_PurgeSqlSession, _GraphSession, _Driver]:
    sql = _PurgeSqlSession(
        counts if counts is not None else COUNTS, ids if ids is not None else IDS
    )
    graph = _GraphSession(3)
    driver = _Driver(graph)

    @contextmanager
    def fake_session(_settings: Settings) -> Iterator[_PurgeSqlSession]:
        yield sql

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", fake_session)
    monkeypatch.setattr("media_quotes.graph.get_driver", lambda _settings: driver)
    return sql, graph, driver


def test_purge_fixtures_plan_and_execute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sql, graph, driver = _install_purge(monkeypatch)
    settings = _graph_settings(tmp_path)

    assert _do_purge_fixtures(settings, execute=False) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "ok" and report["neo4j"] == "ok"
    assert report["planned"] == {**COUNTS, "neo4j_quotes": 3}
    assert sql.commits == 0
    assert not any("DETACH DELETE" in cypher for cypher, _ in graph.statements)

    assert _do_purge_fixtures(settings, execute=True) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["deleted"] == report["planned"]
    assert sql.commits == 1
    assert [s for s in sql.statements if s.startswith("DELETE FROM")] == [
        statement for _, statement in _FIXTURE_DELETE_SQL
    ]
    assert any(
        cypher == _NEO4J_DELETE_CYPHER and params["ids"] == IDS
        for cypher, params in graph.statements
        if "DETACH DELETE" in cypher
    )
    assert driver.closed is True


def test_purge_fixtures_unavailable_services_and_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    offline = settings_for(tmp_path)
    assert _do_purge_fixtures(offline, execute=False) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "unavailable" and report["neo4j"] == "unavailable"
    assert any("SYNC_TO_NEO4J is false" in issue for issue in report["issues"])
    assert _do_purge_fixtures(offline, execute=True) == EXIT_FAILURE
    capsys.readouterr()

    monkeypatch.setattr("media_quotes.pipeline.default_session_context", _broken_session)
    assert _do_purge_fixtures(_graph_settings(tmp_path), execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "unavailable" and report["neo4j"] == "unavailable"
    assert all(value == 0 for value in report["deleted"].values())

    _sql, _graph, _driver = _install_purge(monkeypatch)

    def no_driver(_settings: Settings) -> object:
        raise RuntimeError("neo4j extra missing")

    monkeypatch.setattr("media_quotes.graph.get_driver", no_driver)
    # Postgres purge succeeded, but a required Neo4j driver is unavailable: fail closed.
    assert _do_purge_fixtures(_graph_settings(tmp_path), execute=True) == EXIT_FAILURE
    report = json.loads(capsys.readouterr().out)
    assert report["postgres"] == "ok" and report["neo4j"] == "unavailable"
    assert any("neo4j extra missing" in issue for issue in report["issues"])
