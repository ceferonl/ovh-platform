"""Tests for the operator runbooks under docs/."""

import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _nav_files(nav: list) -> list[str]:
    files: list[str] = []
    for item in nav:
        if isinstance(item, str):
            files.append(item)
        elif isinstance(item, dict):
            for value in item.values():
                files.extend(_nav_files(value) if isinstance(value, list) else [value])
    return files


@pytest.mark.parametrize("name", ["11-operator-mesh.md", "12-leaked-s3-key.md"])
def test_runbook_in_nav(name: str) -> None:
    """Each operator runbook exists and has an entry in the zensical.toml nav."""
    config = tomllib.loads((REPO_ROOT / "zensical.toml").read_text(encoding="utf-8"))
    assert (REPO_ROOT / "docs" / name).is_file()
    assert name in _nav_files(config["project"]["nav"])
