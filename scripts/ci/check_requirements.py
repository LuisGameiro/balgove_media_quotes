"""Fail when the tracked requirements.txt drifts from the locked uv export."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Playwright is an opt-in dependency group for a specific extraction route, not a default extra.
EXCLUDED_EXTRAS = frozenset({"render"})


def export_args(root: Path) -> tuple[str, ...]:
    """Build the export argv from the declared optional dependency groups."""
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    extras = pyproject["project"].get("optional-dependencies", {})
    args = ["uv", "export"]
    for extra in sorted(set(extras) - EXCLUDED_EXTRAS):
        args.extend(("--extra", extra))
    args.extend(("--no-dev", "--no-hashes", "-o"))
    return tuple(args)


def run_export(output: Path, root: Path) -> subprocess.CompletedProcess[str]:
    """Export the locked dependency set to ``output`` (injectable for contract tests)."""
    return subprocess.run(  # noqa: S603 - fixed argv, no untrusted input
        [*export_args(root), str(output)], cwd=root, capture_output=True, text=True, check=False
    )


def check_requirements(*, root: Path = ROOT, target: Path | None = None) -> tuple[str, int]:
    tracked = target or root / "requirements.txt"
    with tempfile.TemporaryDirectory(prefix="mq-requirements-") as tmp:
        exported = Path(tmp) / "requirements.txt"
        result = run_export(exported, root)
        if result.returncode != 0:
            return f"requirements: FAIL uv export exited {result.returncode}: {result.stderr}", 1
        # uv writes the -o path into the generated header; compare the same bytes
        # the tracked file would have if it had been exported in place.
        fresh = exported.read_text(encoding="utf-8").replace(str(exported), "requirements.txt")
    current = tracked.read_text(encoding="utf-8")
    if current != fresh:
        return (
            "requirements: FAIL requirements.txt is stale; regenerate with the uv export command"
        ), 1
    return "requirements: ok", 0


def main() -> int:
    message, code = check_requirements()
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
