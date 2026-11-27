"""Read-only BBC backfill reconciliation for one date range.

It combines archive-fetch failures from backfill manifests with the topic-gate
decisions in canonical audits and the live rows in PostgreSQL. It makes no
network calls and writes only a JSON report under the audit directory.

Usage:
    .venv\\Scripts\\python.exe -m scripts.diagnostics.bbc_coverage --self-check
    .venv\\Scripts\\python.exe -m scripts.diagnostics.bbc_coverage
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from media_quotes.adapters import BlobCache
from media_quotes.config import BACKFILL_START, get_settings
from media_quotes.governance.relevance import _folded, _matches
from media_quotes.processing.export import atomic_write_text
from media_quotes.text_utils import normalise_text
from media_quotes.topics import load_topic_pack

_FETCH_FAILURE = re.compile(r"^bbc: fetch failed for (https?://\S+): (.*)$", re.S)


def _status(event: dict[str, Any]) -> str:
    return str(event.get("topic_status") or event.get("status") or "")


def _parse_fetch_failure(issue: str) -> tuple[str, str] | None:
    match = _FETCH_FAILURE.match(issue)
    if match is None:
        return None
    return match.group(1), match.group(2).splitlines()[0] if match.group(2) else ""


def summarise_artifacts(
    audit_dir: Path,
    backfills_dir: Path,
    *,
    start: date,
    end: date,
    topic_pack: Any,
) -> dict[str, Any]:
    """Aggregate existing audits/manifests without touching the network or database."""
    fetched: set[str] = set()
    decisions: dict[str, str] = {}
    titles: dict[str, str] = {}
    dates: dict[str, str] = {}
    fetch_failures: dict[str, str] = {}
    audit_days: list[str] = []

    for path in sorted(audit_dir.glob("audit-*.json")):
        day = path.stem.removeprefix("audit-")
        if not (start.isoformat() <= day <= end.isoformat()):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        audit_days.append(day)
        for event in payload.get("events", []):
            if not isinstance(event, dict) or event.get("source_id") != "bbc":
                continue
            url = str(event.get("canonical_url") or event.get("article_url") or "")
            if not url:
                continue
            if event.get("step") == "fetch_parse" and event.get("status") == "ok":
                fetched.add(url)
            if event.get("step") != "topic_gate":
                continue
            decisions[url] = _status(event)
            titles[url] = str(event.get("article_name") or "")
            dates[url] = str(event.get("publication_date") or "")

    if backfills_dir.is_dir():
        for path in sorted(backfills_dir.glob("backfill-*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            for issue in payload.get("issues", []):
                parsed = _parse_fetch_failure(str(issue))
                if parsed is not None:
                    fetch_failures[parsed[0]] = parsed[1]

    quick_keywords = tuple(topic_pack.all_quick_keywords())
    quick_rejected: dict[str, dict[str, Any]] = {}
    for url, status in decisions.items():
        if status != "rejected":
            continue
        text = normalise_text(f"{url} {titles.get(url, '')}").casefold()
        folded = _folded(f"{url} {titles.get(url, '')}")
        hits = [term for term in quick_keywords if _matches(term, text, folded)]
        if hits:
            quick_rejected[url] = {
                "publication_date": dates.get(url, ""),
                "title": titles.get(url, ""),
                "matched_quick_keywords": hits,
                "url": url,
            }

    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "audit_days": sorted(set(audit_days)),
        "fetched_urls": sorted(fetched),
        "gate_status_counts": dict(Counter(decisions.values())),
        "fetched_without_gate_decision": sorted(fetched - decisions.keys()),
        "uncertain": {
            url: {
                "publication_date": dates.get(url, ""),
                "title": titles.get(url, ""),
                "url": url,
            }
            for url, status in decisions.items()
            if status == "uncertain"
        },
        "accepted": {
            url: {
                "publication_date": dates.get(url, ""),
                "title": titles.get(url, ""),
                "url": url,
            }
            for url, status in decisions.items()
            if status == "accepted"
        },
        "rejected_with_quick_keyword": quick_rejected,
        "fetch_failures": fetch_failures,
    }


def add_database_reconciliation(
    report: dict[str, Any], database_url: str, *, verified_url_dates: set[str] | None = None
) -> dict[str, Any]:
    """Mark fetch failures and accepted URLs that are absent from live PostgreSQL."""
    conninfo = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(conninfo) as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT canonical_url FROM articles "
            "WHERE source_id = 'bbc' AND provenance = 'live_feed'"
        )
        stored = {str(row[0]) for row in cursor.fetchall()}
    report["live_article_urls"] = len(stored)
    report["accepted_missing_from_db"] = {
        url: item for url, item in report["accepted"].items() if url not in stored
    }
    known = stored | (verified_url_dates or set())
    report["unresolved_fetch_failures"] = {
        url: error for url, error in report["fetch_failures"].items() if url not in known
    }
    return report


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", type=date.fromisoformat, default=BACKFILL_START)
    parser.add_argument("--to", dest="end", type=date.fromisoformat, default=date.today())
    parser.add_argument("--out", type=Path, default=settings.audit_dir / "bbc-coverage-report.json")
    parser.add_argument(
        "--self-check", action="store_true", help="run a no-network parser self-check and exit"
    )
    args = parser.parse_args(argv)

    if args.self_check:
        if _parse_fetch_failure("bbc: fetch failed for https://example.com/a: rate limit") != (
            "https://example.com/a",
            "rate limit",
        ):
            raise RuntimeError("fetch-failure parser self-check failed")
        if _status({"topic_status": "accepted", "status": "ok"}) != "accepted":
            raise RuntimeError("topic-status parser self-check failed")
        print("self-check ok")
        return 0

    if args.end < args.start:
        parser.error("--to must not precede --from")

    topic_pack = load_topic_pack(settings.active_topic, settings.topics_dir)
    report = summarise_artifacts(
        settings.audit_dir,
        settings.audit_dir / "backfills",
        start=args.start,
        end=args.end,
        topic_pack=topic_pack,
    )
    blob_cache = BlobCache(settings.blob_dir)
    add_database_reconciliation(
        report,
        settings.database_url_value,
        verified_url_dates=set(blob_cache.read_url_dates("bbc")),
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        args.out,
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    print(
        json.dumps(
            {
                "report": str(args.out),
                "audit_days": len(report["audit_days"]),
                "fetched_urls": len(report["fetched_urls"]),
                "gate_status_counts": report["gate_status_counts"],
                "fetch_failures": len(report["fetch_failures"]),
                "unresolved_fetch_failures": len(report["unresolved_fetch_failures"]),
                "uncertain": len(report["uncertain"]),
                "rejected_with_quick_keyword": len(report["rejected_with_quick_keyword"]),
                "accepted_missing_from_db": len(report["accepted_missing_from_db"]),
            },
            indent=2,
            sort_keys=True,
        )
    )
    unresolved = (
        report["unresolved_fetch_failures"]
        or report["uncertain"]
        or report["accepted_missing_from_db"]
        or report["fetched_without_gate_decision"]
    )
    return 2 if unresolved else 0


if __name__ == "__main__":
    raise SystemExit(main())
