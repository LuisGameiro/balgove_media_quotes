"""Streamlit read-only dashboard.

Presents verified quotes, review states, daily digests, and source coverage without
exposing mutating endpoints. A secure read-only interface into the operational state.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import json
import logging
import re
import secrets
import sys
import time
from collections.abc import Mapping, MutableMapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from types import SimpleNamespace

    from .config import Settings

# Package imports resolve configuration directly. Streamlit may execute this file by
# path with an empty __package__; that path setup happens only in the __main__ guard.
DEFAULT_TOPIC_ID = "ukraine-war"


def get_settings() -> Settings:
    """Resolve settings lazily so script execution needs no import-time sys.path change."""
    if __package__:
        module = import_module(".config", __package__)
    else:  # pragma: no cover - Streamlit script execution
        src_dir = str(Path(__file__).resolve().parents[1])
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        module = import_module("media_quotes.config")

    return cast("Settings", module.get_settings())


def _dagster_ops() -> Any:
    """Resolve the Dagster helper both as a package and as a Streamlit script."""
    if __package__:
        return import_module(".dagster_ops", __package__)
    src_dir = str(Path(__file__).resolve().parents[1])
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    return import_module("media_quotes.dagster_ops")


def _attribution_label(speaker: str, byline: str) -> str:
    """Label a byline fallback as not the speaker, including in Streamlit script mode."""
    if __package__:
        module = import_module(".text_utils", __package__)
    else:  # pragma: no cover - Streamlit script execution
        src_dir = str(Path(__file__).resolve().parents[1])
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        module = import_module("media_quotes.text_utils")
    return str(module.attribution_label(speaker, byline))


AUTH_TTL_SECONDS = 8 * 60 * 60
AUTH_MAX_ATTEMPTS = 5
AUTH_LOCK_SECONDS = 15 * 60
REMEMBER_DAYS = 7
COOKIE_BRIDGE_KEY = "mq_auth_cookie"
COOKIE_WRITE_KEY = "mq_cookie_write"
COOKIE_DISABLED_KEY = "mq_cookie_disabled"
FIXTURE_DIGEST_MARKER = "OFFLINE FIXTURE REPLAY"

# v2 tokens are signed with the token secret and bound to the password via `auth`.
TOKEN_VERSION = 2


def _make_auth_token(password: str, token_secret: str) -> str:
    """Sign a v2 bearer token with the token secret, bound to the current password."""
    key = token_secret.encode("utf-8")
    payload = json.dumps(
        {
            "exp": time.time() + REMEMBER_DAYS * 24 * 60 * 60,
            "nonce": secrets.token_hex(16),
            "v": TOKEN_VERSION,
            "auth": hmac.new(key, password.encode("utf-8"), hashlib.sha256).hexdigest(),
        },
        separators=(",", ":"),
    )
    encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    signature = hmac.new(key, encoded.encode("ascii"), hashlib.sha256)
    return f"{encoded}.{signature.hexdigest()}"


def _verify_auth_token(token: str, password: str, token_secret: str) -> bool:
    """Verify a v2 token's signature, password binding and expiry; fail closed."""
    try:
        encoded, signature = token.split(".", 1)
        # Fail closed on non-ASCII before encoding or compare_digest can raise.
        encoded_bytes = encoded.encode("ascii")
        signature.encode("ascii")
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (UnicodeError, ValueError, TypeError):
        return False
    if not isinstance(payload, dict) or payload.get("v") != TOKEN_VERSION:
        return False
    key = token_secret.encode("utf-8")
    expected = hmac.new(key, encoded_bytes, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False
    auth = payload.get("auth")
    expected_auth = hmac.new(key, password.encode("utf-8"), hashlib.sha256).hexdigest()
    if not isinstance(auth, str) or not hmac.compare_digest(auth, expected_auth):
        return False
    expiry = payload.get("exp")
    return (
        isinstance(expiry, (int, float)) and not isinstance(expiry, bool) and time.time() < expiry
    )


def _legacy_provenance(payload: dict[str, Any]) -> bool:
    """Legacy artifacts have no provenance or are explicitly fixture-sourced."""
    return payload.get("provenance") in (None, "fixture")


def _mode_description(audit: Mapping[str, Any], settings: Settings) -> str:
    """Describe the selected audit's provenance, not just the configured database."""
    provenance = str(audit.get("provenance") or "")
    source_mode = str(audit.get("source_mode") or "")
    if provenance == "live_feed":
        base = f"live_feed ({source_mode})" if source_mode else "live_feed"
        return f"{base} + Postgres" if settings.persist_to_postgres else base
    if provenance == "fixture":
        return "synthetic fixture replay (no live evidence)"
    if settings.persist_to_postgres and settings.llm_provider == "openrouter":
        return "live Postgres + OpenRouter"
    if settings.persist_to_postgres:
        return "Postgres persistent"
    return "blocked/degraded (synthetic fixture replay)"


st: Any
try:
    st = import_module("streamlit")
except ImportError:
    st = None


# CCv2 bridge: Streamlit has no generic cookie API. JS only reads/writes the auth cookie.
_AUTH_COOKIE_COMPONENT: Any = None
if st is not None and hasattr(st, "components") and hasattr(st.components, "v2"):
    _AUTH_COOKIE_COMPONENT = st.components.v2.component(
        "media_quotes.auth_cookie",
        js="""
export default function (component) {
  const { data, setStateValue } = component
  const name = "mq_auth"
  const write = data && data.write
  if (write === "__clear__") {
    document.cookie = name + "=; Max-Age=0; Path=/; SameSite=Lax"
    setStateValue("token", "")
    return
  }
  if (typeof write === "string" && write.length > 0) {
    const secure = window.location.protocol === "https:" ? "; Secure" : ""
    document.cookie = name + "=" + encodeURIComponent(write) +
      "; Max-Age=" + __REMEMBER_MAX_AGE__ + "; Path=/; SameSite=Lax" + secure
    setStateValue("token", write)
    return
  }
  const prefix = name + "="
  const found = document.cookie.split(";").map((c) => c.trim()).find((c) => c.startsWith(prefix))
  setStateValue("token", found ? decodeURIComponent(found.slice(prefix.length)) : "")
}
""".replace("__REMEMBER_MAX_AGE__", str(REMEMBER_DAYS * 24 * 60 * 60)),
    )


def _mount_auth_cookie(write: str, on_change: Any) -> None:
    if _AUTH_COOKIE_COMPONENT is None:
        return
    _AUTH_COOKIE_COMPONENT(key=COOKIE_BRIDGE_KEY, data={"write": write}, on_token_change=on_change)


def guidance(settings: Settings | None = None) -> str:  # pragma: no cover
    cfg = settings or get_settings()
    return (
        "Dashboard not launched in blocked mode; run "
        "`streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1`. "
        f"Digests: {cfg.digest_dir}; logs: {cfg.logs_dir}; audit: {cfg.audit_dir}."
    )


def _topic_artifact_dirs(root: Path, topic_id: str | None) -> list[Path]:
    if not root.is_dir():
        return []
    if topic_id and topic_id != DEFAULT_TOPIC_ID:
        target = root / topic_id
        return [target] if target.is_dir() else []
    dirs = [root]
    if topic_id and (root / topic_id).is_dir():
        dirs.append(root / topic_id)
    return dirs


# SimpleNamespace is accepted for offline tests that supply only the three artifact roots.
def run_scopes(settings: Settings | SimpleNamespace) -> list[str]:
    """Discover scoped run folders across artifact roots, newest first."""
    found: dict[str, float] = {}
    for root in (settings.audit_dir, settings.export_dir, settings.digest_dir):
        runs_root = root / "runs"
        if not runs_root.is_dir():
            continue
        for path in runs_root.iterdir():
            if path.is_dir():
                try:
                    modified = path.stat().st_mtime
                except OSError:
                    continue
                found[path.name] = max(found.get(path.name, 0.0), modified)
    return [name for name, _ in sorted(found.items(), key=lambda item: (-item[1], item[0]))]


def latest_digests(
    digest_dir: Path, topic_id: str | None = None, limit: int | None = 14
) -> list[tuple[str, str]]:  # pragma: no cover
    """Read canonical digests only; fixture trees are never shown."""
    for target_dir in _topic_artifact_dirs(digest_dir, topic_id):
        files = sorted(
            (
                path
                for path in target_dir.glob("*.md")
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", path.name)
            ),
            reverse=True,
        )
        digests: list[tuple[str, str]] = []
        for path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if FIXTURE_DIGEST_MARKER in text:
                continue
            digests.append((path.stem, text))
            if limit is not None and len(digests) >= limit:
                break
        if digests:
            return digests
    return []


def _audit_report_trees(audit_dir: Path) -> list[list[Path]]:
    """Canonical audit reports only; scoped runs and fixture trees are excluded."""
    if not audit_dir.is_dir():
        return []
    excluded = (audit_dir / "runs", audit_dir / "fixtures")
    return [
        sorted(
            path
            for path in audit_dir.rglob("audit-*.json")
            if all(not path.is_relative_to(other) for other in excluded)
        )
    ]


def _latest_audit(audit_dir: Path, topic_id: str | None = None) -> dict[str, Any]:
    best_key: tuple[str, int, float] | None = None
    best: dict[str, Any] = {}
    for path in _canonical_audit_candidates(audit_dir):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict) or _legacy_provenance(payload):
            continue
        if topic_id is not None and payload.get("topic_id", DEFAULT_TOPIC_ID) != topic_id:
            continue
        dated = _AUDIT_DATED_NAME.fullmatch(path.name)
        day = str(payload.get("report_date") or (dated.group(1) if dated else ""))
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        # A live run outranks an archive copy of the same day; mtime breaks ties.
        key = (day, int(bool(_LIVE_RUN_NAME.fullmatch(path.name))), modified)
        if best_key is None or key > best_key:
            best_key, best = key, payload
    return best


