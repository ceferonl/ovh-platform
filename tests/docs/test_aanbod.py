"""Tests for the service pages under docs/aanbod/."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVICE = REPO_ROOT / "docs" / "aanbod" / "exit-test.md"
TEMPLATE = REPO_ROOT / "docs" / "aanbod" / "exitplan-sjabloon.md"

SERVICE_SECTIONS: tuple[str, ...] = (
    "Doel",
    "Doelgroep",
    "Scope",
    "Aanpak",
    "Doorlooptijd",
    "Wat de instelling zelf levert",
    "Resultaat",
    "Buiten de exit-test",
    "Waar een migratie begint",
    "Wat de demo al dekt per stap",
)
TEMPLATE_SECTIONS: tuple[str, ...] = (
    "Gegevens van de test",
    "De dataketen",
    "Geplande exit",
    "Verstoring",
    "Back-up buiten de cloud",
    "Uitkomst",
    "Wat een volledige overstap kost",
    "Opruimen",
)
OUTCOME_COLUMNS: tuple[str, ...] = ("Werkt", "Omweg", "Faalt")
APPROACH_STEPS: tuple[str, ...] = ("1", "2", "3", "4", "5")
COVERAGE_SECTION = "Wat de demo al dekt per stap"
BACKUP_STEP = "4"
BACKUP_PHRASE = "beschreven, niet getest"
BACKUP_NOTE = "2026-12-25-hersteltest-platform.md"
NIGHTLY_BACKUP_ISSUE = "#422"
MAX_WORDS_TWO_PAGES = 1000
RELATIVE_LINK = re.compile(r"\]\((?!https?:|/)")
TABLE_HEADER_LINES = 2
COVERAGE_COLUMNS = 3
PRICE_PATTERN = re.compile(r"€|\bEUR\b|\beuro\b", re.IGNORECASE)


def _text(page: Path) -> str:
    """Return a page as UTF-8 text."""
    return page.read_text(encoding="utf-8")


def _sections(text: str) -> list[str]:
    """Return the titles of the `## ` headings in text, in order."""
    return [line[3:].strip() for line in text.splitlines() if line.startswith("## ")]


def _section_body(text: str, title: str) -> str:
    """Return the text between `## <title>` and the next H2 heading.

    Raises:
        KeyError: When the heading is missing.
    """
    lines = text.splitlines()
    heading = f"## {title}"
    if heading not in lines:
        raise KeyError(title)
    body: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def _coverage_rows() -> list[list[str]]:
    """Return the cells of each row of the coverage table, without header and separator."""
    lines = [line for line in _section_body(_text(SERVICE), COVERAGE_SECTION).splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines[TABLE_HEADER_LINES:]]


def test_service_sections() -> None:
    """The service page has every required section, in this order."""
    assert [s for s in _sections(_text(SERVICE)) if s in SERVICE_SECTIONS] == list(SERVICE_SECTIONS)


def test_service_within_two_pages() -> None:
    """The service page counts at most 1000 words (two printed pages)."""
    assert len(_text(SERVICE).split()) <= MAX_WORDS_TWO_PAGES


def test_coverage_row_per_step() -> None:
    """The coverage table has one row per approach step, steps 1 to 5."""
    assert [row[0] for row in _coverage_rows()] == list(APPROACH_STEPS)


def test_coverage_names_gaps() -> None:
    """Every coverage row has a relative link and a non-empty gap cell."""
    rows = _coverage_rows()
    for row in rows:
        assert len(row) == COVERAGE_COLUMNS, row
        assert RELATIVE_LINK.search(row[1]), row
        assert row[2], row


def test_backup_row_links_run() -> None:
    """Row 4 links to the note of the recovery test, which exists, and names the issue of the nightly backup."""
    backup = next(row for row in _coverage_rows() if row[0] == BACKUP_STEP)
    assert f"](../research/{BACKUP_NOTE})" in backup[1]
    assert (REPO_ROOT / "docs" / "research" / BACKUP_NOTE).is_file()
    assert BACKUP_PHRASE not in backup[1]
    assert NIGHTLY_BACKUP_ISSUE in backup[1]


@pytest.mark.parametrize("page", [SERVICE, TEMPLATE])
def test_no_prices(page: Path) -> None:
    """No page under docs/aanbod/ matches PRICE_PATTERN."""
    assert not PRICE_PATTERN.search(_text(page))


def test_template_sections() -> None:
    """The exit plan template has every required section, in this order."""
    assert [s for s in _sections(_text(TEMPLATE)) if s in TEMPLATE_SECTIONS] == list(TEMPLATE_SECTIONS)


def test_template_outcome_columns() -> None:
    """The outcome table has the columns Werkt, Omweg and Faalt."""
    body = _section_body(_text(TEMPLATE), "Uitkomst")
    header = next(line for line in body.splitlines() if line.startswith("|"))
    columns = [cell.strip() for cell in header.strip().strip("|").split("|")]
    assert all(column in columns for column in OUTCOME_COLUMNS)


def test_service_links_template() -> None:
    """The service page links to the exit plan template, and the target exists."""
    assert "](exitplan-sjabloon.md)" in _text(SERVICE)
    assert TEMPLATE.is_file()
