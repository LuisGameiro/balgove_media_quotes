"""Contract tests for the documentation QA checker in scripts/ci/docs_qa.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def qa() -> ModuleType:
    path = ROOT / "scripts" / "ci" / "docs_qa.py"
    spec = importlib.util.spec_from_file_location("docs_qa_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_result_hides_detail_on_pass(qa: ModuleType) -> None:
    passed = qa.result("sample", True, "noise")
    failed = qa.result("sample", False, "reason")
    assert passed.ok and passed.detail == ""
    assert not failed.ok and failed.detail == "reason"


def test_all_docs_checks_run_on_current_tree(qa: ModuleType) -> None:
    results = qa.run(ROOT)
    assert results
    assert all(isinstance(item, str) for item in (r.name for r in results))
    assert all(qa.CheckResult is type(r) for r in results)


def test_command_check_uses_current_split_marker(qa: ModuleType) -> None:
    docs = qa.Docs.load(ROOT)
    assert all(item.ok for item in qa.check_commands(docs))


def test_scripts_readme_is_loaded(qa: ModuleType) -> None:
    docs = qa.Docs.load(ROOT)
    assert (ROOT / "scripts/README.md").as_posix() in docs.texts
    assert "--root PATH" in docs.text("scripts/README.md")


def test_flag_check_passes_on_current_tree(qa: ModuleType) -> None:
    results = qa.check_flags(qa.Docs.load(ROOT))
    assert len(results) == 2
    assert all(item.ok for item in results), [item.detail for item in results if not item.ok]


def test_flag_helpers_detect_both_mismatch_directions(qa: ModuleType) -> None:
    missing, undocumented = qa.flag_mismatches(("--date", "--topic"), ("--date", "--ghost"))
    assert missing == ["--ghost"]
    assert undocumented == ["--topic"]
    assert qa.flag_mismatches(("--date",), ("--date",)) == ([], [])


def test_flag_helpers_are_pure(qa: ModuleType) -> None:
    source = "p.add_argument('--date')\np.add_argument('--help')\np.add_argument('-h', '--tier')"
    assert qa.actual_flags([source]) == {"--date", "--tier"}
    assert qa.documented_flags(["Use --date or --tier; --help is implicit"]) == {
        "--date",
        "--tier",
    }
