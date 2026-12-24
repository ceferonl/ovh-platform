"""Tests for the cloud-run test set page under docs/demo/."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = REPO_ROOT / "docs" / "demo" / "testset-cloudrun.md"
E2E = REPO_ROOT / "e2e"
PROFILES: tuple[str, ...] = ("lakehouse", "integratie")
HEADER = ("Onderdeel", "Controle", "Commando", "Op een cloud")
MIN_REASON_WORDS = 3
YES = "ja"


def _profile_rows(profile: str) -> list[list[str]]:
    """Return the data rows of the table under the `## ... <profile>` heading."""
    text = PAGE.read_text(encoding="utf-8")
    sections = re.split(r"^## ", text, flags=re.MULTILINE)
    section = next((s for s in sections if s.splitlines()[0].lower().endswith(profile)), "")
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|")
    ]
    return [row for row in rows[2:] if len(row) == len(HEADER)]


def _all_rows() -> list[list[str]]:
    return [row for profile in PROFILES for row in _profile_rows(profile)]


def _defined_tests() -> set[str]:
    names: set[str] = set()
    for path in E2E.glob("test_*.py"):
        names.update(re.findall(r"^def (test_\w+)\(", path.read_text(encoding="utf-8"), flags=re.MULTILINE))
    return names


def test_every_test_name_exists() -> None:
    """Every test_* name in the tables is a test in e2e/."""
    used = {name for row in _all_rows() for name in re.findall(r"`(test_\w+)`", row[1])}
    assert used
    assert used <= _defined_tests(), sorted(used - _defined_tests())


def test_every_row_has_a_command() -> None:
    """Every table row has a command in backticks."""
    rows = _all_rows()
    assert rows
    assert [row[0] for row in rows if not re.search(r"`[^`]+`", row[2])] == []


def test_cloud_column_gives_reason() -> None:
    """A row that is not ja on a cloud has a reason of at least three words."""
    short = [row[0] for row in _all_rows() if row[3] != YES and len(row[3].split()) < MIN_REASON_WORDS]
    assert short == []


def test_both_profiles_have_a_table() -> None:
    """The page has a table under lakehouse and under integratie."""
    for profile in PROFILES:
        assert _profile_rows(profile), profile
    text = PAGE.read_text(encoding="utf-8")
    assert all(f"| {' | '.join(HEADER)} |" in text for _ in PROFILES)
