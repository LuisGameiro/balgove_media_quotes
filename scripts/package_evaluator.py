"""Build a self-contained evaluator pack from verified local artifacts.

The pack is generated under ``var/output`` and contains no secrets, fixture records,
raw article HTML, private browser data, or other gitignored runtime state.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from media_quotes.config import BACKFILL_START, DEFAULT_TOPIC_ID, get_settings
from media_quotes.db.repository import read_export_records
from media_quotes.models import ExportQuoteRecord
from media_quotes.pipeline import default_session_context
from media_quotes.processing.export import write_jsonl

ROOT = Path(__file__).resolve().parents[1]


def _latest_digest_date(root: Path) -> date:
    dates = [
        date.fromisoformat(path.stem)
        for path in (root / "var/output/digests").glob("????-??-??.md")
        if len(path.stem) == 10
    ]
    if not dates:
        raise FileNotFoundError("no canonical digest found; pass --end YYYY-MM-DD")
    return max(dates)


def load_live_records(start: date, end: date, topic_id: str) -> list[ExportQuoteRecord]:
    """Read the verified live quote window from PostgreSQL, the system of record."""
    settings = get_settings()
    with default_session_context(settings) as session:
        return read_export_records(
            session,
            report_date=end,
            window_days=(end - start).days + 1,
            topic_id=topic_id,
            provenance="live_feed",
        )


def _copy(source: Path, target: Path, *, required: bool = True) -> bool:
    if not source.is_file():
        if required:
            raise FileNotFoundError(f"required evaluator artifact is missing: {source}")
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return True


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return payload


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _csv_row(record: ExportQuoteRecord) -> dict[str, Any]:
    row = record.model_dump(mode="json")
    row["verbatim_match"] = row["verification"]["verbatim_match"]
    row["metadata_verified"] = row["verification"]["metadata_verified"]
    row["verification_method"] = row["verification"]["method"]
    row["verified_at"] = row["verification"]["verified_at"]
    row["matched_terms"] = "|".join(row["matched_terms"])
    return row


def _write_csv(records: Sequence[ExportQuoteRecord], path: Path) -> None:
    if not records:
        raise ValueError("cannot build an evaluator pack with zero live quotes")
    rows = [_csv_row(record) for record in records]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_data_dictionary(path: Path) -> None:
    path.write_text(
        """# Quote data dictionary

PostgreSQL is the system of record. The JSONL file is a schema-validated derived export.
Each line is one UTF-8 JSON object; CSV is provided only for spreadsheet review.

## Fields explicitly requested by `Test_News.md`

| Brief field | JSONL / CSV field | Meaning |
|---|---|---|
| Quote ID | `quote_id` | Deterministic `Q-YYYYMMDD-NNNN` identifier. |
| Quote text | `quote_text_original` | Verbatim source text; never model-generated. |
| Source ID | `source_id` | Registry key such as `bbc` or `reuters`. |
| Source name | `source_name` | Publisher name. |
| Publication date | `publication_date` | ISO `YYYY-MM-DD`. |
| Article name | `article_name` | Source headline. |
| Article weblink | `article_url` | Canonical source URL. |
| Extraction date | `extraction_date` | UTC extraction timestamp where recorded. |

## Additional audit fields

| Field | Meaning |
|---|---|
| `publication_name` | Publication/imprint when it differs from the source name. |
| `article_author` | Byline; never treated as the speaker. |
| `speaker`, `speaker_resolved` | Deterministically attributed person and resolution flag. |
| `section_id` | Deterministic digest section. |
| `is_obsolete`, `obsolete_reason` | Human-review obsolescence state and reason. |
| `provenance` | This pack contains only `live_feed` records. |
| `topic_status`, `topic_rule_version` | Relevance outcome and pinned rule version. |
| `topic_score`, `matched_terms` | Relevance score and matched terms. |
| `content_hash` | Content-addressed tamper/deduplication evidence. |
| `verification.verbatim_match` | Quote text matched the acquired article exactly. |
| `verification.metadata_verified` | Metadata was checked against the acquired source. |
| `verification.method`, `verification.verified_at` | Verification method and UTC timestamp. |
| `quote_html` | Original HTML fragment when available; empty means not captured. |
| `quote_text_en` | Optional translation; never a replacement for the original. |
| `rights_status`, `access_mode`, `license_reference` | Rights gate snapshot. |
| `claim_only` | Marks attributed claims that must not be presented as established fact. |
""",
        encoding="utf-8",
    )


def _write_traceability(record: ExportQuoteRecord, path: Path) -> None:
    path.write_text(
        f"""# Traceability example

