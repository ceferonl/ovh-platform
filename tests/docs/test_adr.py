"""Tests for the ADR index, the docs nav and the shape of ADR 0021."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = REPO_ROOT / "docs" / "adr"
ADR_0021 = ADR_DIR / "0021-ovhcloud-production-deployment.md"
SPEC_LINK = "](../specs/2026-12-22-pad-c-ovhcloud-productie-design.md)"
NOT_YET = pytest.mark.xfail(strict=True, reason="ADR 0021 follows in #122")
SERVICES = (
    "Managed Kubernetes Service (MKS)",
    "Public Cloud Databases (PostgreSQL)",
    "Object Storage",
    "vRack, Gateway and Load Balancer",
    "Secret Manager (OKMS) and Managed Private Registry",
    "Instances",
)
DICTU_CRITERIA = (
    "Establishment",
    "Control and ownership",
    "Applicable law",
    "Data residency",
    "Technical access protection",
    "Legal access protection",
    "Interoperability and portability",
    "Open source",
    "Software transparency",
    "Operational reversibility",
    "EU infrastructure and control plane",
    "European personnel with privileged access",
    "Supply chain resilience",
    "Screening",
    "EU capacity",
)
DICTU_COLUMNS = 8
DICTU_CELL = re.compile(r"^[1-5] \(S\d+(, S\d+)*\)$")
SOURCE_REF = re.compile(r"\bS(\d+)\b")
LINK_TARGET = re.compile(r"\]\((?!https?://|#)([^)#]+\.md)(?:#[^)]*)?\)")
SEAL_LINE = re.compile(r"^The platform reaches SEAL-[0-4]\.$")
HEADING = re.compile(r"^(#+) ")

ADR_FILES = sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"))


def section(text: str, heading: str) -> str:
    """Return the text between a heading and the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    assert heading in lines, f"missing heading {heading!r}"
    collected: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        match = HEADING.match(line)
        if match and len(match.group(1)) <= level:
            break
        collected.append(line)
    return "\n".join(collected)


def table_rows(block: str) -> list[list[str]]:
    """Return the cells of each table row, without the header and separator rows."""
    rows = [line.strip() for line in block.splitlines() if line.strip().startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def _adr_text() -> str:
    return ADR_0021.read_text(encoding="utf-8")


def _strip_link_targets(text: str) -> str:
    return re.sub(r"\]\([^)]*\)", "]", text)


@pytest.mark.parametrize("path", ADR_FILES, ids=lambda p: p.name)
def test_adr_listed_in_index(path: Path) -> None:
    """Each ADR file has a link in docs/adr/index.md."""
    index = (ADR_DIR / "index.md").read_text(encoding="utf-8")
    assert f"](./{path.name})" in index


@pytest.mark.parametrize("path", ADR_FILES, ids=lambda p: p.name)
def test_adr_listed_in_nav(path: Path) -> None:
    """Each ADR file has an entry in the zensical.toml nav."""
    nav = (REPO_ROOT / "zensical.toml").read_text(encoding="utf-8")
    assert f'"adr/{path.name}"' in nav


def test_adr_0021_is_accepted() -> None:
    """The front matter of ADR 0021 has status accepted."""
    assert "status: accepted" in _adr_text().splitlines()


@NOT_YET
def test_adr_0021_links_spec() -> None:
    """ADR 0021 links the pad C spec and the spec file exists."""
    assert SPEC_LINK in _adr_text()
    assert (ADR_DIR / SPEC_LINK.removeprefix("](").removesuffix(")")).is_file()


def test_adr_0021_relative_links() -> None:
    """Each relative .md link in ADR 0021 points to an existing file."""
    targets = LINK_TARGET.findall(_adr_text())
    assert targets
    missing = [t for t in targets if not (ADR_DIR / t).resolve().is_file()]
    assert not missing


def test_adr_0021_secnumcloud_rows() -> None:
    """The SecNumCloud table lists the six services, each with a link."""
    block = section(_adr_text(), "## SecNumCloud status")
    rows = table_rows(block)
    assert tuple(row[0] for row in rows) == SERVICES
    assert all("](https://" in "|".join(row) for row in rows)


def test_adr_0021_dictu_criteria() -> None:
    """The DICTU table lists the 15 criteria in 8 columns."""
    rows = table_rows(section(_adr_text(), "## DICTU assessment"))
    assert tuple(row[1] for row in rows) == DICTU_CRITERIA
    assert all(len(row) == DICTU_COLUMNS for row in rows)


def test_adr_0021_dictu_cells() -> None:
    """Each DICTU score cell has a score of 1 to 5 and its sources."""
    rows = table_rows(section(_adr_text(), "## DICTU assessment"))
    bad = [cell for row in rows for cell in row[2:] if not DICTU_CELL.match(cell)]
    assert rows
    assert not bad


def test_adr_0021_sources_defined() -> None:
    """Each source cited in the two tables has a line under Sources."""
    text = _adr_text()
    rows = table_rows(section(text, "## DICTU assessment")) + table_rows(section(text, "## SecNumCloud status"))
    cited_text = _strip_link_targets(" ".join(cell for row in rows for cell in row))
    sources = section(text, "### Sources")
    cited = set(SOURCE_REF.findall(cited_text))
    defined = set(re.findall(r"^- S(\d+): \[", sources, flags=re.MULTILINE))
    assert cited
    assert cited <= defined


def test_adr_0021_seal_level() -> None:
    """Exactly one line under SEAL level states the reached level."""
    lines = section(_adr_text(), "### SEAL level").splitlines()
    assert sum(bool(SEAL_LINE.match(line)) for line in lines) == 1
