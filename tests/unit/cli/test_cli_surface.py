"""CLI surface contract: canonical nested commands, exact flags and legacy aliases."""

from __future__ import annotations

import argparse
import sys
from typing import Any, cast

import pytest

from conftest import settings_for  # type: ignore[import-not-found]
from media_quotes.cli.app import _build_parser, _normalize_argv, cli_entry, main
from media_quotes.cli.common import EXIT_OK
from media_quotes.config import Settings

EXPECTED_FLAGS: dict[str, set[str]] = {
    "doctor": set(),
    "preflight": {"--no-probe", "--llm-chat-probe"},
    "bootstrap": {"--allow-legacy-retag"},
    "run": {
        "--dry-run",
        "--date",
        "--topic",
        "--run-id",
        "--verbose",
        "--from-blobs",
        "--live",
        "--tier",
        "--inference",
    },
    "fetch": {"--date", "--topic", "--source-id", "--limit", "--live"},
    "audit run": {"--date", "--topic", "--run-id", "--out", "--provenance"},
    "audit quotes": {
        "--date",
        "--topic",
        "--limit",
        "--max-cost",
        "--execute",
        "--provenance",
        "--source-id",
    },
    "audit data": {
        "--date",
        "--topic",
        "--limit",
        "--max-cost",
        "--execute",
        "--provenance",
        "--source-id",
        "--apply",
    },
    "logs": {"--run-id", "--trace-id"},
    "eval": {"--date", "--gold-set", "--split", "--full"},
    "sources": {
        "--action",
        "--tier",
        "--rights-status",
        "--source-id",
        "--name",
        "--homepage-url",
        "--feed-url",
        "--language",
        "--country-region",
        "--probe",
        "--live",
        "--max-cost",
        "--topic",
    },
    "topics": {"--action", "--topic", "--name", "--description"},
    "version": set(),
    "backfill": {
        "--from",
        "--to",
        "--max-cost",
        "--source-id",
        "--execute",
        "--from-blobs",
        "--live",
        "--retry-empty",
        "--retry-partial",
        "--browser",
        "--inference",
        "--allow-paid",
        "--max-calls",
        "--dry-run",
        "--topic",
    },
    "digest": {"--date", "--topic", "--out", "--provenance"},
    "export": {
        "--date",
        "--topic",
        "--out",
        "--provenance",
        "--from-db",
        "--context",
        "--max-tokens",
    },
    "dashboard": set(),
    "dagster": set(),
    "maintenance review": {
        "--action",
        "--quote-id",
        "--verdict",
        "--reason-code",
        "--provenance",
    },
    "maintenance prune": {"--tombstones", "--execute", "--dry-run", "--ack-no-references"},
    "maintenance purge-fixtures": {"--execute", "--dry-run"},
    "maintenance reverify": {"--execute"},
    "maintenance retention": set(),
    "maintenance restore-drill": {"--date", "--topic", "--provenance", "--reference", "--from-db"},
    "graph init": set(),
    "graph status": set(),
    "graph sync": {"--date", "--topic", "--from-db", "--include-fixtures"},
    "graph lineage": {"--quote-id"},
    "graph speaker": {"--name", "--topic"},
    "graph divergence": {"--section", "--topic"},
    "graph context": {"--section", "--max-tokens", "--limit", "--topic"},
}

TOP_LEVEL_COMMANDS = {
    "batch",
    "doctor",
    "preflight",
    "bootstrap",
    "run",
    "fetch",
    "audit",
    "logs",
    "eval",
    "sources",
    "topics",
    "version",
    "backfill",
    "digest",
    "export",
    "dashboard",
    "dagster",
    "maintenance",
    "graph",
}


