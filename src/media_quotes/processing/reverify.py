"""Re-verify stored quote exports against stored evidence only (never refetch).

Quotes that cannot be re-proved are quarantined, never deleted. The command plans by
default and writes only with ``execute=True``; derived artifacts are regenerated from the
surviving records so stale text cannot remain visible.
"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from ..adapters.html_extractor import parse_newspaper_html
from ..adapters.quote_extractor import (
    extract_quotes,
    normalise_speaker_name,
    valid_speaker_name,
)
from ..cli.common import (
    _digest_path,
    _load_registry,
    _load_topic_pack,
    _window,
    load_review_flags,
)
from ..config import DEFAULT_TOPIC_ID, Settings
from ..context_pack import build_context_pack
from ..db.repository import apply_reverification_to_postgres
from ..enums import AcquisitionProvenance
from ..graph import get_driver, graph_session
from ..graph.sync import delete_quote_ids_from_graph, project_records_to_graph
from ..models import ExportQuoteRecord, QuoteCandidate, VerificationRecord, VerificationResult
from ..pipeline import _LIVE_NOTICE, default_session_context
from ..registry import SourceRegistryRow
from ..text_utils import _SMART_MAP, exact_span_match, normalise_text
from .curation import review_badge
from .digest import write_digest
from .export import atomic_write_text, write_jsonl
from .verification_stages import verify_pipeline

_DATE_NAME = re.compile(r"^quotes-(\d{4}-\d{2}-\d{2})$")
_POSTGRES_SQL = (
    "SELECT a.extracted_text, q.char_start, q.char_end "
    "FROM quotes AS q JOIN articles AS a ON a.article_id = q.article_id "
    "WHERE q.canonical_quote_id = :quote_id"
)
_BLOB_SUFFIXES = (".html", ".htm", ".txt", ".json", ".xml", ".md")
_METHOD = "reverify_v1"


@dataclass(frozen=True, slots=True)
class ExportContext:
    path: Path
    report_date: date
    topic_id: str
    provenance: AcquisitionProvenance
    scope: str | None


@dataclass(frozen=True, slots=True)
class QuarantineEntry:
    quote_id: str
    reason: str
    raw: str


@dataclass(frozen=True, slots=True)
class Evidence:
    text: str
    offsets: tuple[tuple[int, int], ...]


@dataclass(slots=True)
class FilePlan:
    context: ExportContext
    kept: list[ExportQuoteRecord] = field(default_factory=list)
    repaired: list[ExportQuoteRecord] = field(default_factory=list)
    output: list[ExportQuoteRecord] = field(default_factory=list)
    quarantined: list[QuarantineEntry] = field(default_factory=list)
    skipped_fixture: int = 0


@dataclass(slots=True)
class ReverifyResult:
    execute: bool
    run_id: str
    files_scanned: int = 0
    files_skipped: int = 0
    kept: int = 0
    repaired: int = 0
    quarantined: int = 0
    skipped_fixture: int = 0
    schema_invalid: int = 0
    evidence_missing: int = 0
    backups: list[str] = field(default_factory=list)
    quarantine_files: list[str] = field(default_factory=list)
    digests: list[str] = field(default_factory=list)
    context_packs: list[str] = field(default_factory=list)
    postgres: str = "skipped"
    graph: str = "skipped"
    status: str = "planned"
    last_successful_stage: str = ""
    failed_stage: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return (
            self.status != "failed"
            and self.quarantined == 0
            and self.schema_invalid == 0
            and self.evidence_missing == 0
        )

    def as_dict(self) -> dict[str, Any]:
        payload = {
            "command": "maintenance reverify",
            "execute": self.execute,
            "run_id": self.run_id,
            "status": self.status,
            "files_scanned": self.files_scanned,
            "files_skipped": self.files_skipped,
            "kept": self.kept,
            "repaired": self.repaired,
            "quarantined": self.quarantined,
            "skipped_fixture": self.skipped_fixture,
            "schema_invalid": self.schema_invalid,
            "evidence_missing": self.evidence_missing,
            "backups": self.backups,
            "quarantine_files": self.quarantine_files,
            "digests": self.digests,
            "context_packs": self.context_packs,
            "postgres": self.postgres,
            "graph": self.graph,
            "last_successful_stage": self.last_successful_stage,
            "failed_stage": self.failed_stage,
            "error": self.error,
        }
        return payload


def _run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"reverify-{stamp}-{uuid5(NAMESPACE_URL, stamp).hex[:6]}"


def _fold_with_index(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Fold NFC/smart quotes/dashes/whitespace while keeping raw offsets for every output char."""
    clusters: list[tuple[int, int]] = []
    start = 0
    for position, char in enumerate(text):
        if (
            position
            and not unicodedata.combining(char)
            and not unicodedata.category(char).startswith("M")
        ):
            clusters.append((start, position))
            start = position
    if text:
        clusters.append((start, len(text)))

    folded: list[str] = []
    spans: list[tuple[int, int]] = []
    for start, end in clusters:
        normalised = unicodedata.normalize("NFC", text[start:end]).translate(_SMART_MAP)
        for char in normalised:
            folded.append(char)
            spans.append((start, end))

    chars: list[str] = []
    positions: list[tuple[int, int]] = []
    pending_space = False
    for char, span in zip(folded, spans, strict=False):
        if char.isspace():
            if pending_space:
                continue
            pending_space = True
            char = " "
        else:
            pending_space = False
        chars.append(char)
        positions.append(span)
    normalised = "".join(chars)
    lead = len(normalised) - len(normalised.lstrip())
    tail = len(normalised) - len(normalised.rstrip()) if normalised.strip() else 0
    end = len(normalised) - tail
    return normalised[lead:end], positions[lead:end]


