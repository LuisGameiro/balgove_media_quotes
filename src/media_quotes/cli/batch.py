"""Cost-capped OpenRouter batch backfill command (dry-run by default)."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..ai.llm_live import LLMRequest, contains_instruction_override, is_refusal_text
from ..batch import (
    batch_payload,
    build_batch_requests,
    custom_id,
    validate_batch_size,
    write_batch_file,
)
from ..batch_runner import OpenRouterBatchClient
from ..config import Settings
from ..exceptions import ConfigError
from ..risk_controls.budget import budget_gate
from ..risk_controls.models import BackfillEstimate
from .common import _PRICE_PER_CALL, EXIT_FAILURE, EXIT_OK

# Decision types whose cached output must be a JSON object, never free-form prose.
_STRUCTURED_DECISION_TYPES = frozenset({"judge", "translation", "data-audit"})
_BAD_FINISH_REASONS = frozenset({"content_filter", "length", "incomplete"})


def _load_requests(path: Path) -> list[LLMRequest]:
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ConfigError("batch requests file must be a JSON array of LLMRequest objects")
    return [LLMRequest.model_validate(item) for item in payload]


def _extract_text(result: dict[str, Any]) -> str | None:
    """Pull output text from an inlined OpenRouter batch result; reject errors and refusals."""
    if not isinstance(result, dict) or result.get("error") is not None:
        return None
    response = result.get("response")
    if not isinstance(response, dict):
        return None
    status_code = response.get("status_code")
    if status_code is not None and status_code != 200:
        return None
    body = response.get("body")
    if not isinstance(body, dict) or body.get("error"):
        return None
    if body.get("refusal") or body.get("finish_reason") in _BAD_FINISH_REASONS:
        return None
    status = body.get("status")
    if status is not None and status not in {"completed", "success"}:
        return None
    if body.get("incomplete_details"):
        return None

    # Responses API (the default endpoint): output[].content[].text.
    pieces: list[str] = []
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text":
                text = part.get("text")
                if isinstance(text, str):
                    pieces.append(text)
    if pieces:
        return "".join(pieces)
    # Chat Completions shape, for operators who override BATCH_ENDPOINT.
    text = body.get("output_text")
    if isinstance(text, str):
        return str(text)
    choices = body.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        choice = choices[0]
        if choice.get("finish_reason") in _BAD_FINISH_REASONS:
            return None
        message = choice.get("message")
        if isinstance(message, dict):
            if message.get("refusal"):
                return None
            content = message.get("content")
            if isinstance(content, str):
                return str(content)
    return None


def _response_identity(result: dict[str, Any]) -> tuple[str, str]:
    """Read the provider's model and response id from one batch result."""
    response = result.get("response") if isinstance(result, dict) else None
    body = response.get("body") if isinstance(response, dict) else None
    model = str(body.get("model") or "") if isinstance(body, dict) else ""
    response_id = str(
        result.get("id") or (response.get("id") if isinstance(response, dict) else "") or ""
    )
    return model, response_id


def _require_matching_model(requests: list[LLMRequest], model: str) -> None:
    """Cache keys encode the model, so a batch must run under that same model."""
    if model.strip().lower() in {"", "unset", "latest", "null", "none"}:
        raise ConfigError("BATCH_MODEL_SNAPSHOT must be pinned before applying a batch")
    if any(item.model_snapshot != model for item in requests):
        raise ConfigError(
            "every request model_snapshot must equal BATCH_MODEL_SNAPSHOT; "
            "rebuild the requests file with the batch model"
        )


def _apply_results(
    settings: Settings,
    results: list[dict[str, Any]],
    requests: list[LLMRequest],
) -> tuple[int, int, int]:
    from ..ai.llm_cache import _ENVELOPE
    from ..db.repository import DecisionCacheEntry, upsert_decision_cache
    from ..pipeline import default_session_context

    by_cache_key = {custom_id(item.cache_key): item for item in requests}
    applied = 0
    unmatched = 0
    failed = 0
    with default_session_context(settings) as session:
        for result in results:
            request = by_cache_key.get(str(result.get("custom_id") or ""))
            text = _extract_text(result)
            if request is None:
                unmatched += 1
                continue
            if text is None:
                failed += 1  # failed/refused/unusable provider result
                continue
            model, response_id = _response_identity(result)
            if model != request.model_snapshot:
                unmatched += 1
                continue  # never cache output whose model identity is absent or mismatched
            if contains_instruction_override(text) or is_refusal_text(text):
                failed += 1  # never cache a refusal or an injected instruction
                continue
            if request.decision_type.lower() in _STRUCTURED_DECISION_TYPES:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    failed += 1  # prose is not a structured decision
                    continue
                if not isinstance(payload, dict):
                    failed += 1
                    continue
            entry = DecisionCacheEntry(
                cache_key=request.cache_key,
                model_snapshot=request.model_snapshot,
                prompt_version=request.prompt_version,
                schema_hash=request.schema_hash,
                input_hash=request.input_hash,
                output={
                    _ENVELOPE: {
                        "output": {"text": text},
                        "refusal": False,
                        "incomplete": False,
                        "provider_response_id": response_id,
                    }
                },
            )
            upsert_decision_cache(session, entry, commit=False)
            applied += 1
        session.commit()
    return applied, unmatched, failed


