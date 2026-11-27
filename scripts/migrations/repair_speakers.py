"""Preview or clear speakers that deterministic attribution would reject.

The original value is preserved in an audit event before it is cleared; quotes and text
are never deleted. Run without --execute for a JSON plan, with --execute to apply it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from media_quotes.adapters.quote_extractor import valid_speaker_name  # noqa: E402
from media_quotes.config import get_settings  # noqa: E402
from media_quotes.db.engine import create_db_engine, session_scope  # noqa: E402
from media_quotes.db.repository import (  # noqa: E402
    append_audit_events,
    finish_pipeline_run,
    start_pipeline_run,
)
from media_quotes.db.tables import quotes_table  # noqa: E402


def collect_suspects(session: Session) -> list[dict[str, str]]:
    rows = session.execute(
        select(
            quotes_table.c.quote_id,
            quotes_table.c.canonical_quote_id,
            quotes_table.c.speaker,
        ).where(quotes_table.c.speaker.is_not(None))
    ).all()
    return [
        {"quote_id": str(row[0]), "canonical_quote_id": str(row[1]), "speaker": str(row[2])}
        for row in rows
        if str(row[2]).strip() and not valid_speaker_name(str(row[2]))
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="clear suspect speakers")
    args = parser.parse_args(argv)

    engine = create_db_engine(get_settings())
    run_id = f"speaker-repair-{datetime.now(UTC).date().isoformat()}"
    with session_scope(engine) as session:
        suspects = collect_suspects(session)
        counts = Counter(item["speaker"] for item in suspects)
        plan = {
            "run_id": run_id,
            "suspect_rows": len(suspects),
            "distinct_suspect_speakers": len(counts),
            "top_suspects": counts.most_common(10),
            "executed": bool(args.execute),
        }
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        if not args.execute or not suspects:
            return 0
        events = [
            {
                "run_id": run_id,
                "trace_id": run_id,
                "step": "speaker_repair",
                "entity_type": "quote",
                "entity_id": item["canonical_quote_id"],
                "status": "cleared",
                "original_speaker": item["speaker"],
                "reason": "deterministic_attribution_policy",
            }
            for item in suspects
        ]
        start_pipeline_run(
            session,
            run_id=run_id,
            pipeline="speaker_repair",
            partition_date=datetime.now(UTC).date(),
            stats={"suspect_rows": len(suspects)},
            commit=False,
        )
        append_audit_events(session, events, commit=False)
        finish_pipeline_run(session, run_id=run_id, status="succeeded", stats={}, commit=False)
        session.execute(
            text(
                "UPDATE quotes SET speaker = NULL, speaker_resolved = false "
                "WHERE quote_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [item["quote_id"] for item in suspects]},
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