def _occurrences(text: str, quote: str) -> list[tuple[int, int]]:
    """Every raw-text span whose folded form equals the folded quote."""
    folded, positions = _fold_with_index(text)
    needle = normalise_text(quote)
    if not needle:
        return []
    found: list[tuple[int, int]] = []
    at = 0
    while True:
        hit = folded.find(needle, at)
        if hit < 0:
            return found
        start = positions[hit][0]
        end = positions[hit + len(needle) - 1][1]
        if end > start:
            found.append((start, end))
        at = hit + 1


def _discover(settings: Settings) -> tuple[list[Path], int]:
    files: list[Path] = []
    skipped = 0
    for path in sorted(settings.export_dir.rglob("quotes-*.jsonl")):
        relative = path.relative_to(settings.export_dir)
        if "fixtures" in relative.parts:
            skipped += 1
            continue
        if not path.is_file() or not _DATE_NAME.fullmatch(path.stem):
            skipped += 1
            continue
        files.append(path)
    return files, skipped


def _export_context(path: Path, export_dir: Path) -> ExportContext:
    parts = list(path.relative_to(export_dir).parts[:-1])
    scope: str | None = None
    if parts and parts[0] == "runs":
        scope = parts[1] if len(parts) > 1 else None
        parts = parts[2:]
    topic_id = parts[0] if parts else DEFAULT_TOPIC_ID
    match = _DATE_NAME.fullmatch(path.stem)
    if match is None:  # discovery validates this; keep direct callers fail-closed too
        raise ValueError(f"invalid quote export filename: {path.name}")
    report_date = date.fromisoformat(match.group(1))
    return ExportContext(path, report_date, topic_id, "live_feed", scope)


def _parse_line(raw: str) -> ExportQuoteRecord | None:
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return None
        return ExportQuoteRecord.model_validate(payload)
    except (ValueError, TypeError):
        return None


def _raw_quote_id(raw: str) -> str:
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return ""
    if isinstance(payload, dict) and isinstance(payload.get("quote_id"), str):
        return str(payload["quote_id"])
    return ""


def _postgres_evidence(
    settings: Settings, quote_id: str, session: Any | None = None
) -> tuple[str, int, int] | None:
    if not settings.persist_to_postgres:
        return None
    from sqlalchemy import text

    if session is None:
        with default_session_context(settings) as opened:
            return _postgres_evidence(settings, quote_id, opened)
    row = session.execute(text(_POSTGRES_SQL), {"quote_id": quote_id}).first()
    if not row or not row[0] or row[1] is None or row[2] is None:
        return None
    return str(row[0]), int(row[1]), int(row[2])


def _postgres_evidence_batch(
    settings: Settings,
    quote_ids: set[str],
    session: Any,
) -> dict[str, tuple[str, int, int] | None]:
    """Load evidence for many quotes in one query instead of one query per quote."""
    if not settings.persist_to_postgres or not quote_ids:
        return {}
    from sqlalchemy import select

    from ..db.tables import articles_table, quotes_table

    rows = session.execute(
        select(
            quotes_table.c.canonical_quote_id,
            articles_table.c.extracted_text,
            quotes_table.c.char_start,
            quotes_table.c.char_end,
        )
        .select_from(
            quotes_table.join(
                articles_table,
                quotes_table.c.article_id == articles_table.c.article_id,
            )
        )
        .where(quotes_table.c.canonical_quote_id.in_(quote_ids))
    ).all()
    found: dict[str, tuple[str, int, int] | None] = {quote_id: None for quote_id in quote_ids}
    for quote_id, text_value, start, end in rows:
        if text_value and start is not None and end is not None:
            found[str(quote_id)] = (str(text_value), int(start), int(end))
    return found


