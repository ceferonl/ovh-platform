"""Tests for the operator runbooks under docs/."""

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNBOOK = REPO_ROOT / "docs" / "11-operator-mesh.md"


def _nav_files(nav: list) -> list[str]:
    files: list[str] = []
    for item in nav:
        if isinstance(item, str):
            files.append(item)
        elif isinstance(item, dict):
            for value in item.values():
                files.extend(_nav_files(value) if isinstance(value, list) else [value])
    return files


def test_runbook_in_nav() -> None:
    """The operator mesh runbook exists and has an entry in the zensical.toml nav."""
    config = tomllib.loads((REPO_ROOT / "zensical.toml").read_text(encoding="utf-8"))
    assert RUNBOOK.is_file()
    assert "11-operator-mesh.md" in _nav_files(config["project"]["nav"])
