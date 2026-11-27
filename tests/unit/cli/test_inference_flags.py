"""The --inference flag is uniform across mq run and mq backfill."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from pydantic import SecretStr

from conftest import settings_for
from media_quotes import cli
from media_quotes.config import Settings


def test_inference_flag_defaults_and_paid_flags() -> None:
    parser = cli.app._build_parser()
    assert parser.parse_args(["run"]).inference == "env"
    assert parser.parse_args(["backfill"]).inference == "offline"
    assert parser.parse_args(["run", "--inference", "offline"]).inference == "offline"
    args = parser.parse_args(["backfill", "--inference", "env", "--allow-paid", "--max-calls", "3"])
    assert (args.inference, args.allow_paid, args.max_calls) == ("env", True, 3)


def test_deprecated_offline_flag_is_rejected_but_inference_offline_remains() -> None:
    parser = cli.app._build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--offline"])
    assert parser.parse_args(["run", "--inference", "offline"]).inference == "offline"


def test_main_applies_offline_inference_for_a_single_run(monkeypatch, tmp_path: Path) -> None:
    settings = settings_for(
        tmp_path,
        llm_provider="openrouter",
        llm_model_snapshot="openai/gpt-4o-mini-2024-07-18",
        openrouter_api_key=SecretStr("placeholder"),
    )
    captured: dict[str, object] = {}
    monkeypatch.setattr(cli.app, "get_settings", lambda: settings)
    monkeypatch.setattr(cli.app, "configure_observability", lambda _settings: None)
    monkeypatch.setattr(
        "media_quotes.cli.run._do_run",
        lambda effective, **kwargs: captured.update(settings=effective, kwargs=kwargs) or 0,
    )
    assert cli.app.main(["run", "--date", "2026-11-23", "--inference", "offline"]) == 0
    effective = cast(Settings, captured["settings"])
    assert effective.llm_provider == "local"
    assert effective.translation_mode == "off"
    assert effective.ai_judge_mode == "off"
