"""Quarterly restore runner selects real evidence and cleans up only its scratch DB."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts.ops import quarterly_restore_rehearsal as quarterly


def test_latest_drill_date_uses_newest_passing_nonempty_canonical_export(tmp_path: Path) -> None:
    export = tmp_path / "export"
    audit = tmp_path / "audit"
    export.mkdir()
    audit.mkdir()
    (export / "quotes-2026-11-26.jsonl").write_text('{"quote_id":"old"}\n', encoding="utf-8")
    (export / "quotes-2026-11-27.jsonl").write_text('{"quote_id":"new"}\n', encoding="utf-8")
    (export / "quotes-2026-11-28.jsonl").write_text(
        '{"quote_id":"failed-gates"}\n', encoding="utf-8"
    )
    (export / "quotes-not-a-date.jsonl").write_text('{"quote_id":"invalid"}\n', encoding="utf-8")
    for day, gates_pass in (("2026-11-27", True), ("2026-11-28", False)):
        (audit / f"audit-{day}.json").write_text(
            json.dumps({"checks": {"gates_pass": gates_pass}}), encoding="utf-8"
        )

    assert quarterly.latest_drill_date(export, audit) == "2026-11-27"


def test_latest_drill_date_fails_without_real_export(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="No passing, non-empty canonical quotes export"):
        quarterly.latest_drill_date(tmp_path, tmp_path)


def test_scratch_database_name_is_sql_safe() -> None:
    name = quarterly.scratch_database_name(datetime(2026, 11, 28, 22, 0, tzinfo=UTC))
    assert name.startswith("mq_restore_20261128220000_")
    assert quarterly._SCRATCH_NAME.fullmatch(name)


class _Connection:
    def __init__(self, statements: list[str]) -> None:
        self.statements = statements

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, statement: object) -> None:
        self.statements.append(str(statement))


class _Engine:
    def __init__(self, statements: list[str]) -> None:
        self.statements = statements
        self.disposed = False

    def connect(self) -> _Connection:
        return _Connection(self.statements)

    def dispose(self) -> None:
        self.disposed = True


@pytest.mark.parametrize("fail", [False, True])
def test_runner_creates_and_drops_only_generated_scratch_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fail: bool
) -> None:
    export = tmp_path / "export"
    audit = tmp_path / "audit"
    export.mkdir()
    audit.mkdir()
    (export / "quotes-2026-11-27.jsonl").write_text('{"quote_id":"real"}\n', encoding="utf-8")
    (audit / "audit-2026-11-27.json").write_text(
        json.dumps({"checks": {"gates_pass": True}}), encoding="utf-8"
    )
    settings = SimpleNamespace(
        database_url_value="postgresql+psycopg://news:secret@127.0.0.1:5432/news",
        export_dir=export,
        audit_dir=audit,
    )
    statements: list[str] = []
    engine = _Engine(statements)
    calls: list[list[str]] = []

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(quarterly, "get_settings", lambda: settings)
    monkeypatch.setattr(quarterly, "create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(quarterly.shutil, "which", lambda name: "pwsh")

    def fake_run(args: list[str], **kwargs: object) -> None:
        calls.append(args)
        env = kwargs["env"]
        assert isinstance(env, dict)
        assert env["DATABASE_URL"] == settings.database_url_value
        if fail:
            raise RuntimeError("child failed with postgresql+psycopg://news:secret@db/scratch")

    monkeypatch.setattr(quarterly.subprocess, "run", fake_run)

    assert quarterly.run_rehearsal(tmp_path) == (1 if fail else 0)
    assert engine.disposed is True
    assert len(statements) == 2
    assert statements[0].startswith('CREATE DATABASE "mq_restore_')
    assert statements[1].startswith('DROP DATABASE IF EXISTS "mq_restore_')
    assert statements[0].split('"')[1] == statements[1].split('"')[1]
    assert "-CleanupArtifacts" in calls[0]
    assert calls[0][-2:] == ["-PostgresClientImage", "postgres:16-alpine"]
    assert "2026-11-27" in calls[0]

    evidence_path = next((tmp_path / "audit" / "restore-rehearsals").glob("*.json"))
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["scratch_database"] in evidence_path.name
    assert evidence["status"] == ("failed" if fail else "pass")
    assert evidence["error_type"] == ("RuntimeError" if fail else None)
    assert "secret" not in evidence_path.read_text(encoding="utf-8")