_AUDIT_DATED_NAME = re.compile(r"^audit-(\d{4}-\d{2}-\d{2})\.json$")
_LIVE_RUN_NAME = re.compile(r"^run-[\w-]+\.json$")


def _canonical_audit_candidates(audit_dir: Path) -> list[Path]:
    """Daily audits plus live run reports in the canonical tree, not scoped runs."""
    if not audit_dir.is_dir():
        return []
    excluded = (audit_dir / "runs", audit_dir / "fixtures")
    return [
        path
        for path in audit_dir.rglob("*.json")
        if (_AUDIT_DATED_NAME.fullmatch(path.name) or _LIVE_RUN_NAME.fullmatch(path.name))
        and all(not path.is_relative_to(other) for other in excluded)
    ]


def _within_window(path: Path, start: date, end: date) -> bool:
    """Dated audit files must fall in [start, end]; impossible dates fail closed."""
    match = _AUDIT_DATED_NAME.fullmatch(path.name)
    if match is None:
        return True
    try:
        day = date.fromisoformat(match.group(1))
    except ValueError:
        return False
    return start <= day <= end


def daily_source_coverage(
    audit_dir: Path,
    topic_id: str | None = None,
    *,
    report_window_days: int | None = None,
) -> list[dict[str, Any]]:
    """Collect per-source coverage from canonical audit reports only.

    Only filenames dated inside the recent window are opened; impossible dates fail closed.
    """
    if report_window_days is None:
        report_window_days = get_settings().report_window_days
    window_days = report_window_days or get_settings().report_window_days
    today = date.today()
    window_start = today - timedelta(days=max(window_days, 1) - 1)
    for reports in _audit_report_trees(audit_dir):
        records: list[dict[str, Any]] = []
        matched = False
        for path in reports:
            if not _within_window(path, window_start, today):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            if _legacy_provenance(payload):
                continue
            if topic_id and payload.get("topic_id") != topic_id:
                continue
            matched = True
            report_date = str(payload.get("report_date", ""))
            for cov in payload.get("coverage", []):
                if isinstance(cov, dict) and "source_id" in cov:
                    records.append(
                        {
                            "date": report_date,
                            "source_id": cov["source_id"],
                            "quotes": cov.get("quotes", cov.get("quotes_found", 0)),
                        }
                    )
        if matched:
            return records
    return []


def coverage_heatmap_option(matrix: list[dict[str, Any]]) -> dict[str, Any]:
    """Build an ECharts heatmap from the source-by-day coverage matrix."""
    dates = [key for key in matrix[0] if key not in ("source_id", "total_quotes")] if matrix else []
    sources = [str(row.get("source_id") or "") for row in matrix]
    values = [
        [day_index, source_index, int(row.get(day) or 0)]
        for source_index, row in enumerate(matrix)
        for day_index, day in enumerate(dates)
    ]
    peak = max((cell[2] for cell in values), default=0)
    return {
        "tooltip": {"position": "top"},
        "grid": {"left": 160, "right": 24, "top": 12, "bottom": 72},
        "xAxis": {"type": "category", "data": dates, "axisLabel": {"rotate": 45}},
        "yAxis": {"type": "category", "data": sources, "inverse": True},
        "visualMap": {
            "min": 0,
            "max": peak or 1,
            "calculable": True,
            "orient": "horizontal",
            "left": "center",
            "bottom": 0,
        },
        "series": [{"type": "heatmap", "data": values}],
    }