def _do_batch(
    settings: Settings,
    *,
    requests_path: Path,
    max_cost: float | None,
    execute: bool,
    status_id: str | None,
    dry_run: bool,
    apply: bool = False,
) -> int:
    if status_id:
        if apply and (dry_run or not execute):
            raise ConfigError("batch --apply requires --execute (dry-run cannot write)")
        client = OpenRouterBatchClient(settings)
        try:
            job = client.status(status_id)
        finally:
            client.close()
        print(json.dumps(asdict(job), ensure_ascii=False, sort_keys=True, indent=2))
        if apply:
            if not settings.persist_to_postgres:
                raise ConfigError(
                    "PERSIST_TO_POSTGRES must be true to apply batch results to Postgres"
                )
            if job.status == "completed":
                requests = _load_requests(requests_path)
                _require_matching_model(requests, settings.batch_model_snapshot)
                applied, unmatched, failed = _apply_results(settings, job.results, requests)
                from ..db.repository import finish_pipeline_run, start_pipeline_run
                from ..pipeline import default_session_context

                failures = unmatched + failed
                stats = {"applied": applied, "unmatched": unmatched, "failed": failed}
                run_id = f"batch-{status_id}"
                with default_session_context(settings) as session:
                    start_pipeline_run(
                        session,
                        run_id=run_id,
                        pipeline="mq-batch",
                        partition_date=settings.report_date,
                        stats=stats,
                        commit=False,
                    )
                    finish_pipeline_run(
                        session,
                        run_id=run_id,
                        status="failed" if failures else "succeeded",
                        stats=stats,
                    )
                print(f"Applied {applied} batch result(s) to decision_cache.")
                if failures:
                    print(
                        f"warning: {failed} failed/refused/unusable and {unmatched} unmatched "
                        "batch result(s) were not applied",
                        file=sys.stderr,
                    )
                    return EXIT_FAILURE
        return EXIT_OK if job.status == "completed" else EXIT_FAILURE

    if dry_run or not execute:
        requests = _load_requests(requests_path)
        batch_requests, _mapping = build_batch_requests(
            requests,
            model=settings.batch_model_snapshot or "unset",
            endpoint=settings.batch_endpoint,
        )
        payload = batch_payload(
            batch_requests,
            model=settings.batch_model_snapshot or "unset",
            endpoint=settings.batch_endpoint,
        )
        size = validate_batch_size(payload)
        estimate = BackfillEstimate(
            articles=len(requests),
            calls=len(requests),
            cost=round(len(requests) * _PRICE_PER_CALL, 4),
            duration_hours=0.0,
        )
        note = (
            budget_gate(estimate, max_cost)
            if max_cost is not None
            else "no estimated-cost ceiling supplied"
        )
        print(
            json.dumps(
                {
                    "requests": len(requests),
                    "payload_bytes": size,
                    "estimated_cost": estimate.cost,
                    "budget": note,
                    "endpoint": settings.batch_endpoint,
                    "model": settings.batch_model_snapshot,
                    "dry_run": True,
                },
                indent=2,
                sort_keys=True,
            )
        )
        out = requests_path.with_suffix(".batch.json")
        write_batch_file(payload, out)
        print(f"Batch request written to {out}; no network call made.")
        return EXIT_OK

    if not settings.batch_model_snapshot:
        raise ConfigError("BATCH_MODEL_SNAPSHOT must be pinned before submitting a batch")
    if max_cost is None:
        raise ConfigError("--max-cost is required to submit a batch")

    requests = _load_requests(requests_path)
    _require_matching_model(requests, settings.batch_model_snapshot)
    batch_requests, _mapping = build_batch_requests(
        requests, model=settings.batch_model_snapshot, endpoint=settings.batch_endpoint
    )
    payload = batch_payload(
        batch_requests,
        model=settings.batch_model_snapshot,
        endpoint=settings.batch_endpoint,
    )
    validate_batch_size(payload)
    estimate = BackfillEstimate(
        articles=len(requests),
        calls=len(requests),
        cost=round(len(requests) * _PRICE_PER_CALL, 4),
        duration_hours=0.0,
    )
    budget_gate(estimate, max_cost)
    print(
        "warning: --max-cost checks a flat estimated-cost ceiling only; "
        "it cannot cap provider spend.",
        file=sys.stderr,
    )

    client = OpenRouterBatchClient(settings)
    try:
        batch_id = client.submit(payload)
    finally:
        client.close()

    print(f"Submitted batch {batch_id}; poll with `mq batch --status {batch_id}`.")

    if settings.persist_to_postgres:
        run_id = f"batch-{batch_id}"
        from ..db.repository import finish_pipeline_run, start_pipeline_run
        from ..pipeline import default_session_context

        submit_stats: dict[str, Any] = {
            "batch_id": batch_id,
            "requests": len(requests),
            "estimated_cost": estimate.cost,
            "max_cost": max_cost,
        }
        with default_session_context(settings) as session:
            start_pipeline_run(
                session,
                run_id=run_id,
                pipeline="mq-batch",
                partition_date=settings.report_date,
                stats=submit_stats,
                commit=False,
            )
            finish_pipeline_run(session, run_id=run_id, status="succeeded", stats=submit_stats)
    return EXIT_OK
