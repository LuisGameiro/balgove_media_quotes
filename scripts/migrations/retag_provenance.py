"""Retire the legacy ``live_bing`` provenance from local artifacts.

Bing discovery was removed; the text those records carried was still fetched from the
original publisher, so retagging them as ``live_feed`` preserves the evidence.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LEGACY = "live_bing"
CURRENT = "live_feed"


def _retag(value: Any) -> tuple[Any, bool]:
    if isinstance(value, dict):
        changed = False
        for key, item in value.items():
            updated, hit = _retag(item)
            value[key] = updated
            changed = changed or hit
        if value.get("provenance") == LEGACY:
            value["provenance"] = CURRENT
            changed = True
        return value, changed
    if isinstance(value, list):
        changed = False
        for index, item in enumerate(value):
            updated, hit = _retag(item)
            value[index] = updated
            changed = changed or hit
        return value, changed
    return value, False


def _flag_key(flag: dict[str, Any]) -> str:
    """Real flags nest their id under evidence; flat ids are the legacy shape."""
    return str((flag.get("evidence") or {}).get("old_quote_id") or flag.get("quote_id"))


def retag_artifacts(root: Path, dry_run: bool = False) -> int:
    """Retag JSON/JSONL artifacts under root; return the number of files to be changed."""
    changed = 0
    for path in sorted(root.rglob("*.jsonl")):
        lines: list[str] = []
        dirty = False
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                lines.append(line)
                continue
            record, hit = _retag(json.loads(line))
            if hit:
                line = json.dumps(record, ensure_ascii=False, sort_keys=True)
                dirty = True
            lines.append(line)
        if dirty:
            if not dry_run:
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            changed += 1

    for path in sorted(root.rglob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        updated, hit = _retag(payload)
        if hit:
            if not dry_run:
                path.write_text(
                    json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
            changed += 1
        if path.name == "review-queue-live_bing.json":
            changed += 1
            if not dry_run:
                target = path.with_name("review-queue-live_feed.json")
                if target.exists():
                    existing = json.loads(target.read_text(encoding="utf-8"))
                    seen = {_flag_key(flag) for flag in existing.get("flags", [])}
                    existing.setdefault("flags", []).extend(
                        flag for flag in updated.get("flags", []) if _flag_key(flag) not in seen
                    )
                    target.write_text(
                        json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                    )
                    path.unlink()
                else:
                    path.rename(target)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", help="write changes; plan-only by default"
    )
    args = parser.parse_args(argv)
    changed = retag_artifacts(ROOT / "var/output", dry_run=not args.execute)
    verb = "retagged" if args.execute else "would retag"
    print(f"{verb} {changed} artifact(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
