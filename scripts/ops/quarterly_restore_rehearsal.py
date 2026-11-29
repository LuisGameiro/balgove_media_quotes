"""Run the guarded restore rehearsal with a fresh scratch database and cleanup."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from media_quotes.config import get_settings
from media_quotes.processing.export import atomic_write_text

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRATCH_NAME = re.compile(r"^mq_restore_\d{14}_[0-9a-f]{8}$")


def latest_drill_date(export_dir: Path, audit_dir: Path) -> str:
    """Return the newest non-empty canonical export whose audit gates passed."""
    for path in sorted(export_dir.glob("quotes-*.jsonl"), reverse=True):
        day = path.stem.removeprefix("quotes-")
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        audit_path = audit_dir / f"audit-{day}.json"
        if not audit_path.is_file():
            continue
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        if audit.get("checks", {}).get("gates_pass") is not True:
            continue
        with path.open(encoding="utf-8") as handle:
            if any(line.strip() for line in handle):
                return day
    raise RuntimeError(f"No passing, non-empty canonical quotes export found under {export_dir}")


def scratch_database_name(now: datetime) -> str:
    """Generate an identifier that is unique and safe to interpolate into SQL."""
    name = f"mq_restore_{now:%Y%m%d%H%M%S}_{uuid4().hex[:8]}"
    if not _SCRATCH_NAME.fullmatch(name):
        raise RuntimeError("Generated scratch database name failed the safety check")
    return name


def run_rehearsal(repo_root: Path = _REPO_ROOT) -> int:
    os.chdir(repo_root)
    settings = get_settings()
    started = datetime.now(UTC)
    scratch_name = scratch_database_name(started)
    source_url = make_url(settings.database_url_value)
    engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    created = False
    failure: str | None = None

    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{scratch_name}"'))
        created = True

        scratch_url = source_url.set(database=scratch_name).render_as_string(hide_password=False)
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if shell is None:
            raise RuntimeError("PowerShell is required for the restore rehearsal")
        subprocess.run(  # noqa: S603 - fixed project script and generated scratch arguments
            [
                shell,
                "-NoLogo",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(repo_root / "scripts" / "ops" / "backup_restore_rehearsal.ps1"),
                "-ScratchDatabaseUrl",
                scratch_url,
                "-DrillDate",
                latest_drill_date(settings.export_dir, settings.audit_dir),
                "-CleanupArtifacts",
                "-PostgresClientImage",
                "postgres:16-alpine",
            ],
            cwd=repo_root,
            env={**os.environ, "DATABASE_URL": settings.database_url_value},
            check=True,
        )
    except Exception as exc:
        # Exception text can contain the scratch URL and its password.
        failure = type(exc).__name__
    finally:
        if created:
            try:
                with engine.connect() as connection:
                    connection.execute(
                        text(f'DROP DATABASE IF EXISTS "{scratch_name}" WITH (FORCE)')
                    )
            except Exception as exc:
                failure = failure or f"cleanup:{type(exc).__name__}"
                print(f"Scratch database cleanup failed for {scratch_name}: {type(exc).__name__}")
        engine.dispose()

    completed = datetime.now(UTC)
    evidence = {
        "status": "pass" if failure is None else "failed",
        "started_at": started.isoformat(),
        "completed_at": completed.isoformat(),
        "scratch_database": scratch_name,
        "error_type": failure,
        "script": "scripts/ops/backup_restore_rehearsal.ps1",
    }
    evidence_dir = settings.audit_dir / "restore-rehearsals"
    evidence_path = evidence_dir / f"restore-{started:%Y%m%dT%H%M%SZ}-{scratch_name}.json"
    atomic_write_text(evidence_path, json.dumps(evidence, indent=2) + "\n")
    print(json.dumps({**evidence, "evidence": str(evidence_path)}, indent=2))
    return 0 if failure is None else 1


if __name__ == "__main__":
    sys.exit(run_rehearsal())
