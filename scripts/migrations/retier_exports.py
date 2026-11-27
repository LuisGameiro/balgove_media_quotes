"""Retier stored quote exports after a source tier remap.

Regenerated exports carry the new tiers automatically; this only repairs artifacts
created before the remap so `mq doctor` keeps validating local history.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from media_quotes.registry import load_sources_csv  # noqa: E402


def retier_exports(root: Path, sources_csv: Path, dry_run: bool = False) -> int:
    """Update source_tier in every quotes-*.jsonl under root; return changed record count."""
    tiers = {row.source_id: row.tier for row in load_sources_csv(sources_csv)}
    changed = 0
    for path in sorted(root.rglob("quotes-*.jsonl")):
        lines: list[str] = []
        dirty = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                lines.append(line)
                continue
            record = json.loads(line)
            source_id = record.get("source_id")
            current = tiers.get(source_id) if isinstance(source_id, str) else None
            if current is not None and record.get("source_tier") != current:
                record["source_tier"] = current
                line = json.dumps(record, ensure_ascii=False, sort_keys=True)
                changed += 1
                dirty = True
            lines.append(line)
        if dirty and not dry_run:
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", help="write changes; plan-only by default"
    )
    args = parser.parse_args(argv)
    changed = retier_exports(
        ROOT / "var/output", ROOT / "data/sources.csv", dry_run=not args.execute
    )
    verb = "retiered" if args.execute else "would retier"
    print(f"{verb} {changed} quote record(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