def _build_blob_index(settings: Settings) -> dict[str, dict[str, Path]]:
    """Index all meta sidecars once: {source_id: {article_url: blob_path}}."""
    index: dict[str, dict[str, Path]] = {}
    root = settings.blob_dir
    if not root.is_dir():
        return index
    for folder in sorted(path for path in root.iterdir() if path.is_dir()):
        urls: dict[str, Path] = {}
        for meta_path in sorted(folder.glob("*.meta")):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            url = str(
                meta.get("article_url") or meta.get("canonical_url") or meta.get("url") or ""
            ).strip()
            if not url or url in urls:
                continue
            for suffix in _BLOB_SUFFIXES:
                blob = folder / f"{meta_path.stem}{suffix}"
                if blob.is_file():
                    urls[url] = blob
                    break
        if urls:
            index[folder.name] = urls
    return index


def _blob_evidence(
    settings: Settings,
    record: ExportQuoteRecord,
    cache: dict[str, dict[str, Path]] | None = None,
) -> str | None:
    url = record.article_url
    if not url:
        return None
    index = cache if cache is not None else _build_blob_index(settings)
    blob = index.get(record.source_id, {}).get(url)
    if blob is None:
        return None
    try:
        raw = blob.read_bytes()
    except OSError:
        return None
    decoded = raw.decode("utf-8", errors="replace")
    if blob.suffix in {".html", ".htm", ".xml"}:
        parsed = parse_newspaper_html(decoded, source_url=url)
        text = str(parsed.get("article_text") or "")
    else:
        text = decoded
    return text or None


def _evidence_for(
    settings: Settings,
    record: ExportQuoteRecord,
    *,
    session: Any | None = None,
    blob_cache: dict[str, dict[str, Path]] | None = None,
    postgres_evidence: dict[str, tuple[str, int, int] | None] | None = None,
) -> Evidence | None:
    if postgres_evidence is not None:
        stored = postgres_evidence.get(record.quote_id)
    else:
        stored = (
            _postgres_evidence(settings, record.quote_id)
            if session is None
            else _postgres_evidence(settings, record.quote_id, session)
        )
    if stored is not None:
        text, start, end = stored
        offsets: list[tuple[int, int]] = []
        if exact_span_match(text, record.quote_text_original, start, end):
            offsets.append((start, end))
        offsets.extend(
            candidate
            for candidate in _occurrences(text, record.quote_text_original)
            if candidate not in offsets
        )
        if offsets:
            return Evidence(text, tuple(offsets))
    blob_text = _blob_evidence(settings, record, blob_cache)
    if blob_text is not None:
        offsets = _occurrences(blob_text, record.quote_text_original)
        if offsets:
            return Evidence(blob_text, tuple(offsets))
    return None


def _candidate(
    record: ExportQuoteRecord,
    start: int,
    end: int,
    *,
    speaker: str | None = None,
    attribution_span: str | None = None,
) -> QuoteCandidate:
    return QuoteCandidate(
        quote_text=record.quote_text_original,
        article_id=uuid5(NAMESPACE_URL, record.article_url or record.quote_id),
        char_start=start,
        char_end=end,
        speaker=record.speaker if speaker is None else speaker,
        attribution_span=attribution_span,
    )


@lru_cache(maxsize=512)
def _quotes_for_text(text: str) -> tuple[dict[str, Any], ...]:
    return tuple(extract_quotes(text))


def _recovered_candidates(
    record: ExportQuoteRecord, text: str, start: int, end: int
) -> Iterator[QuoteCandidate]:
    target = normalise_text(record.quote_text_original)
    for extracted in _quotes_for_text(text):
        if normalise_text(str(extracted.get("quote_text") or "")) != target:
            continue
        raw_speaker = str(extracted.get("speaker") or "").strip()
        if not raw_speaker:
            continue
        speaker = normalise_speaker_name(raw_speaker, text)
        if not valid_speaker_name(speaker):
            continue
        yield _candidate(
            record,
            start,
            end,
            speaker=speaker,
            attribution_span=str(extracted.get("attribution_span") or "") or None,
        )


