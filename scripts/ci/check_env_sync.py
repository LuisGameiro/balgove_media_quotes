"""Validate .env.example against Settings and a local .env against the template."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_ASSIGNMENT = re.compile(r"^\s*#?\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")
# config.py derives these output dirs from OUTPUT_DIR; they are not independent Settings inputs.
_DERIVED_DIRS = frozenset({"DIGEST_DIR", "BLOB_DIR", "AUDIT_DIR", "EXPORT_DIR", "LOGS_DIR"})
# Documented outside Settings and consumed by Dagster or the OTLP collector.
_DOCUMENTED_NON_SETTINGS = frozenset(
    {
        "DAGSTER_HOME",
        "OTELCOL_EXPORTER_OTLP_ENDPOINT",
        "OTELCOL_EXPORTER_OTLP_TOKEN",
    }
)


def env_keys(path: Path, *, active_only: bool = False) -> set[str]:
    """Return assignment keys; commented-out keys are included unless ``active_only``."""
    keys: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        match = _ASSIGNMENT.match(line)
        if match and not (active_only and line.lstrip().startswith("#")):
            keys.add(match.group(1))
    return keys


def known_setting_keys() -> set[str]:
    """Every env name the application actually consumes."""
    sys.path.insert(0, str(ROOT / "src"))
    from media_quotes.config import Settings

    return {name.upper() for name in Settings.model_fields}


def check_template(
    example: Path, known: set[str] | None = None, derived: set[str] | None = None
) -> tuple[str, int]:
    """Fail on stale template keys *and* on consumed Settings keys the template forgot."""
    keys = env_keys(example)
    valid = known if known is not None else known_setting_keys()
    ignored = derived if derived is not None else _DERIVED_DIRS
    stale = sorted(keys - valid - _DOCUMENTED_NON_SETTINGS)
    if stale:
        return f"env sync: FAIL template keys not consumed by Settings: {stale}", 1
    missing = sorted((valid - keys) - ignored)
    if missing:
        return f"env sync: FAIL Settings keys missing from template: {missing}", 1
    return f"env sync: template ok ({len(keys)} keys)", 0


def check_local(example: Path, local: Path) -> tuple[str, int]:
    """Only active template assignments are mandatory; commented optional examples are not."""
    mandatory = env_keys(example, active_only=True)
    known = env_keys(example) | _DOCUMENTED_NON_SETTINGS
    actual = env_keys(local, active_only=True)
    missing = sorted(mandatory - actual)
    if missing:
        return f"env sync: FAIL missing in .env: {missing}", 1
    extra = sorted(actual - known)
    if extra:
        return f"env sync: FAIL unknown local keys: {extra}", 1
    return f"env sync: local ok ({len(actual)} keys)", 0


def main() -> int:
    example = ROOT / ".env.example"
    message, code = check_template(example)
    print(message)
    if code:
        return code
    local = ROOT / ".env"
    if not local.exists():
        print("env sync: skipped local check (no .env)")
        return 0
    message, code = check_local(example, local)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