def coverage_by_day_matrix(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pivot per-source daily records into a matrix with dates as columns."""
    if not records:
        return []
    dates = sorted({r["date"] for r in records if r.get("date")}, reverse=True)
    sources = sorted({r["source_id"] for r in records if r.get("source_id")})
    grid: dict[str, dict[str, Any]] = {
        s: {"source_id": s, **{d: 0 for d in dates}, "total_quotes": 0} for s in sources
    }
    for r in records:
        s = r.get("source_id")
        d = r.get("date")
        q = int(r.get("quotes", 0))
        if s in grid and d in grid[s]:
            grid[s][d] += q
            grid[s]["total_quotes"] += q
    return sorted(grid.values(), key=lambda row: str(row["source_id"]))


# shortcut: no paging, default caps the newest 500 quotes; add paging if exports exceed that.
def browse_quotes(
    export_dir: Path, topic_id: str | None = None, limit: int | None = 500
) -> list[dict[str, Any]]:
    """Read governed JSONL exports for one topic, newest files first.

    ``limit=None`` loads every quote; the default keeps the newest 500; ``limit=0`` returns nothing.
    """
    if (limit is not None and limit <= 0) or not export_dir.is_dir():
        return []

    display_fields = (
        "publication_date",
        "quote_text_original",
        "speaker",
        "quote_id",
        "source_id",
        "source_name",
        "source_tier",
        "section_id",
        "claim_only",
        "is_obsolete",
        "quote_text_en",
        "original_reporting_flag",
        "rights_status",
        "article_name",
        "article_author",
        "article_url",
        "topic_id",
        "topic_status",
        "topic_score",
    )
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for target_dir in _topic_artifact_dirs(export_dir, topic_id):
        for path in sorted(target_dir.glob("quotes-*.jsonl"), reverse=True):
            try:
                with path.open(encoding="utf-8") as handle:
                    for line in handle:
                        if not line.strip():
                            continue
                        try:
                            record = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(record, dict):
                            continue
                        if _legacy_provenance(record):
                            continue
                        if topic_id and record.get("topic_id", DEFAULT_TOPIC_ID) != topic_id:
                            continue
                        quote_id = str(record.get("quote_id") or "")
                        if not quote_id or quote_id in seen:
                            continue
                        seen.add(quote_id)
                        rows.append({key: record[key] for key in display_fields if key in record})
                        if limit is not None and len(rows) >= limit:
                            return rows
            except OSError:
                continue
    return rows


def browse_all_quotes(export_dir: Path, topic_id: str | None = None) -> list[dict[str, Any]]:
    """All live runs, deduplicated by source/URL/text; canonical copies win."""
    roots = [export_dir]
    runs_root = export_dir / "runs"
    if runs_root.is_dir():
        roots.extend(path for path in sorted(runs_root.iterdir()) if path.is_dir())
    rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for root in roots:
        for row in browse_quotes(root, topic_id=topic_id, limit=None):
            if str(row.get("provenance") or "") == "fixture":
                continue
            quote_id = str(row.get("quote_id") or "")
            if not quote_id:
                continue
            key = (
                str(row.get("source_id") or ""),
                str(row.get("article_url") or ""),
                str(row.get("quote_text_original") or row.get("quote_text_en") or "") or quote_id,
            )
            incoming = {**row, "run": "canonical" if root == export_dir else root.name}
            current = rows.get(key)
            if current is None:
                rows[key] = incoming
                continue
            canonical_wins = current["run"] != "canonical" and incoming["run"] == "canonical"
            newer_scoped = (
                current["run"] != "canonical"
                and incoming["run"] != "canonical"
                and str(incoming.get("publication_date") or "")
                > str(current.get("publication_date") or "")
            )
            if canonical_wins or newer_scoped:
                rows[key] = incoming
    return sorted(
        rows.values(), key=lambda row: str(row.get("publication_date") or ""), reverse=True
    )


def coverage_from_quotes(
    rows: list[dict[str, Any]], *, days: int | None = None
) -> list[dict[str, Any]]:
    """Per-source/day counts from merged quotes, shaped like daily_source_coverage()."""
    cutoff = (date.today() - timedelta(days=max(days, 1) - 1)).isoformat() if days else ""
    counts: dict[tuple[str, str], int] = {}
    for row in rows:
        published = str(row.get("publication_date") or "")[:10]
        if not published or (cutoff and published < cutoff):
            continue
        key = (published, str(row.get("source_id") or "unknown"))
        counts[key] = counts.get(key, 0) + 1
    return [
        {"date": day, "source_id": source_id, "quotes": count}
        for (day, source_id), count in sorted(counts.items(), reverse=True)
    ]


def collected_articles(blob_dir: Path, proof_dir: Path | None = None) -> list[dict[str, str]]:
    """Collected article metadata from blob sidecars, deduplicated and newest first."""
    paths: list[tuple[Path, str]] = []
    proof_root = proof_dir if proof_dir is not None else blob_dir.parent / "proof" / "raw"
    for root, origin in ((blob_dir, "raw"), (proof_root, "proof")):
        if root.is_dir():
            paths.extend((path, origin) for path in root.rglob("*.meta"))

    def read(item: tuple[Path, str]) -> dict[str, str] | None:
        path, origin = item
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict):
            return None
        url = str(meta.get("url") or "")
        if not url:
            return None
        return {
            "source_id": str(meta.get("source_id") or path.parent.name),
            "published": str(meta.get("published") or ""),
            "title": str(meta.get("title") or ""),
            "url": url,
            "run": origin,
        }

    rows: dict[str, dict[str, str]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for row in pool.map(read, paths):
            if row is not None and row["url"] not in rows:
                rows[row["url"]] = row
    return sorted(rows.values(), key=lambda row: row["published"], reverse=True)


def filter_quotes(
    rows: list[dict[str, Any]],
    *,
    text: str = "",
    source_id: str = "",
    section_id: str = "",
    source_ids: Sequence[str] = (),
    speakers: Sequence[str] = (),
    date_start: str = "",
    date_end: str = "",
    include_obsolete: bool = False,
) -> list[dict[str, Any]]:
    """Apply cheap interactive filters after the cached JSONL load."""
    needle = text.strip().casefold()
    source = source_id.strip().casefold()
    section = section_id.strip().casefold()
    selected_sources = {value.casefold() for value in source_ids}
    selected_speakers = {value.casefold() for value in speakers}
    filtered: list[dict[str, Any]] = []
    for row in rows:
        if not include_obsolete and row.get("is_obsolete"):
            continue
        if source and source not in str(row.get("source_id") or "").casefold():
            continue
        if selected_sources and str(row.get("source_id") or "").casefold() not in selected_sources:
            continue
        if selected_speakers and str(row.get("speaker") or "").casefold() not in selected_speakers:
            continue
        if section and section not in str(row.get("section_id") or "").casefold():
            continue
        published = str(row.get("publication_date") or "")
        if date_start and published and published < date_start:
            continue
        if date_end and published and published > date_end:
            continue
        if needle and not any(
            needle in str(row.get(field) or "").casefold()
            for field in ("quote_text_original", "quote_text_en", "article_name")
        ):
            continue
        filtered.append(row)
    return filtered


def latest_quotes(rows: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    """Newest active quotes by publication date; ISO dates sort as strings."""
    active = (row for row in rows if not row.get("is_obsolete"))
    return sorted(active, key=lambda row: str(row.get("publication_date") or ""), reverse=True)[
        :limit
    ]


def recent_logs(logs_dir: Path, limit: int = 50) -> list[str]:  # pragma: no cover
    if not logs_dir.is_dir():
        return []
    files: list[tuple[float, str, Path]] = []
    for path in logs_dir.glob("*.jsonl"):
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        files.append((modified, path.name, path))
    files.sort(reverse=True)
    lines: list[str] = []
    for _, _, path in files:
        try:
            with path.open(encoding="utf-8") as handle:
                for line in handle:
                    if line.strip():
                        lines.append(line.strip())
                        if len(lines) >= limit:
                            return lines
        except (OSError, UnicodeError):
            continue
    return lines


def log_event(line: str) -> dict[str, Any]:
    """Parse one JSONL log line into a dict, keeping malformed lines readable."""
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return {"event": line, "raw": True}
    return payload if isinstance(payload, dict) else {"event": line, "raw": True}


def schema_summary(schema_sql: Path) -> list[str]:  # pragma: no cover
    if not schema_sql.is_file():
        return []
    text = schema_sql.read_text(encoding="utf-8")
    return re.findall(r"(?i)CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+([\w.]+)", text)


def registered_sources(
    sources_csv: Path, *, settings: Any | None = None
) -> list[dict[str, str]]:  # pragma: no cover
    """Read the registry through the CLI resolver when settings are available.

    The CSV-only path stays for direct callers/tests, but the dashboard itself uses the
    same authoritative resolver as ``mq`` so JSON source configs are not invisible.
    """
    if settings is not None:
        common = (
            import_module(".cli.common", __package__)
            if __package__
            else import_module("media_quotes.cli.common")
        )
        try:
            rows = common._load_registry(settings)
        except (OSError, ValueError):
            # A partial/missing CSV stays displayable through the legacy mirror path.
            return registered_sources(sources_csv)
        return [row.model_dump(mode="python") for row in rows]
    if not sources_csv.is_file():
        return []
    with sources_csv.open(encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _db_counts(
    database_url: str,
    *,
    connect_timeout: int = 10,
    statement_timeout_ms: int = 30_000,
    pool_size: int = 5,
    max_overflow: int = 10,
) -> dict[str, int | str]:  # pragma: no cover
    """Read-only row counts; audit_events uses a cheap pg_class estimate."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    if __package__:
        from .db.engine import create_db_engine_from_url
    else:
        from media_quotes.db.engine import create_db_engine_from_url

    engine = create_db_engine_from_url(
        database_url,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout_ms,
        pool_size=pool_size,
        max_overflow=max_overflow,
    )
    try:
        counts_sql = {
            "sources": text("SELECT count(*) FROM sources"),
            "articles": text("SELECT count(*) FROM articles"),
            "quotes": text("SELECT count(*) FROM quotes"),
            "pipeline_runs": text("SELECT count(*) FROM pipeline_runs"),
        }
        # Sum the parent and its partitions; reltuples is -1 where never analysed.
        audit_estimate = text(
            "SELECT sum(GREATEST(c.reltuples, 0)) FROM pg_class c "
            "WHERE c.oid = to_regclass('audit_events') "
            "OR c.oid IN (SELECT i.inhrelid FROM pg_inherits i "
            "WHERE i.inhparent = to_regclass('audit_events'))"
        )
        audit_exact = text("SELECT count(*) FROM audit_events")
        with engine.connect() as connection:
            counts: dict[str, int | str] = {
                name: int(connection.execute(statement).scalar_one())
                for name, statement in counts_sql.items()
            }
            try:
                estimate = connection.execute(audit_estimate).scalar()
                if estimate is None or int(estimate) < 0:
                    raise ValueError("no usable reltuples estimate")
                counts["audit_events"] = int(estimate)
            except Exception:
                # A failed statement aborts the transaction in SQLAlchemy 2.0.
                connection.rollback()
                counts["audit_events"] = int(connection.execute(audit_exact).scalar_one())
            return counts
    except SQLAlchemyError as exc:
        return {"error": type(exc).__name__}
    finally:
        engine.dispose()


def _remember_db_url(database_url: str) -> str:
    """Return a digest only; the credential-bearing URL never enters a cache key."""
    return hashlib.sha256(database_url.encode()).hexdigest()


def _db_counts_by_hash(url_digest: str) -> dict[str, int | str]:
    """Re-read the current settings and verify the digest before querying."""
    settings = get_settings()
    database_url = settings.database_url_value
    if hashlib.sha256(database_url.encode()).hexdigest() != url_digest:
        return {"error": "DatabaseUrlMissing"}
    return _db_counts(
        database_url,
        connect_timeout=settings.postgres_connect_timeout,
        statement_timeout_ms=settings.postgres_statement_timeout_ms,
        pool_size=settings.postgres_pool_size,
        max_overflow=settings.postgres_pool_max_overflow,
    )


def _make_db_counts_cached(cached_by_hash: Any) -> Any:
    def _db_counts_cached(database_url: str) -> dict[str, int | str]:
        return cast(dict[str, int | str], cached_by_hash(_remember_db_url(database_url)))

    return _db_counts_cached


def database_summary(settings: Settings) -> dict[str, int | str]:  # pragma: no cover
    """Read-only row counts from Postgres; an 'error' key names a failed query."""
    current_digest = _remember_db_url(get_settings().database_url_value)
    if _remember_db_url(settings.database_url_value) != current_digest:
        return {"error": "SettingsMismatch"}
    return cast(dict[str, int | str], _db_counts_cached(settings.database_url_value))


def _safe_neo4j_uri(uri: str) -> str:
    parsed = urlsplit(uri)
    if parsed.username is None and parsed.password is None:
        return uri
    host = parsed.hostname or ""
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port is not None else host
    return parsed._replace(netloc=netloc).geturl()


def graph_projection_summary(cfg: Settings) -> dict[str, Any]:
    """Return Neo4j graph element counts or status if enabled."""
    if not cfg.sync_to_neo4j:
        return {
            "status": "disabled",
            "notes": "Set SYNC_TO_NEO4J=true to enable graph projection.",
        }
    driver = None
    try:
        if __package__:
            from .graph import (
                fetch_sync_metadata,
                get_driver,
                graph_connectivity_error,
                graph_session,
            )
        else:
            from media_quotes.graph import (
                fetch_sync_metadata,
                get_driver,
                graph_connectivity_error,
                graph_session,
            )

        driver = get_driver(cfg)
        error = graph_connectivity_error(driver)
        if error is not None:
            return {"status": "unreachable", "uri": _safe_neo4j_uri(cfg.neo4j_uri), "error": error}
        with graph_session(driver, cfg.neo4j_database) as session:
            node_rows = session.run(
                "MATCH (n) WHERE NOT n:ProjectionMetadata RETURN count(n) AS node_count"
            ).data()
            edge_rows = session.run("MATCH ()-[r]->() RETURN count(r) AS rel_count").data()
            node_count = node_rows[0]["node_count"] if node_rows else 0
            edge_count = edge_rows[0]["rel_count"] if edge_rows else 0
            metadata = fetch_sync_metadata(session)
        return {
            "status": "connected",
            "node_count": node_count,
            "relationship_count": edge_count,
            "uri": _safe_neo4j_uri(cfg.neo4j_uri),
            **metadata,
        }
    except Exception as exc:
        return {
            "status": "error",
            "error": str(exc).replace(cfg.neo4j_uri, _safe_neo4j_uri(cfg.neo4j_uri)),
        }
    finally:
        if driver is not None:
            driver.close()


def graph_views(
    cfg: Settings,
    topic_id: str,
    *,
    speaker: str = "",
    quote_id: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Run the read-only analytical graph queries in one session."""
    driver = None
    try:
        if __package__:
            from .graph import (
                fetch_cross_tier_divergence,
                fetch_graphrag_subgraph,
                fetch_speaker_timeline,
                fetch_supersession_lineage,
                fetch_sync_metadata,
                get_driver,
                graph_connectivity_error,
                graph_session,
            )
        else:
            from media_quotes.graph import (
                fetch_cross_tier_divergence,
                fetch_graphrag_subgraph,
                fetch_speaker_timeline,
                fetch_supersession_lineage,
                fetch_sync_metadata,
                get_driver,
                graph_connectivity_error,
                graph_session,
            )

        driver = get_driver(cfg)
        error = graph_connectivity_error(driver)
        if error is not None:
            return {"status": "unreachable", "uri": _safe_neo4j_uri(cfg.neo4j_uri), "error": error}
        with graph_session(driver, cfg.neo4j_database) as session:
            return {
                "status": "connected",
                "sync": fetch_sync_metadata(session),
                "divergence": fetch_cross_tier_divergence(session, topic_id=topic_id),
                "context": fetch_graphrag_subgraph(session, topic_id=topic_id, limit=limit),
                "speaker": (
                    fetch_speaker_timeline(session, speaker, topic_id=topic_id)
                    if speaker.strip()
                    else []
                ),
                "lineage": (
                    fetch_supersession_lineage(session, quote_id) if quote_id.strip() else {}
                ),
            }
    except Exception as exc:
        return {
            "status": "error",
            "error": str(exc).replace(cfg.neo4j_uri, _safe_neo4j_uri(cfg.neo4j_uri)),
        }
    finally:
        if driver is not None:
            driver.close()


if st is not None and hasattr(st, "cache_data"):
    _latest_audit_cached = st.cache_data(ttl="30s", max_entries=32)(_latest_audit)
    latest_digests_cached = st.cache_data(ttl="30s", max_entries=32)(latest_digests)
    browse_all_quotes_cached = st.cache_data(ttl="30s", max_entries=16)(browse_all_quotes)
    collected_articles_cached = st.cache_resource(ttl="300s", max_entries=4)(collected_articles)
    _db_counts_cached = _make_db_counts_cached(
        st.cache_data(ttl=300, max_entries=8)(_db_counts_by_hash)
    )
else:  # pragma: no cover - Streamlit is optional for CLI imports
    _latest_audit_cached = _latest_audit
    latest_digests_cached = latest_digests
    browse_all_quotes_cached = browse_all_quotes
    collected_articles_cached = collected_articles
    _db_counts_cached = _make_db_counts_cached(_db_counts_by_hash)


def _seed_cookie_auth(
    state: MutableMapping[str, Any], token: str, now: float, password: str, token_secret: str
) -> bool:
    if (
        token
        and not state.get("authenticated", False)
        and _verify_auth_token(token, password, token_secret)
    ):
        state["authenticated"] = True
        state["auth_time"] = now
        return True
    return False


def _session_active(state: MutableMapping[str, Any], now: float) -> bool:
    """True only for an authenticated session inside the 8-hour auth_time window."""
    if not isinstance(state, Mapping) or not state.get("authenticated", False):
        return False
    auth_time = state.get("auth_time")
    if isinstance(auth_time, bool) or not isinstance(auth_time, (int, float)):
        return False
    return 0 <= now - auth_time < AUTH_TTL_SECONDS


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>])")


def _escape_md(text: str) -> str:
    """Escape Markdown control characters so scraped strings render literally."""
    return _MD_SPECIAL.sub(r"\\\1", text)


def _safe_link_url(url: str) -> str | None:
    """Allow only absolute http(s) URLs as Markdown link destinations."""
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return url.replace("(", "%28").replace(")", "%29")


def _render_overview(
    audit: dict[str, Any],
    gaps: list[dict[str, Any]],
    queue: list[dict[str, Any]],
    source_count: int,
    enabled_count: int,
    quotes: list[dict[str, Any]],
) -> None:
    with st.container(border=True):
        st.subheader("Run overview")
        by_source: dict[str, int] = {}
        for row in quotes:
            source_id = str(row.get("source_id") or "unknown")
            by_source[source_id] = by_source.get(source_id, 0) + 1
        quote_count = len(quotes)
        latest_rows = latest_quotes(quotes)
        pending = sum(
            1 for flag in queue if flag.get("state") in {"pending", "needs_evidence", "escalated"}
        )
        with st.container(horizontal=True):
            st.metric("Report date", str(audit.get("report_date", "none")), border=True)
            st.metric("Verified quotes (all live runs)", quote_count, border=True)
            st.metric("Coverage gaps", len(gaps), border=True)
            st.metric("Pending review", pending, border=True)
            st.metric("Enabled / registered", f"{enabled_count} / {source_count}", border=True)
        chart_data = [
            {"source_id": source_id, "quotes": count}
            for source_id, count in sorted(by_source.items(), key=lambda item: (-item[1], item[0]))
        ]
        if chart_data:
            st.bar_chart(
                chart_data,
                x="source_id",
                y="quotes",
                alt="Verified quotes by source across all live runs",
            )
        if latest_rows:
            st.subheader("Latest 5 quotes (all runs)")
            for row in latest_rows:
                person = _attribution_label(
                    str(row.get("speaker") or ""), str(row.get("article_author") or "")
                )
                source = str(row.get("source_name") or row.get("source_id") or "")
                url = str(row.get("article_url") or "")
                text = _escape_md(
                    str(row.get("quote_text_original") or row.get("quote_text_en") or "")
                )
                with st.container(border=True):
                    st.markdown(
                        f"*{row.get('publication_date') or ''}* · {text}",
                    )
                    if person and hasattr(st, "badge"):
                        st.badge(person)
                    elif person:
                        st.caption(person)
                    link = _safe_link_url(url)
                    if link:
                        st.markdown(f"[{_escape_md(source or 'Source')}]({link})")
                    elif source:
                        st.caption(_escape_md(source))


def _render_coverage(
    cfg: Settings,
    gaps: list[dict[str, Any]],
    sources: list[dict[str, str]],
    live_rows: list[dict[str, Any]],
) -> None:
    with st.container(border=True):
        st.subheader("Per-source coverage (all live runs)")
        if live_rows:
            names = {
                str(row.get("source_id")): str(row.get("source_name") or row.get("source_id") or "")
                for row in sources
            }
            by_source: dict[str, int] = {}
            for row in live_rows:
                source_id = str(row.get("source_id") or "unknown")
                by_source[source_id] = by_source.get(source_id, 0) + 1
            source_rows: list[dict[str, Any]] = [
                {
                    "source_id": source_id,
                    "source_name": names.get(source_id) or source_id,
                    "quotes": count,
                }
                for source_id, count in by_source.items()
            ]
            show_zero = st.checkbox(
                "Show sources with zero quotes", value=False, key="coverage_show_zero"
            )
            if not show_zero:
                source_rows = [
                    row
                    for row in source_rows
                    if int(str(row.get("quotes", row.get("quotes_found", 0)) or 0)) > 0
                ]
            source_rows.sort(
                key=lambda row: (
                    -int(str(row.get("quotes", row.get("quotes_found", 0)) or 0)),
                    str(row.get("source_name") or ""),
                )
            )
            st.dataframe(source_rows, hide_index=True, alt="Latest per-source coverage")
        else:
            st.write("No quote coverage found in any live run.")
        st.subheader("Source registry (T0 gate)")
        if sources:
            st.dataframe(sources, hide_index=True, alt="Registered sources and rights gate")
        else:
            st.write("No sources registered.")
        st.subheader("Per-source coverage by day")
        default_days = cfg.report_window_days if cfg.report_window_days in (7, 14, 30) else 14
        window_days = st.segmented_control(
            "Window", options=(7, 14, 30), default=default_days, key="coverage_window"
        )
        daily = coverage_from_quotes(live_rows, days=int(window_days or default_days))
        if daily:
            st.echarts_chart(
                coverage_heatmap_option(coverage_by_day_matrix(daily)),
                alt="Verified quotes per source and day across all live runs",
            )
        else:
            st.write("No quote coverage in the selected window.")
        st.subheader("Coverage gaps (latest snapshot)")
        if gaps:
            reasons: dict[str, int] = {}
            for row in gaps:
                reason = str(row.get("gap_reason") or row.get("status") or "unknown")
                reasons[reason] = reasons.get(reason, 0) + 1
            st.bar_chart(
                [
                    {"Reason": reason, "Gaps": count}
                    for reason, count in sorted(reasons.items(), key=lambda item: -item[1])
                ],
                x="Reason",
                y="Gaps",
                alt="Coverage gaps by reason",
            )
            with st.expander("Gap details"):
                st.dataframe(gaps, hide_index=True, alt="Latest coverage gaps")
        else:
            st.write("No gap report yet; run `mq run --date …`.")


def _render_digests(topic: str, digest_root: Path) -> None:
    with st.container(border=True):
        st.subheader("Latest digests")
        digests = latest_digests_cached(digest_root, topic_id=topic)
        if digests:
            for day, markdown in digests:
                with st.expander(day):
                    st.markdown(markdown)
        else:
            st.write("No digests generated yet for this topic.")


def _render_logs(cfg: Settings) -> None:
    with st.container(border=True):
        st.subheader("Recent logs")
        logs = recent_logs(cfg.logs_dir)
        if logs:
            events = [log_event(line) for line in logs]
            levels = sorted(
                {
                    str(event.get("level") or event.get("severity") or "info").upper()
                    for event in events
                }
            )
            selected_levels = st.multiselect("Levels", levels, key="log_levels")
            for event in events:
                label = str(event.get("event") or event.get("message") or "event")
                level = str(event.get("level") or event.get("severity") or "info")
                if selected_levels and level.upper() not in selected_levels:
                    continue
                with st.expander(f"{level.upper()} · {label}"):
                    if hasattr(st, "badge"):
                        st.badge(level.upper())
                    st.code(
                        json.dumps(event, indent=2, ensure_ascii=False, default=str),
                        language="json",
                    )
        else:
            st.write("No log files found.")


def _render_quotes(export_dir: Path, topic: str) -> None:
    with st.container(border=True):
        st.subheader("Browse quotes (read-only)")
        all_rows = browse_all_quotes_cached(export_dir, topic_id=topic)
        if not all_rows:
            st.caption("No JSONL quote files found. Run `mq run --date ...` first.")
            return
        rows = all_rows
        with st.expander("Filters", expanded=True):
            text = st.text_input("Quote or article contains", key="qb_text", type="search")
            run_options = sorted({str(row.get("run") or "") for row in all_rows if row.get("run")})
            selected_runs = st.multiselect("Runs", run_options, key="qb_runs")
            if selected_runs:
                rows = [row for row in rows if str(row.get("run")) in set(selected_runs)]
            source_names = {
                str(row.get("source_id")): str(row.get("source_name") or row.get("source_id"))
                for row in all_rows
                if row.get("source_id")
            }
            sources = st.multiselect(
                "Sources",
                sorted(source_names, key=lambda sid: source_names[sid].casefold()),
                format_func=lambda sid: source_names.get(sid, sid),
                key="qb_sources",
            )
            speaker_options = sorted(
                {
                    str(row.get("speaker") or "").strip()
                    for row in rows
                    if str(row.get("speaker") or "").strip()
                },
                key=str.casefold,
            )
            speakers = st.multiselect("Speakers", speaker_options, key="qb_speakers")
            section = st.text_input("Section", key="qb_section")
            date_range = st.date_input("Publication date", value=(), key="qb_dates")
            date_start = date_range[0].isoformat() if date_range else ""
            date_end = date_range[-1].isoformat() if date_range else ""
            include_obsolete = st.checkbox("Include obsolete", value=False, key="qb_obsolete")
        filtered = filter_quotes(
            rows,
            text=text,
            section_id=section,
            source_ids=sources,
            speakers=speakers,
            date_start=date_start,
            date_end=date_end,
            include_obsolete=include_obsolete,
        )
        if filtered:
            sections: dict[str, int] = {}
            for row in filtered:
                section_id = str(row.get("section_id") or "other")
                sections[section_id] = sections.get(section_id, 0) + 1
            st.bar_chart(
                [
                    {"Section": name, "Quotes": count}
                    for name, count in sorted(sections.items(), key=lambda item: -item[1])
                ],
                x="Section",
                y="Quotes",
                alt="Verified quotes by section",
            )
        dataframe_options: dict[str, Any] = {}
        if hasattr(st, "column_config"):
            dataframe_options["column_config"] = {
                "article_url": st.column_config.LinkColumn("Article")
            }
        st.dataframe(
            filtered,
            hide_index=True,
            alt="Governed verified quotes with article metadata",
            **dataframe_options,
        )
        st.caption(
            f"Showing {len(filtered)} of {len(rows)} selected quotes "
            f"(of {len(all_rows)} across all runs). "
            "Data is read-only; article bodies are not exported."
        )


def _render_articles(blob_dir: Path, sources: list[dict[str, str]]) -> None:
    with st.container(border=True):
        st.subheader("Collected articles")
        rows = collected_articles_cached(blob_dir, blob_dir.parent / "proof" / "raw")
        if not rows:
            st.write("No collected article metadata found.")
            return
        with st.expander("Filters", expanded=True):
            text = st.text_input("Title or URL contains", key="art_text", type="search")
            source_labels = {
                str(row.get("source_id")): str(row.get("source_name") or row.get("source_id") or "")
                for row in sources
            }
            source_options = sorted({row["source_id"] for row in rows})
            selected_sources = st.multiselect(
                "Sources",
                source_options,
                format_func=lambda sid: source_labels.get(sid, sid),
                key="art_sources",
            )
            date_range = st.date_input("Publication date", value=(), key="art_dates")
            start = date_range[0].isoformat() if date_range else ""
            end = date_range[-1].isoformat() if date_range else ""
            page_size = int(
                st.selectbox("Rows per page", (50, 100, 200, 500), index=2, key="art_page_size")
            )
        needle = text.strip().casefold()
        selected = {value.casefold() for value in selected_sources}
        filtered = [
            row
            for row in rows
            if (not needle or needle in f"{row['title']} {row['url']}".casefold())
            and (not selected or row["source_id"].casefold() in selected)
            and (not start or not row["published"] or row["published"] >= start)
            and (not end or not row["published"] or row["published"] <= end)
        ]
        pages = max(1, (len(filtered) + page_size - 1) // page_size)
        page = int(st.number_input("Page", min_value=1, max_value=pages, value=1, key="art_page"))
        offset = (page - 1) * page_size
        shown = filtered[offset : offset + page_size]
        dataframe_options: dict[str, Any] = {}
        if hasattr(st, "column_config"):
            dataframe_options["column_config"] = {"url": st.column_config.LinkColumn("Article")}
        st.dataframe(shown, hide_index=True, alt="Collected article metadata", **dataframe_options)
        st.caption(
            f"Page {page} of {pages} — showing {offset + 1 if shown else 0}"
            f"-{offset + len(shown)} of {len(filtered)} matching articles "
            f"({len(rows)} collected overall). Metadata only; article bodies are not exported."
        )


def _render_data(cfg: Settings, schema_sql: Path, queue: list[dict[str, Any]]) -> None:
    with st.container(border=True):
        st.subheader("Obsolescence review queue")
        if queue:
            st.dataframe(queue, hide_index=True, alt="Obsolescence review queue")
        else:
            st.write("No review flags in the latest audit.")

        st.subheader("Database schema summary")
        st.write(schema_summary(schema_sql))
        if cfg.persist_to_postgres:
            counts = database_summary(cfg)
            if "error" in counts:
                st.write(f"Postgres query failed: {counts['error']}")
            elif counts:
                st.subheader("Database row counts (read-only)")
                st.dataframe(
                    [{"table": name, "rows": rows} for name, rows in counts.items()],
                    hide_index=True,
                    alt="Read-only Postgres row counts",
                )
            else:
                st.write("Postgres is enabled but no counts were returned.")


def _render_graph(cfg: Settings, topic: str) -> None:
    with st.container(border=True):
        st.subheader("Graph projection (Neo4j)")
        speaker = st.text_input("Speaker name", key="graph_speaker")
        quote_id = st.text_input("Quote ID for lineage", key="graph_quote_id")
        limit = int(
            st.number_input(
                "Context quote limit",
                min_value=1,
                max_value=100,
                value=20,
                key="graph_limit",
            )
        )
        st.caption("Set filters, then load graph data. Results stay until you load again.")
        if st.button("Load graph data", key="graph_load") or "graph_result" not in st.session_state:
            st.session_state["graph_result"] = graph_views(
                cfg, topic, speaker=speaker, quote_id=quote_id, limit=limit
            )
        results = st.session_state["graph_result"]
        if results.get("status") != "connected":
            detail = results.get("error") or results.get("uri") or ""
            suffix = f" ({detail})" if detail else ""
            st.write(f"Graph status: {results.get('status')}{suffix}")
            return
        sync = results.get("sync") or {}
        if sync:
            st.caption(
                f"Last sync: {sync.get('last_synced_at', 'unknown')} — "
                f"{sync.get('quotes_projected', 0)} quotes projected, "
                f"{sync.get('error_count', 0)} errors."
            )
        st.subheader("Tier and region divergence")
        divergence = results.get("divergence") or []
        if divergence:
            chart_rows = [
                {
                    "Region": str(row.get("country_region") or "unknown"),
                    "Tier": f"Tier {row.get('tier', '?')}",
                    "Quotes": int(row.get("quote_count") or 0),
                }
                for row in divergence
            ]
            st.bar_chart(
                chart_rows,
                x="Region",
                y="Quotes",
                color="Tier",
                stack=True,
                alt="Verified quotes by country region, stacked by source tier",
            )
        else:
            st.write("No divergence data for this topic.")
        st.subheader("Tier, region and section mix")
        tiers: dict[str, dict[str, dict[str, int]]] = {}
        for row in divergence:
            tier = f"Tier {row.get('tier', '?')}"
            region = str(row.get("country_region") or "unknown")
            section = str(row.get("section_id") or "other")
            tiers.setdefault(tier, {}).setdefault(region, {})
            tiers[tier][region][section] = tiers[tier][region].get(section, 0) + int(
                row.get("quote_count") or 0
            )
        tree = [
            {
                "name": tier,
                "children": [
                    {
                        "name": region,
                        "children": [
                            {"name": section, "value": count} for section, count in regions.items()
                        ],
                    }
                    for region, regions in by_region.items()
                ],
            }
            for tier, by_region in tiers.items()
        ]
        if tree:
            st.echarts_chart(
                {"tooltip": {}, "series": [{"type": "treemap", "data": tree, "roam": False}]},
                alt="Quote counts by tier, region and section",
            )
        st.subheader("Speaker timeline")
        speaker_rows = results.get("speaker") or []
        if speaker.strip():
            if speaker_rows:
                per_day: dict[str, int] = {}
                for row in speaker_rows:
                    day = str(row.get("publication_date") or "")
                    per_day[day] = per_day.get(day, 0) + 1
                st.area_chart(
                    [{"Date": day, "Quotes": count} for day, count in sorted(per_day.items())],
                    x="Date",
                    y="Quotes",
                    alt=f"Quotes by {speaker} over time",
                )
                with st.expander(f"Quote rows for {speaker}"):
                    st.dataframe(speaker_rows, hide_index=True, alt=f"Quotes by {speaker}")
            else:
                st.write(f"No quotes found for {speaker!r}.")
        else:
            st.caption("Enter a speaker name to see their quotes over time.")
        st.subheader("GraphRAG context")
        context = results.get("context") or []
        if context:
            st.dataframe(context, hide_index=True, alt="Active quotes with graph metadata")
        else:
            st.write("No active quotes in the graph for this topic.")
        nodes: dict[str, dict[str, Any]] = {}
        links: list[dict[str, str]] = []
        for row in context[:12]:
            quote = str(row.get("quote_id") or "")
            if not quote:
                continue
            quote_name = f"Q {quote}"
            nodes.setdefault(quote_name, {"name": quote_name, "category": 0})
            source = str(row.get("source_id") or "")
            if source:
                source_name = f"S {source}"
                nodes.setdefault(source_name, {"name": source_name, "category": 1})
                links.append({"source": source_name, "target": quote_name})
            person = str(row.get("speaker") or "")
            if person and not person.startswith("http"):
                person_name = f"P {person[:40]}"
                nodes.setdefault(person_name, {"name": person_name, "category": 2})
                links.append({"source": person_name, "target": quote_name})
        if links:
            st.subheader("Quote network")
            st.echarts_chart(
                {
                    "tooltip": {},
                    "legend": [{"data": ["Quote", "Source", "Speaker"]}],
                    "series": [
                        {
                            "type": "graph",
                            "layout": "force",
                            "roam": True,
                            "label": {"show": False},
                            "data": list(nodes.values()),
                            "links": links,
                            "categories": [
                                {"name": "Quote"},
                                {"name": "Source"},
                                {"name": "Speaker"},
                            ],
                        }
                    ],
                },
                alt="Network of recent quotes, their sources and speakers",
            )
        st.subheader("Quote lineage")
        lineage = results.get("lineage") or {}
        if quote_id.strip():
            if lineage:
                st.json(lineage)
            else:
                st.write(f"Quote {quote_id!r} not found in the graph.")
        else:
            st.caption("Enter a quote ID to see its supersession chain.")


def _record_dagster_action(cfg: Settings, action: str, target: str, ok: bool, detail: str) -> None:
    """Keep a durable trail of dashboard mutations; never store credentials."""
    path = cfg.audit_dir / "dashboard-actions.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "action": action,
                        "target": target,
                        "ok": ok,
                        "detail": detail,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except OSError:
        logging.getLogger("media_quotes.dashboard").warning(
            "Could not record Dagster dashboard action"
        )


def _dagster_live(cfg: Settings, enabled: bool) -> None:
    ops = _dagster_ops()
    st.subheader("Active runs (auto-refresh 30s)")
    try:
        instance = ops.resolve_instance(cfg)
        rows = ops.active_runs(instance)
    except Exception as exc:
        st.caption(f"Could not read active runs: {type(exc).__name__}")
        return
    if not rows:
        st.caption("No queued or running Dagster runs.")
        return
    st.dataframe(rows, hide_index=True, alt="Active Dagster runs")
    for row in rows:
        run_id = row["run_id"]
        short = run_id[:8]
        with st.expander(f"Terminate {row['job']} ({short})"):
            typed = st.text_input(f"Type {short} to confirm", key=f"dagster_run_confirm_{short}")
            if st.button(
                "Terminate run",
                key=f"dagster_run_action_{short}",
                disabled=not (enabled and typed.strip() == short),
                width="content",
            ):
                result = ops.terminate_run(run_id)
                _record_dagster_action(cfg, "terminate_run", run_id, result.ok, result.message)
                if result.ok:
                    st.success("Termination requested.")
                    st.rerun()
                else:
                    st.error(result.message)


if st is not None and hasattr(st, "fragment"):
    _dagster_live = st.fragment(run_every="30s")(_dagster_live)


def _render_dagster(cfg: Settings) -> None:
    ops = _dagster_ops()
    with st.container(border=True):
        st.subheader("Dagster")
        try:
            instance = ops.resolve_instance(cfg)
            snap = ops.snapshot(instance)
        except Exception as exc:
            st.warning(f"Dagster instance unavailable: {type(exc).__name__}")
            st.caption("Set DAGSTER_HOME and DAGSTER_DATABASE_URL as for the Dagster daemon.")
            return
        st.caption(f"Instance: {snap['home'] or 'default'} · reads from Dagster storage")
        enabled = bool(getattr(cfg, "dashboard_allow_dagster_mutations", False))
        web_ok = bool(ops.webserver_available())
        if not enabled:
            st.info(
                "Control buttons are off. Set DASHBOARD_ALLOW_DAGSTER_MUTATIONS=true to enable."
            )
        elif not web_ok:
            st.warning(
                "Dagster webserver is not reachable at 127.0.0.1:3000; start it with "
                ".\\scripts\\ops\\run_dagster.ps1. Reads still work."
            )
        _dagster_live(cfg, enabled and web_ok)

        st.subheader("Automation")
        automation = snap["automation"]
        st.dataframe(
            [
                {key: row[key] for key in ("name", "kind", "status", "location")}
                for row in automation
            ],
            hide_index=True,
            alt="Dagster schedules and sensors",
        )
        st.caption("Live and blob-prune schedules can spend money or delete data.")
        for row in automation:
            running = str(row["status"]).upper() == "RUNNING"
            with st.expander(f"{row['name']} · {row['status']}"):
                typed = st.text_input(
                    f"Type {row['name']} to confirm",
                    key=f"dagster_auto_confirm_{row['name']}",
                )
                label = "Stop" if running else "Start"
                if st.button(
                    label,
                    key=f"dagster_auto_action_{row['name']}",
                    disabled=not (enabled and web_ok and typed.strip() == row["name"]),
                    width="content",
                ):
                    result = ops.toggle_automation(row, enable=not running)
                    _record_dagster_action(
                        cfg,
                        f"{label.lower()}_automation",
                        row["name"],
                        result.ok,
                        result.message,
                    )
                    if result.ok:
                        st.success(f"{label} requested for {row['name']}.")
                        st.rerun()
                    else:
                        st.error(result.message)

        st.subheader("Recent runs")
        st.dataframe(snap["runs"], hide_index=True, alt="Recent Dagster runs")


def main(settings: Settings | None = None) -> None:  # pragma: no cover
    """Launch the Streamlit app when installed; otherwise print deterministic guidance."""
    if st is None:
        print(guidance(settings))
        return
    st.set_page_config(page_title="Media quotes", layout="wide")
    cfg = settings or get_settings()

    # Password extraction: configuration first, Streamlit secrets fallback
    password_val: str | None = None
    if cfg.dashboard_password and cfg.dashboard_password.get_secret_value():
        password_val = cfg.dashboard_password.get_secret_value().strip()
    else:
        try:
            if hasattr(st, "secrets") and "DASHBOARD_PASSWORD" in st.secrets:
                val = st.secrets.get("DASHBOARD_PASSWORD")
                if val is not None:
                    password_val = str(val).strip()
        except Exception:
            password_val = None

    # Token secret extraction: configuration first, Streamlit secrets fallback
    token_secret_val: str | None = None
    if cfg.dashboard_token_secret and cfg.dashboard_token_secret.get_secret_value():
        token_secret_val = cfg.dashboard_token_secret.get_secret_value().strip()
    else:
        try:
            if hasattr(st, "secrets") and "DASHBOARD_TOKEN_SECRET" in st.secrets:
                val = st.secrets.get("DASHBOARD_TOKEN_SECRET")
                if val is not None:
                    token_secret_val = str(val).strip()
        except Exception:
            token_secret_val = None

    if not password_val:
        st.error("DASHBOARD_PASSWORD is not set; refusing to render internal material.")
        st.stop()
        return
    if not token_secret_val:
        st.error("DASHBOARD_TOKEN_SECRET is not set; refusing to render internal material.")
        st.stop()
        return

    # Authentication gate: per-session lockout and optional 7-day remembered cookie
    if hasattr(st, "session_state"):
        state = st.session_state
        now = time.time()
        clear_cookie = bool(state.pop(COOKIE_DISABLED_KEY, False))
        write_cookie = state.pop(COOKIE_WRITE_KEY, "")

        def _on_cookie_change() -> None:
            token = (st.session_state.get(COOKIE_BRIDGE_KEY) or {}).get("token") or ""
            if _seed_cookie_auth(
                st.session_state,
                str(token),
                time.time(),
                password_val or "",
                token_secret_val or "",
            ) and hasattr(st, "rerun"):
                st.rerun()

        _mount_auth_cookie(str(write_cookie), _on_cookie_change)
        cookie_state = state.get(COOKIE_BRIDGE_KEY) or {}
        cookie_token = "" if clear_cookie else str(cookie_state.get("token") or "")
        _seed_cookie_auth(
            state,
            cookie_token,
            now,
            password_val or "",
            token_secret_val or "",
        )

        if not _session_active(state, now):
            state.pop("auth_time", None)
            state["authenticated"] = False
            _seed_cookie_auth(
                state,
                cookie_token,
                now,
                password_val or "",
                token_secret_val or "",
            )

        if not state.get("authenticated", False):
            # This viewer's lockout never affects another viewer's session.
            locked_until = float(state.get("auth_locked_until", 0.0) or 0.0)
            if now < locked_until:
                st.error("Too many attempts. Wait 15 minutes before retrying.")
                st.stop()
                return
            if locked_until:
                state["auth_attempts"] = 0
                state["auth_locked_until"] = 0.0
            st.title("Media quotes — Login")
            form_ctx = st.form("login_form") if hasattr(st, "form") else None
            entered = ""
            remember = False
            submit = False
            if form_ctx is not None and hasattr(form_ctx, "__enter__"):
                with form_ctx:
                    entered = st.text_input("Dashboard password", type="password")
                    remember = st.checkbox("Remember me on this device", value=False)
                    submit = st.form_submit_button("Enter")
            else:
                entered = st.text_input("Dashboard password", type="password")
                submit = True

            if submit:
                if hmac.compare_digest(entered.encode("utf-8"), password_val.encode("utf-8")):
                    state["auth_attempts"] = 0
                    state["auth_locked_until"] = 0.0
                    state["authenticated"] = True
                    state["auth_time"] = now
                    if remember:
                        state[COOKIE_WRITE_KEY] = _make_auth_token(
                            password_val, token_secret_val or ""
                        )
                    if hasattr(st, "rerun"):
                        st.rerun()
                else:
                    attempts = int(state.get("auth_attempts", 0) or 0) + 1
                    state["auth_attempts"] = attempts
                    if attempts >= AUTH_MAX_ATTEMPTS:
                        state["auth_locked_until"] = now + AUTH_LOCK_SECONDS
                        st.error("Too many attempts. Wait 15 minutes before retrying.")
                    else:
                        st.error("Incorrect password.")
            st.stop()
            return
    else:
        entered = (
            st.text_input("Dashboard password", type="password")
            if hasattr(st, "text_input")
            else ""
        )
        if not hmac.compare_digest(str(entered).encode("utf-8"), password_val.encode("utf-8")):
            if hasattr(st, "warning"):
                st.warning("Enter the dashboard password to view internal material.")
            st.stop()
            return

    # Authenticated sidebar controls
    selected_topic = cfg.active_topic
    selected_run = "Canonical (latest)"
    if hasattr(st, "sidebar"):
        with st.sidebar:
            st.subheader("Session")
            if st.button("Log Out") and hasattr(st, "session_state"):
                st.session_state["authenticated"] = False
                st.session_state[COOKIE_DISABLED_KEY] = True
                st.session_state[COOKIE_WRITE_KEY] = "__clear__"
                if hasattr(st, "rerun"):
                    st.rerun()

            st.subheader("Topic")
            available_topics = [cfg.active_topic]
            if cfg.topics_dir.is_dir():
                for path in sorted(cfg.topics_dir.glob("*.json")):
                    if path.name.endswith(".schema.json"):
                        continue
                    if path.stem not in available_topics:
                        available_topics.append(path.stem)
            selected_topic = st.selectbox("Active topic", available_topics, index=0)

            st.subheader("Run")
            selected_run = st.selectbox(
                "Artifacts", ["Canonical (latest)", *run_scopes(cfg)], key="mq_run_scope"
            )
            if st.button("Refresh data", key="mq_refresh"):
                for cache in (getattr(st, "cache_data", None), getattr(st, "cache_resource", None)):
                    if cache is not None and hasattr(cache, "clear"):
                        cache.clear()
                if hasattr(st, "rerun"):
                    st.rerun()

    scope = None if selected_run == "Canonical (latest)" else selected_run
    audit_root = cfg.audit_dir if scope is None else cfg.audit_dir / "runs" / scope
    digest_root = cfg.digest_dir if scope is None else cfg.digest_dir / "runs" / scope

    audit = _latest_audit_cached(audit_root, topic_id=selected_topic)
    mode_desc = _mode_description(audit, cfg)
    st.title("Media quotes — operational dashboard")
    if hasattr(st, "badge"):
        st.badge(f"Mode: {mode_desc}")
    else:  # pragma: no cover - older Streamlit
        st.info(f"Mode: {mode_desc}")
    st.caption(
        f"Active topic: {selected_topic} · Snapshot: {selected_run} "
        "(gaps/digests) · Quotes and coverage: all live runs · Fixtures excluded"
    )

    live_rows = browse_all_quotes_cached(cfg.export_dir, topic_id=selected_topic)
    gap_rows = audit.get("coverage_gaps", [])
    gaps = [row for row in gap_rows if isinstance(row, dict)] if isinstance(gap_rows, list) else []
    queue_rows = audit.get("review_queue", [])
    queue = (
        [row for row in queue_rows if isinstance(row, dict)] if isinstance(queue_rows, list) else []
    )
    sources = registered_sources(cfg.sources_csv, settings=cfg)
    schema_sql = Path(__file__).resolve().parents[2] / "migrations" / "schema.sql"

    tabs = st.tabs(
        [
            ":material/dashboard: Overview",
            ":material/bolt: Dagster",
            ":material/description: Digests",
            ":material/format_quote: Quotes",
            ":material/article: Articles",
            ":material/public: Sources",
            ":material/database: Data",
            ":material/account_tree: Graphs",
            ":material/terminal: Logs",
        ],
        on_change="rerun",
    )
    (
        overview,
        dagster_tab,
        digests_tab,
        quotes_tab,
        articles_tab,
        sources_tab,
        data_tab,
        graph_tab,
        logs_tab,
    ) = tabs
    if overview.open:
        with overview:
            _render_overview(
                audit,
                gaps,
                queue,
                len(sources),
                sum(
                    1
                    for row in sources
                    if str(row.get("enabled", "")).lower() in {"true", "1", "yes"}
                ),
                live_rows,
            )
    if dagster_tab.open:
        with dagster_tab:
            _render_dagster(cfg)
    if digests_tab.open:
        with digests_tab:
            _render_digests(selected_topic, digest_root)
    if quotes_tab.open:
        with quotes_tab:
            _render_quotes(cfg.export_dir, selected_topic)
    if articles_tab.open:
        with articles_tab:
            _render_articles(cfg.blob_dir, sources)
    if sources_tab.open:
        with sources_tab:
            _render_coverage(cfg, gaps, sources, live_rows)
    if data_tab.open:
        with data_tab:
            _render_data(cfg, schema_sql, queue)
    if graph_tab.open:
        with graph_tab:
            if cfg.sync_to_neo4j:
                _render_graph(cfg, selected_topic)
            else:
                st.write("Set SYNC_TO_NEO4J=true to enable graph projection.")
    if logs_tab.open:
        with logs_tab:
            _render_logs(cfg)


__all__ = [
    "browse_all_quotes",
    "browse_quotes",
    "collected_articles",
    "coverage_by_day_matrix",
    "coverage_from_quotes",
    "coverage_heatmap_option",
    "daily_source_coverage",
    "database_summary",
    "filter_quotes",
    "graph_projection_summary",
    "graph_views",
    "guidance",
    "latest_digests",
    "latest_quotes",
    "log_event",
    "main",
    "recent_logs",
    "registered_sources",
    "run_scopes",
    "schema_summary",
]

if __name__ == "__main__":  # pragma: no cover - Streamlit script execution
    main()