def _verify_record(
    settings: Settings,
    record: ExportQuoteRecord,
    source: SourceRegistryRow,
    context: ExportContext,
    *,
    session: Any | None = None,
    blob_cache: dict[str, dict[str, Path]] | None = None,
    postgres_evidence: dict[str, tuple[str, int, int] | None] | None = None,
) -> tuple[str | None, ExportQuoteRecord | None]:
    policy_flags: dict[str, Any] = {
        "source_id": record.source_id,
        "claim_only": record.claim_only,
        "requires_translation": source.requires_translation,
        "original_reporting_flag": record.original_reporting_flag,
    }
    metadata = {
        "canonical_url": record.article_url,
        "title": record.article_name,
        "byline": record.article_author,
        "publication_date": record.publication_date,
    }
    window_start, window_end = _window(context.report_date, settings)
    evidence = _evidence_for(
        settings,
        record,
        session=session,
        blob_cache=blob_cache,
        postgres_evidence=postgres_evidence,
    )
    if evidence is None:
        return "evidence_missing", None
    now = datetime.now(UTC)
    last_reason = "evidence_missing"

    def verify(candidate: QuoteCandidate) -> Any:
        return verify_pipeline(
            [candidate],
            text=evidence.text,
            source_row=source,
            policy_flags=policy_flags,
            metadata=metadata,
            window_start=window_start,
            window_end=window_end,
            max_quote_words=settings.max_quote_words,
            now=now,
        )

    for start, end in evidence.offsets:
        candidate = _candidate(record, start, end)
        outcome = verify(candidate)
        if outcome.prefilter.rejected:
            last_reason = "prefilter: " + ", ".join(sorted(outcome.prefilter.rejected))
            continue
        result: VerificationResult | None = outcome.results[0] if outcome.results else None
        if result is not None and not result.checks.get("attribution_present", True):
            for recovered in _recovered_candidates(record, evidence.text, start, end):
                recovered_outcome = verify(recovered)
                if recovered_outcome.prefilter.rejected:
                    continue
                recovered_result = (
                    recovered_outcome.results[0] if recovered_outcome.results else None
                )
                if recovered_result is not None and recovered_result.status == "verified":
                    candidate = recovered
                    result = recovered_result
                    break
        if result is None or result.status != "verified":
            reasons = "; ".join(result.reasons) if result is not None else "no result"
            failed = (
                ", ".join(name for name, passed in result.checks.items() if not passed)
                if result is not None
                else "unknown"
            )
            last_reason = f"verification failed ({failed}): {reasons}"
            continue
        resolved = bool(result.checks.get("speaker_resolved"))
        speaker = (candidate.speaker or "") if resolved else ""
        updated = record.model_copy(update={"speaker": speaker, "speaker_resolved": resolved})
        verification = VerificationRecord(
            verbatim_match=bool(result.checks.get("span_match")),
            metadata_verified=bool(result.checks.get("metadata_non_empty")),
            method=_METHOD,
            verified_at=now,
        )
        return None, updated.model_copy(update={"verification": verification})
    return last_reason, None


def _plan_file(
    settings: Settings,
    path: Path,
    registry: Mapping[str, SourceRegistryRow],
    *,
    session: Any | None = None,
    blob_cache: dict[str, dict[str, Path]] | None = None,
    postgres_evidence: dict[str, tuple[str, int, int] | None] | None = None,
) -> FilePlan:
    context = _export_context(path, settings.export_dir)
    plan = FilePlan(context=context)
    provenance_known = False
    seen: set[str] = set()
    with path.open(encoding="utf-8", newline="\n") as handle:
        for raw in handle:
            raw = raw.rstrip("\r\n")
            if not raw.strip():
                continue
            record = _parse_line(raw)
            if record is None:
                plan.quarantined.append(QuarantineEntry(_raw_quote_id(raw), "schema_invalid", raw))
                continue
            if record.provenance == "fixture":
                plan.skipped_fixture += 1
                plan.output.append(record)
                continue
            if not provenance_known:
                plan.context = replace(plan.context, provenance=record.provenance)
                provenance_known = True
            normalised = normalise_text(record.quote_text_original)
            if normalised in seen:
                plan.quarantined.append(QuarantineEntry(record.quote_id, "duplicate", raw))
                continue
            source = registry.get(record.source_id)
            if source is None:
                plan.quarantined.append(
                    QuarantineEntry(record.quote_id, "source_not_registered", raw)
                )
                continue
            reason, repaired = _verify_record(
                settings,
                record,
                source,
                plan.context,
                session=session,
                blob_cache=blob_cache,
                postgres_evidence=postgres_evidence,
            )
            if reason is not None or repaired is None:
                plan.quarantined.append(
                    QuarantineEntry(record.quote_id, reason or "verification failed", raw)
                )
                continue
            seen.add(normalised)
            plan.kept.append(repaired)
            plan.repaired.append(repaired)
            plan.output.append(repaired)
    return plan