def _subparsers(node: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    action = next(a for a in node._actions if isinstance(a, argparse._SubParsersAction))
    return cast("dict[str, argparse.ArgumentParser]", action.choices)


def _node(command_path: str) -> argparse.ArgumentParser:
    node = _build_parser()
    for token in command_path.split():
        node = _subparsers(node)[token]
    return node


def _options(node: argparse.ArgumentParser) -> set[str]:
    return {
        option
        for action in node._actions
        for option in action.option_strings
        if option not in {"-h", "--help"}
    }


def test_top_level_commands_have_no_legacy_duplicates() -> None:
    assert set(_subparsers(_build_parser())) == TOP_LEVEL_COMMANDS


@pytest.mark.parametrize(("path", "expected"), EXPECTED_FLAGS.items())
def test_command_exposes_exactly_its_consumed_flags(path: str, expected: set[str]) -> None:
    assert _options(_node(path)) == expected


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--trace-id", "t"],
        ["run", "--out", "x.md"],
        ["doctor", "--date", "2026-11-19"],
        ["bootstrap", "--dry-run"],
        ["version", "--verbose"],
        ["dashboard", "--topic", "ukraine-war"],
        ["sources", "--backfill"],
        ["backfill", "--date", "2026-11-19"],
        ["backfill", "--run-id", "r"],
        ["backfill", "--trace-id", "t"],
        ["backfill", "--out", "x.json"],
        ["backfill", "--verbose"],
        ["maintenance", "retention", "--dry-run"],
    ],
)
def test_removed_flags_are_rejected(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ["backfill", "--execute", "--dry-run"],
        ["maintenance", "prune", "--execute", "--dry-run"],
        ["maintenance", "purge-fixtures", "--execute", "--dry-run"],
    ],
)
def test_execute_and_dry_run_are_mutually_exclusive(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("legacy", "canonical"),
    [
        (["audit", "--date", "2026-11-19"], ["audit", "run", "--date", "2026-11-19"]),
        (["audit"], ["audit", "run"]),
        (["audit", "--help"], ["audit", "--help"]),
        (["audit-quotes", "--limit", "3"], ["audit", "quotes", "--limit", "3"]),
        (["audit-data", "--apply"], ["audit", "data", "--apply"]),
        (["review", "--action", "list"], ["maintenance", "review", "--action", "list"]),
        (
            ["blob-prune", "--tombstones", "t.json"],
            ["maintenance", "prune", "--tombstones", "t.json"],
        ),
        (["purge-fixtures", "--execute"], ["maintenance", "purge-fixtures", "--execute"]),
        (["retention"], ["maintenance", "retention"]),
        (
            ["restore-drill", "--reference", "r.jsonl"],
            ["maintenance", "restore-drill", "--reference", "r.jsonl"],
        ),
        (["validate"], ["doctor"]),
        (["doctor"], ["doctor"]),
    ],
)
def test_legacy_argv_normalizes_to_canonical(legacy: list[str], canonical: list[str]) -> None:
    assert _normalize_argv(legacy) == canonical
    if "--help" not in canonical:
        assert _build_parser().parse_args(canonical) is not None


@pytest.mark.parametrize(
    ("sys_argv", "expected_handler"),
    [
        (["mq", "validate"], "doctor"),
        (["mq", "audit-quotes"], "quotes"),
        (["mq", "blob-prune", "--tombstones", "t.json"], "prune"),
    ],
)
def test_argv_none_normalizes_sys_argv_on_production_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    sys_argv: list[str],
    expected_handler: str,
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "argv", sys_argv)
    _install_handler(monkeypatch, "media_quotes.cli.app._do_doctor", calls, "doctor")
    _install_handler(monkeypatch, "media_quotes.cli.ops._do_audit_quotes", calls, "quotes")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_blob_prune", calls, "prune")

    assert cli_entry() == EXIT_OK
    assert len(calls) == 1
    assert calls[0]["handler"] == expected_handler


def _install_handler(
    monkeypatch: pytest.MonkeyPatch, target: str, calls: list[dict[str, Any]], name: str
) -> None:
    def handler(_settings: Settings, _request: Any = None, **kwargs: Any) -> int:
        calls.append({"handler": name, **kwargs})
        return EXIT_OK

    monkeypatch.setattr(target, handler)


def _install_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setattr("media_quotes.cli.app.get_settings", lambda: settings_for(tmp_path))


def test_nested_commands_dispatch_to_handlers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    _install_handler(monkeypatch, "media_quotes.cli.audit._do_audit", calls, "audit")
    _install_handler(monkeypatch, "media_quotes.cli.ops._do_audit_quotes", calls, "quotes")
    _install_handler(monkeypatch, "media_quotes.cli.ops._do_audit_data", calls, "data")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_review", calls, "review")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_blob_prune", calls, "prune")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_purge_fixtures", calls, "purge")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_reverify", calls, "reverify")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_retention", calls, "retention")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_restore_drill", calls, "drill")

    assert main(["audit", "run", "--out", "r.json"]) == EXIT_OK
    assert main(["audit", "quotes", "--limit", "3", "--execute"]) == EXIT_OK
    assert main(["audit", "data", "--apply"]) == EXIT_OK
    assert main(["maintenance", "review", "--quote-id", "Q-1"]) == EXIT_OK
    assert main(["maintenance", "prune", "--tombstones", "t.json"]) == EXIT_OK
    assert main(["maintenance", "purge-fixtures"]) == EXIT_OK
    assert main(["maintenance", "reverify"]) == EXIT_OK
    assert main(["maintenance", "retention"]) == EXIT_OK
    assert main(["maintenance", "restore-drill"]) == EXIT_OK

    assert [call["handler"] for call in calls] == [
        "audit",
        "quotes",
        "data",
        "review",
        "prune",
        "purge",
        "reverify",
        "retention",
        "drill",
    ]
    assert calls[0]["out"] == "r.json"
    assert calls[1]["limit"] == 3 and calls[1]["execute"] is True
    assert calls[2]["apply"] is True
    assert calls[3]["quote_id"] == "Q-1"
    assert calls[7]["dry_run"] is False  # retention still observes Postgres read-only