This example follows one exported quote back to its source and database row.

- Quote ID: `{record.quote_id}`
- Quote text: {record.quote_text_original}
- Speaker: {record.speaker or "not resolved"}
- Source: {record.source_name} (`{record.source_id}`)
- Publication: {record.publication_name or record.source_name}
- Article: {record.article_name}
- Published: {record.publication_date}
- Original URL: {record.article_url}
- Section: `{record.section_id}`
- Provenance: `{record.provenance}`
- Obsolete: `{str(record.is_obsolete).lower()}`
- Content hash: `{record.content_hash}`
- Verbatim match: `{str(record.verification.verbatim_match).lower()}`
- Metadata verified: `{str(record.verification.metadata_verified).lower()}`
- Verification method: `{record.verification.method}`
- Verified at: `{record.verification.verified_at}`

## Reproduce the database lookup

Search `quotes.canonical_quote_id` for `{record.quote_id}` in Postgres or the dashboard.
Then open the original URL and compare the quote text with the article. The audit report
and representative run log show the deterministic checks that admitted the record.
""",
        encoding="utf-8",
    )


def _write_database_notes(path: Path, dump_included: bool) -> None:
    restore = (
        "A PostgreSQL custom-format dump is included as `postgres.dump`. Restore it into an "
        "empty database with `pg_restore --no-owner --no-privileges -d <database> postgres.dump`."
        if dump_included
        else "No database dump was supplied. Use `migrations/schema.sql` and the JSONL export, "
        "or regenerate the pack with `--database-dump PATH`."
    )
    path.write_text(
        f"""# Database notes

`schema.sql` is the authoritative PostgreSQL schema. The JSONL/CSV exports are derived
from verified Postgres rows and are provided for LLM and spreadsheet use.

{restore}

The dump can contain operational audit history. Review it before sharing outside the
evaluation group. No credentials or `.env` file are included in this pack.
""",
        encoding="utf-8",
    )


def _write_readme(
    path: Path,
    *,
    start: date,
    end: date,
    topic_id: str,
    records: Sequence[ExportQuoteRecord],
    eval_report: dict[str, Any] | None,
    digest_text: str,
    dump_included: bool,
) -> None:
    actual_start = min(record.publication_date for record in records)
    actual_end = max(record.publication_date for record in records)
    unresolved = sum(not record.speaker.strip() for record in records)
    no_html = sum(not record.quote_html.strip() for record in records)
    obsolete = sum(record.is_obsolete for record in records)
    source_counts = Counter(record.source_id for record in records)
    source_summary = ", ".join(
        f"{source} ({count})" for source, count in sorted(source_counts.items())
    )
    failed_checks = list((eval_report or {}).get("failed_checks") or [])
    eval_state = (
        "not included" if eval_report is None else str((eval_report or {}).get("pass")).lower()
    )
    limitations = [
        f"Quote publication dates in the export run from {actual_start} through {actual_end}.",
        f"Gold-set evaluation pass flag: `{eval_state}`."
        + (f" Failed checks: {', '.join(failed_checks)}." if failed_checks else ""),
        "The sample digest uses deterministic stand-in inference, not a live LLM."
        if "STAND-IN INFERENCE" in digest_text
        else "The sample digest does not contain the stand-in inference marker.",
        f"{unresolved} quote(s) have no resolved speaker; "
        "a byline is not substituted as a speaker.",
        f"{no_html} quote(s) have no captured HTML fragment, "
        "so formatting preservation is partial.",
        f"{obsolete} quote(s) are marked obsolete; this does not prove the remaining "
        "quotes are non-obsolete because human obsolete-precision evidence is pending.",
        "The automated topic gate and digest have not been human-reviewed for relevance; "
        "unrelated items may remain.",
        "Source-proof and audit reports disclose blocked or degraded routes; "
        "completeness is not claimed.",
        "Audit JSON retains original workspace paths as provenance; corresponding artifacts "
        "are included under `reports/`, `data/`, and `logs/`.",
        "Raw article HTML, fixture records, credentials, `.env`, "
        "and private browser data are excluded.",
    ]
    path.write_text(
        f"""# Media Quotes — evaluator pack