def _build_plans(settings: Settings) -> tuple[list[FilePlan], int]:
    files, skipped = _discover(settings)
    registry = {row.source_id: row for row in _load_registry(settings)}
    blob_cache = _build_blob_index(settings)
    if settings.persist_to_postgres:
        with default_session_context(settings) as session:
            quote_ids: set[str] = set()
            for path in files:
                with path.open(encoding="utf-8", newline="\n") as handle:
                    for raw in handle:
                        record = _parse_line(raw.rstrip("\r\n"))
                        if record is not None:
                            quote_ids.add(record.quote_id)
            postgres_evidence = _postgres_evidence_batch(settings, quote_ids, session)
            plans = [
                _plan_file(
                    settings,
                    path,
                    registry,
                    session=session,
                    blob_cache=blob_cache,
                    postgres_evidence=postgres_evidence,
                )
                for path in files
            ]
    else:
        plans = [_plan_file(settings, path, registry, blob_cache=blob_cache) for path in files]
    return plans, skipped


def _backups(settings: Settings, plans: Sequence[FilePlan], run_id: str) -> list[str]:
    paths: list[str] = []
    for plan in plans:
        path = plan.context.path
        backup = path.with_name(f"{path.name}.bak-{run_id}")
        shutil.copyfile(path, backup)
        paths.append(str(backup))
    return paths


