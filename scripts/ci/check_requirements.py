"""Fail when the tracked requirements.txt drifts from the locked uv export."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPORT_ARGS = (
    "uv",
    "export",
    "--extra",
    "dashboard",
    "--extra",
    "orchestration",
    "--extra",
    "extraction",
    "--extra",
    "llm",
    "--extra",
    "graph",
    "--no-dev",
    "--no-hashes",
    "-o",
)


def run_export(output: Path, root: Path) -> subprocess.CompletedProcess[str]:
    """Export the locked dependency set to ``output`` (injectable for contract tests)."""
    return subprocess.run(  # noqa: S603 - fixed argv, no untrusted input
        [*EXPORT_ARGS, str(output)], cwd=root, capture_output=True, text=True, check=False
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