Generated: {datetime.now(UTC).isoformat()}

## Scope

- Assignment: `brief/Test_News.md`
- Topic: `{topic_id}`
- Requested period: {start} through {end}
- Included records: **{len(records)} verified `live_feed` quotes**
- Sources in export: {source_summary}
- Current mandatory scope is BBC and Reuters; additional historical live sources are
  included as a plus.
- Fixtures are excluded from the quote export.

## Start here

1. `reports/digest-{end}.md` — rolling 14-day Markdown output.
2. `data/quotes-{start}_{end}.jsonl` — primary LLM-friendly quote export.
3. `data/quotes-{start}_{end}.csv` — spreadsheet-friendly copy of the same records.
4. `reports/traceability-example.md` — one quote traced to its URL and database row.
5. `brief/requirements-traceability.md` — requirement-by-requirement implementation status.

## Audit evidence

- `data/quotes.schema.json` and `data/data-dictionary.md`
- `reports/audit-{end}.json` and `.md`
- `reports/backfill-audit-*.md` when available
- `reports/source-proof-*.md` and `.json` when available
- `reports/evaluation-report.json` when available
- `logs/representative-run.jsonl` when available
- `database/schema.sql` and optional `database/postgres.dump`
- `manifest.json` — counts, quality signals, and SHA-256 hashes for every payload file

## Known limitations

"""
        + "\n".join(f"- {item}" for item in limitations)
        + f"""

## Reproduce

From the repository root:

```powershell
uv sync --frozen --all-extras
python -m scripts.package_evaluator --start {start} --end {end}
```

Add `--database-dump PATH` to include a PostgreSQL custom-format dump. The script reads
verified `live_feed` rows from PostgreSQL and never performs network collection or paid
model calls.

## Database