def _quarantine_text(entries: Sequence[QuarantineEntry]) -> str:
    lines = [
        json.dumps(
            {"quote_id": entry.quote_id, "reason": entry.reason, "raw": entry.raw},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for entry in entries
    ]
    return "".join(f"{line}\n" for line in lines)


def _write_exports(plans: Sequence[FilePlan], run_id: str) -> list[str]:
    quarantine_paths: list[str] = []
    for plan in plans:
        context = plan.context
        if plan.quarantined:
            path = context.path.with_name(
                f"quarantine-{run_id}-{context.report_date.isoformat()}.jsonl"
            )
            atomic_write_text(path, _quarantine_text(plan.quarantined))
            quarantine_paths.append(str(path))
        write_jsonl(plan.output, context.path)
    return quarantine_paths


def _apply_postgres(settings: Settings, plans: Sequence[FilePlan], run_id: str) -> None:
    repaired = [record for plan in plans for record in plan.repaired]
    kept_ids = {record.quote_id for record in repaired}
    quarantined = {
        entry.quote_id: entry.reason
        for plan in plans
        for entry in plan.quarantined
        if entry.quote_id and entry.quote_id not in kept_ids
    }
    apply_reverification_to_postgres(
        settings, repaired=repaired, quarantined=quarantined, run_id=run_id
    )


def _regenerate(settings: Settings, plans: Sequence[FilePlan]) -> tuple[list[str], list[str]]:
    digests: list[str] = []
    contexts: list[str] = []
    for plan in plans:
        context = plan.context
        provenance = plan.context.provenance
        start, end = _window(context.report_date, settings)
        now = datetime.combine(context.report_date, time(12, 0), tzinfo=UTC)
        review_flags = load_review_flags(settings, provenance)
        review_badges: dict[str, str] = {}
        for flag in review_flags:
            badge = review_badge(flag, now=now)
            if badge:
                review_badges[flag.evidence.old_quote_id] = badge
        digest_path = _digest_path(
            settings,
            context.report_date,
            topic_id=context.topic_id if context.topic_id != DEFAULT_TOPIC_ID else None,
            provenance=provenance,
            scope=context.scope,
        )
        write_digest(
            plan.kept,
            report_date=context.report_date,
            window_start=start,
            window_end=end,
            out_path=digest_path,
            sections_csv=settings.sections_csv,
            topic_pack=_load_topic_pack(settings, context.topic_id),
            obsolescence_flags=review_flags,
            review_badges=review_badges,
            notice=_LIVE_NOTICE,
            now=now,
        )
        digests.append(str(digest_path))
        topic_id = plan.kept[0].topic_id if plan.kept else context.topic_id
        pack = build_context_pack(plan.kept, topic_id=topic_id)
        context_path = context.path.with_name(f"context-{context.report_date.isoformat()}.json")
        atomic_write_text(context_path, json.dumps(pack, ensure_ascii=False, indent=2) + "\n")
        contexts.append(str(context_path))
    return digests, contexts


def _delete_graph(settings: Settings, plans: Sequence[FilePlan]) -> bool:
    if not (settings.sync_to_neo4j and settings.neo4j_password_value):
        return False
    driver = get_driver(settings)
    try:
        with graph_session(driver, settings.neo4j_database) as session:
            quarantined_ids = [
                entry.quote_id for plan in plans for entry in plan.quarantined if entry.quote_id
            ]
            delete_quote_ids_from_graph(session, quarantined_ids)
    finally:
        driver.close()
    return True


def _project_graph(settings: Settings, plans: Sequence[FilePlan], run_id: str) -> bool:
    if not (settings.sync_to_neo4j and settings.neo4j_password_value):
        return False
    driver = get_driver(settings)
    try:
        with graph_session(driver, settings.neo4j_database) as session:
            for plan in plans:
                context = plan.context
                stats = project_records_to_graph(
                    plan.kept,
                    session,
                    allow_fixtures=False,
                    topic_id=context.topic_id,
                    provenance=str(context.provenance),
                    scope=context.scope or "reverify",
                    report_date=context.report_date,
                    run_id=run_id,
                )
                if stats.errors:
                    raise RuntimeError("graph projection failed: " + "; ".join(stats.errors))
    finally:
        driver.close()
    return True


def reverify(settings: Settings, *, execute: bool = False) -> ReverifyResult:
    """Plan (or execute) a stored-evidence re-verification of every dated export."""
    result = ReverifyResult(execute=execute, run_id=_run_id())
    stage = "discovery"
    try:
        plans, skipped = _build_plans(settings)
        result.files_scanned = len(plans)
        result.files_skipped = skipped
        result.kept = sum(len(plan.kept) for plan in plans)
        result.repaired = sum(len(plan.repaired) for plan in plans)
        result.quarantined = sum(len(plan.quarantined) for plan in plans)
        result.skipped_fixture = sum(plan.skipped_fixture for plan in plans)
        result.schema_invalid = sum(
            1 for plan in plans for entry in plan.quarantined if entry.reason == "schema_invalid"
        )
        result.evidence_missing = sum(
            1 for plan in plans for entry in plan.quarantined if entry.reason == "evidence_missing"
        )
        result.last_successful_stage = "planning"
        if execute:
            stage = "backup"
            result.backups = _backups(settings, plans, result.run_id)
            result.last_successful_stage = "backup"
            stage = "postgres"
            _apply_postgres(settings, plans, result.run_id)
            result.postgres = "ok" if settings.persist_to_postgres else "skipped"
            result.last_successful_stage = "postgres"
            # Delete only quarantined nodes after Postgres commits. Kept nodes remain
            # available if a later stage fails and are refreshed by the projection below.
            stage = "graph_delete"
            result.graph = "deleted" if _delete_graph(settings, plans) else "skipped"
            result.last_successful_stage = "graph_delete"
            stage = "jsonl"
            result.quarantine_files = _write_exports(plans, result.run_id)
            result.last_successful_stage = "jsonl"
            stage = "derived"
            result.digests, result.context_packs = _regenerate(settings, plans)
            result.last_successful_stage = "derived"
            stage = "graph_project"
            result.graph = "ok" if _project_graph(settings, plans, result.run_id) else "skipped"
            result.last_successful_stage = "graph_project"
        result.status = "executed" if execute else "planned"
        if result.status == "executed":
            for backup in result.backups:
                with suppress(OSError):
                    Path(backup).unlink(missing_ok=True)
    except Exception as exc:
        result.status = "failed"
        result.failed_stage = stage
        result.error = f"{type(exc).__name__}: {exc}"
        # Any failure after the backup stage can leave exports half-written; restore them.
        for backup in result.backups:
            source = Path(backup)
            target = source.with_name(source.name.removesuffix(f".bak-{result.run_id}"))
            with suppress(OSError):
                shutil.copyfile(source, target)
    return result


__all__ = ["Evidence", "ExportContext", "FilePlan", "QuarantineEntry", "ReverifyResult", "reverify"]
