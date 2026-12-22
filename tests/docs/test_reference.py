"""Tests for the reference files that agents read instead of Context7."""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_DIR = REPO_ROOT / "docs" / "reference"
OEAPI_DIR = REFERENCE_DIR / "oeapi-v6"
OEAPI_TAG = "v6.0-rc.3"
REFERENCE_POINTERS = ("oeapi-v6/", "oeapi-mapping.md", "hr-model.md", "srdp.md")
REFERENCE_FILES = ("oeapi-v6/README.md", "oeapi-mapping.md", "hr-model.md", "srdp.md")
ENTRA_DOC = REFERENCE_DIR / "zitadel-entra.md"
ENTRA_API_SECTION = "## Controleren met de API"
ENTRA_API_CALLS = ("hhs-demo-norole", "USER_TOKEN", "401", "403", "200")
OEAPI_CITED_FILES = (
    "source/schemas/PersonId.yaml",
    "source/schemas/PersonProperties.yaml",
    "source/schemas/Pagination.yaml",
    "source/parameters/pageNumber.yaml",
    "source/parameters/pageSize.yaml",
    "source/parameters/filterQuery.yaml",
    "source/paths/PersonCollection.yaml",
    "source/enumerations/personAffiliation.yaml",
)


@pytest.mark.parametrize("name", REFERENCE_FILES)
def test_reference_file_exists(name: str) -> None:
    """Each reference file from spec section 2 is in docs/reference."""
    assert (REFERENCE_DIR / name).is_file()


@pytest.mark.parametrize("pointer", REFERENCE_POINTERS)
def test_claude_md_points_to_reference(pointer: str) -> None:
    """CLAUDE.md names each reference by its repo path."""
    claude_md = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert f"docs/reference/{pointer}" in claude_md


@pytest.mark.parametrize("path", OEAPI_CITED_FILES)
def test_oeapi_cited_file_is_pinned(path: str) -> None:
    """Every OEAPI file that the spec cites is in the pinned copy."""
    assert (OEAPI_DIR / path).is_file()


def test_oeapi_readme_names_tag() -> None:
    """The pin README names the tag that the spec pins."""
    assert OEAPI_TAG in (OEAPI_DIR / "README.md").read_text(encoding="utf-8")


def test_entra_doc_names_api_calls() -> None:
    """The Entra doc has a section with the three AC calls and statuses."""
    text = ENTRA_DOC.read_text(encoding="utf-8")
    assert ENTRA_API_SECTION in text
    section = text.split(ENTRA_API_SECTION, 1)[1]
    for term in ENTRA_API_CALLS:
        assert term in section
