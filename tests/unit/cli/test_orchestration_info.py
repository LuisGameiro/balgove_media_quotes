from pathlib import Path

from conftest import settings_for
from media_quotes.cli import orchestration_info


def test_dagster_info_reports_effective_automation_state(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    settings = settings_for(tmp_path)
    monkeypatch.setenv("ENABLE_TIER1_SCHEDULES", "true")
    monkeypatch.setenv("ENABLE_REVIEW_SLA_SENSOR", "false")

    assert orchestration_info._do_dagster(settings) == 0
    out = capsys.readouterr().out

    assert "Process flags: ENABLE_TIER1_SCHEDULES=true" in out
    assert "Dotenv flags:" in out
    assert "Persisted automation:" in out