@pytest.mark.parametrize(
    ("argv", "target", "handler"),
    [
        (["run", "--live"], "media_quotes.cli.run._do_run", "run"),
        (["fetch", "--source-id", "bbc", "--live"], "media_quotes.cli.fetch._do_fetch", "fetch"),
        (["backfill", "--live"], "media_quotes.cli.ops._do_backfill", "backfill"),
        (
            ["sources", "--action", "probe", "--source-id", "bbc", "--live"],
            "media_quotes.cli.ops._do_sources",
            "probe",
        ),
        (
            [
                "sources",
                "--action",
                "add",
                "--source-id",
                "new-source",
                "--homepage-url",
                "https://example.invalid",
                "--probe",
                "--live",
            ],
            "media_quotes.cli.ops._do_sources",
            "add-probe",
        ),
        (
            [
                "sources",
                "--action",
                "backfill",
                "--source-id",
                "bbc",
                "--max-cost",
                "1",
            ],
            "media_quotes.cli.ops._do_sources",
            "source-backfill",
        ),
    ],
)
def test_live_cli_paths_recommend_dagster_without_blocking(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    capsys: Any,
    argv: list[str],
    target: str,
    handler: str,
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    _install_handler(monkeypatch, target, calls, handler)

    assert main(argv) == EXIT_OK
    assert len(calls) == 1
    assert "use Dagster for live collection" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["run"],
        ["fetch", "--source-id", "bbc"],
        ["backfill"],
        ["sources", "--action", "probe", "--source-id", "bbc"],
    ],
)
def test_non_live_cli_paths_do_not_recommend_dagster(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: Any, argv: list[str]
) -> None:
    _install_settings(monkeypatch, tmp_path)
    target = {
        "run": "media_quotes.cli.run._do_run",
        "fetch": "media_quotes.cli.fetch._do_fetch",
        "backfill": "media_quotes.cli.ops._do_backfill",
        "sources": "media_quotes.cli.ops._do_sources",
    }[argv[0]]
    _install_handler(monkeypatch, target, [], argv[0])

    assert main(argv) == EXIT_OK
    assert "use Dagster for live collection" not in capsys.readouterr().err


def test_legacy_commands_reach_the_nested_handlers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    _install_handler(monkeypatch, "media_quotes.cli.audit._do_audit", calls, "audit")
    _install_handler(monkeypatch, "media_quotes.cli.ops._do_audit_quotes", calls, "quotes")
    _install_handler(monkeypatch, "media_quotes.cli.ops._do_audit_data", calls, "data")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_review", calls, "review")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_blob_prune", calls, "prune")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_purge_fixtures", calls, "purge")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_retention", calls, "retention")
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_restore_drill", calls, "drill")

    for argv in (
        ["audit", "--provenance", "live_feed"],
        ["audit-quotes"],
        ["audit-data"],
        ["review"],
        ["blob-prune", "--tombstones", "t.json"],
        ["purge-fixtures"],
        ["retention"],
        ["restore-drill"],
    ):
        assert main(argv) == EXIT_OK

    assert [call["handler"] for call in calls] == [
        "audit",
        "quotes",
        "data",
        "review",
        "prune",
        "purge",
        "retention",
        "drill",
    ]


@pytest.mark.parametrize(
    ("argv", "expected_execute"),
    [
        (["maintenance", "purge-fixtures"], False),
        (["maintenance", "purge-fixtures", "--dry-run"], False),
        (["maintenance", "purge-fixtures", "--execute"], True),
        (["purge-fixtures", "--dry-run"], False),
    ],
)
def test_purge_honours_dry_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, argv: list[str], expected_execute: bool
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_purge_fixtures", calls, "purge")

    assert main(argv) == EXIT_OK
    assert calls == [{"handler": "purge", "execute": expected_execute}]


@pytest.mark.parametrize(
    ("argv", "expected_execute"),
    [
        (["maintenance", "reverify"], False),
        (["maintenance", "reverify", "--execute"], True),
    ],
)
def test_reverify_honours_execute_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, argv: list[str], expected_execute: bool
) -> None:
    calls: list[dict[str, Any]] = []
    _install_settings(monkeypatch, tmp_path)
    _install_handler(monkeypatch, "media_quotes.cli.maintenance._do_reverify", calls, "reverify")

    assert main(argv) == EXIT_OK
    assert calls == [{"handler": "reverify", "execute": expected_execute}]

    with pytest.raises(SystemExit):
        _build_parser().parse_args(["maintenance", "reverify", "--dry-run"])


def test_bootstrap_passes_allow_legacy_retag_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _install_settings(monkeypatch, tmp_path)
    seen: list[bool] = []

    def bootstrap_spy(*, allow_legacy_retag: bool) -> int:
        seen.append(allow_legacy_retag)
        return EXIT_OK

    monkeypatch.setattr("media_quotes.cli.app._bootstrap", bootstrap_spy)

    assert main(["bootstrap"]) == EXIT_OK
    assert main(["bootstrap", "--allow-legacy-retag"]) == EXIT_OK
    assert seen == [False, True]


def test_validate_is_a_hidden_alias_for_doctor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    _install_settings(monkeypatch, tmp_path)
    calls: list[int] = []

    def doctor_spy(_settings: Settings) -> int:
        calls.append(1)
        return EXIT_OK

    monkeypatch.setattr("media_quotes.cli.app._do_doctor", doctor_spy)

    assert main(["validate"]) == EXIT_OK
    assert len(calls) == 1
