"""Contract: editable/source installs are supported; a built wheel is not a standalone runtime."""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_editable_install_declares_mq_console_script() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["scripts"]["mq"] == "media_quotes.cli:cli_entry"


def test_readme_documents_source_checkout_only() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8").lower()
    assert "source-checkout-only" in readme
    assert "editable/source install" in readme
    assert "provides the `mq` console script" in readme
    assert "not the supported runtime" in readme


def test_extracted_install_has_no_runtime_assets(tmp_path: Path) -> None:
    # A wheel ships the media_quotes package alone; data/ and migrations/ are not package data.
    package = tmp_path / "media_quotes"
    shutil.copytree(
        ROOT / "src" / "media_quotes",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    assert any(path.name == "config.py" for path in package.iterdir())
    assert not list(package.rglob("quotes.schema.json"))
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "migrations").exists()
    assert (ROOT / "data" / "quotes.schema.json").is_file()