{"A PostgreSQL dump is included." if dump_included else "No PostgreSQL dump was included."}
See `database/README.md` for restore guidance.
""",
        encoding="utf-8",
    )


def build_pack(
    root: Path,
    output_dir: Path,
    records: Sequence[ExportQuoteRecord],
    *,
    start: date,
    end: date,
    topic_id: str = DEFAULT_TOPIC_ID,
    database_dump: Path | None = None,
) -> dict[str, Any]:
    """Write and zip an evaluator pack; return its manifest."""
    if not records:
        raise ValueError("cannot build an evaluator pack with zero live quotes")
    fixtures = [record.quote_id for record in records if record.provenance != "live_feed"]
    if fixtures:
        raise ValueError(f"evaluator pack accepts live_feed records only: {fixtures[:5]}")

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_dir.parent, prefix=".evaluator-pack-") as temp:
        pack = Path(temp) / output_dir.name
        pack.mkdir()

        _copy(root / "docs/Test_News.md", pack / "brief/Test_News.md")
        _copy(root / "docs/01-requirements.md", pack / "brief/requirements-traceability.md")
        _copy(root / "data/quotes.schema.json", pack / "data/quotes.schema.json")
        _copy(root / "migrations/schema.sql", pack / "database/schema.sql")

        digest_path = root / f"var/output/digests/{end}.md"
        digest_target = pack / f"reports/digest-{end}.md"
        _copy(digest_path, digest_target)
        digest_text = digest_path.read_text(encoding="utf-8")

        audit_json_path = root / f"var/output/audit/audit-{end}.json"
        audit_json_target = pack / f"reports/audit-{end}.json"
        _copy(audit_json_path, audit_json_target)
        _copy(
            root / f"var/output/audit/audit-{end}.md",
            pack / f"reports/audit-{end}.md",
            required=False,
        )
        audit = _read_json(audit_json_path)

        _copy(
            root / f"var/output/audit/backfill-audit-{start}-{end}.md",
            pack / f"reports/backfill-audit-{start}-{end}.md",
            required=False,
        )
        proof_files = sorted((root / "var/output/proof").glob("source-proof-*"))
        if proof_files:
            latest_stem = max(path.stem for path in proof_files)
            for source in proof_files:
                if source.stem == latest_stem:
                    _copy(source, pack / f"reports/{source.name}", required=False)

        eval_files = sorted((root / "var/output/audit").glob("eval-*.json"))
        eval_report = _read_json(eval_files[-1]) if eval_files else None
        if eval_files:
            _copy(eval_files[-1], pack / "reports/evaluation-report.json")

        raw_log = (audit.get("artifacts") or {}).get("logs")
        if raw_log:
            candidate = Path(str(raw_log))
            if not candidate.is_absolute():
                candidate = root / candidate
            if not candidate.is_file():
                candidate = root / "var/output/logs" / candidate.name
            _copy(candidate, pack / "logs/representative-run.jsonl", required=False)

        dump_included = database_dump is not None
        if database_dump is not None:
            _copy(database_dump, pack / "database/postgres.dump")
        _write_database_notes(pack / "database/README.md", dump_included=dump_included)
        _write_data_dictionary(pack / "data/data-dictionary.md")

        jsonl_name = f"quotes-{start}_{end}.jsonl"
        csv_name = f"quotes-{start}_{end}.csv"
        write_jsonl(records, pack / "data" / jsonl_name)
        _write_csv(records, pack / "data" / csv_name)
        _write_traceability(records[0], pack / "reports/traceability-example.md")
        _write_readme(
            pack / "README.md",
            start=start,
            end=end,
            topic_id=topic_id,
            records=records,
            eval_report=eval_report,
            digest_text=digest_text,
            dump_included=dump_included,
        )

        manifest: dict[str, Any] = {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "topic_id": topic_id,
            "requested_period": {"start": start.isoformat(), "end": end.isoformat()},
            "quote_count": len(records),
            "provenance": "live_feed",
            "publication_period": {
                "start": min(record.publication_date for record in records).isoformat(),
                "end": max(record.publication_date for record in records).isoformat(),
            },
            "counts_by_source": dict(
                sorted(Counter(record.source_id for record in records).items())
            ),
            "counts_by_section": dict(
                sorted(Counter(record.section_id for record in records).items())
            ),
            "quality_signals": {
                "unresolved_speakers": sum(not record.speaker.strip() for record in records),
                "empty_quote_html": sum(not record.quote_html.strip() for record in records),
                "obsolete_quotes": sum(record.is_obsolete for record in records),
                "digest_uses_standin_inference": "STAND-IN INFERENCE" in digest_text,
                "evaluation_pass": (eval_report or {}).get("pass"),
                "evaluation_failed_checks": list((eval_report or {}).get("failed_checks") or []),
            },
            "database_dump_included": dump_included,
            "excluded": [
                ".env and credentials",
                "fixture records",
                "raw article HTML",
                "private browser profiles",
            ],
            "files": {},
        }
        for file_path in sorted(pack.rglob("*")):
            if file_path.is_file() and file_path.name != "manifest.json":
                relative = file_path.relative_to(pack).as_posix()
                manifest["files"][relative] = {"sha256": _sha256(file_path)}
        (pack / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        if output_dir.exists():
            shutil.rmtree(output_dir)
        shutil.move(str(pack), str(output_dir))

    zip_path = Path(
        shutil.make_archive(
            str(output_dir), "zip", root_dir=output_dir.parent, base_dir=output_dir.name
        )
    )
    manifest["zip"] = {"path": str(zip_path), "sha256": _sha256(zip_path)}
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=BACKFILL_START)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--topic", default=DEFAULT_TOPIC_ID)
    parser.add_argument("--output", type=Path, default=ROOT / "var/output/evaluator-pack")
    parser.add_argument("--database-dump", type=Path)
    args = parser.parse_args(argv)
    end = args.end or _latest_digest_date(ROOT)
    if args.start > end:
        parser.error("--start must be on or before --end")

    records = load_live_records(args.start, end, args.topic)
    manifest = build_pack(
        ROOT,
        args.output,
        records,
        start=args.start,
        end=end,
        topic_id=args.topic,
        database_dump=args.database_dump,
    )
    print(
        f"Evaluator pack: {manifest['quote_count']} live quotes, "
        f"{args.start}..{end} -> {manifest['zip']['path']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
