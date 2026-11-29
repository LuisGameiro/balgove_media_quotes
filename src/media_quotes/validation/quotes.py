"""Derived quote export validation."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import jsonschema

from ..enums import APPROVED_RIGHTS, PERMITTED_ACCESS

# jsonschema's built-in `date` check uses the stdlib, but `date-time` and `uri` need the
# optional format extras. Register stdlib-backed checks so an unformatted validator never
# silently accepts a broken timestamp or URL (no extra dependency or lockfile churn).
_FORMAT_CHECKER = jsonschema.FormatChecker()


def _is_date_time(value: object) -> bool:
    if not isinstance(value, str):
        return True
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return "T" in value


def _is_uri(value: object) -> bool:
    if not isinstance(value, str):
        return True
    parsed = urlsplit(value)
    return bool(parsed.scheme and parsed.netloc)


_FORMAT_CHECKER.checks("date-time")(_is_date_time)
_FORMAT_CHECKER.checks("uri")(_is_uri)


def check_quotes(
    store: Path,
    sources: dict[str, dict[str, str]],
    sections: set[str],
    schema: dict[str, Any],
    errors: list[str],
    *,
    translation_mode: str = "translate",
) -> None:
    if not store.exists():
        return
    validator = jsonschema.Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)
    with store.open(encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            where = f"{store.name} line {lineno}"
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"{where}: invalid JSON ({exc.msg})")
                continue
            if not isinstance(record, dict):
                errors.append(f"{where}: record must be a JSON object")
                continue
            try:
                validator.validate(record)
            except jsonschema.ValidationError as exc:
                path = ".".join(str(part) for part in exc.path)
                errors.append(f"{where}: schema error at {path}: {exc.message}")
            source = sources.get(record.get("source_id", ""))
            if source is None:
                errors.append(f"{where}: unknown source_id {record.get('source_id')!r}")
            else:
                for key, column in (
                    ("source_type", "source_type"),
                    ("source_country_region", "country_region"),
                    ("claim_only", "claim_only"),
                    ("rights_status", "rights_status"),
                    ("access_mode", "access_mode"),
                    ("license_reference", "license_reference"),
                    ("discovery_method", "discovery_method"),
                ):
                    raw = source.get(column, "")
                    expected: Any = raw == "true" if column == "claim_only" else raw
                    if record.get(key) != expected:
                        errors.append(f"{where}: {key} does not match sources.csv ({expected!r})")
                try:
                    expected_tier = int(source.get("tier", ""))
                except (TypeError, ValueError):
                    errors.append(f"{where}: sources.csv tier is not an integer")
                    expected_tier = None
                if expected_tier is not None and record.get("source_tier") != expected_tier:
                    errors.append(f"{where}: source_tier does not match sources.csv")
                if source["rights_status"] == "blocked":
                    errors.append(f"{where}: quote cannot be stored from a blocked source")
                elif (
                    source["rights_status"] not in APPROVED_RIGHTS
                    or source["access_mode"] not in PERMITTED_ACCESS
                ):
                    errors.append(
                        f"{where}: quote cannot be stored from an unapproved source "
                        f"(rights={source['rights_status']!r}, access={source['access_mode']!r})"
                    )

            if record.get("section_id") not in sections:
                errors.append(f"{where}: unknown section_id {record.get('section_id')!r}")
            pub = record.get("publication_date", "")
            qid = record.get("quote_id", "")
            if re.fullmatch(r"Q-\d{8}-\d{4}", qid) and not qid.startswith(
                "Q-" + pub.replace("-", "") + "-"
            ):
                errors.append(f"{where}: quote_id date does not match publication_date")
            if "extraction_date" in record:
                try:
                    extracted = datetime.fromisoformat(
                        str(record["extraction_date"]).replace("Z", "+00:00")
                    ).date()
                except (ValueError, TypeError):
                    errors.append(f"{where}: invalid extraction_date {record['extraction_date']!r}")
                else:
                    try:
                        published = date.fromisoformat(str(pub))
                    except ValueError:
                        pass  # invalid publication_date is reported by the schema format check
                    else:
                        if extracted < published:
                            errors.append(f"{where}: extraction_date precedes publication_date")
            verification = record.get("verification", {})
            if (
                not isinstance(verification, dict)
                or not verification.get("verbatim_match")
                or not verification.get("metadata_verified")
            ):
                errors.append(
                    f"{where}: quote cannot be stored without both verification flags true"
                )
            if record.get("is_obsolete") and not record.get("obsolete_reason"):
                errors.append(f"{where}: obsolete quotes need an obsolete_reason")
            quote_language = record.get("quote_language") or ""
            needs_translation = record.get("source_language") not in (None, "en") or (
                quote_language not in ("", "en", "und")
            )
            if (
                translation_mode == "translate"
                and needs_translation
                and not record.get("quote_text_en")
            ):
                errors.append(f"{where}: non-English quotes need quote_text_en")
