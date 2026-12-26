"""Tests for the reference files that agents read instead of Context7."""

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_DIR = REPO_ROOT / "docs" / "reference"
OEAPI_DIR = REFERENCE_DIR / "oeapi-v6"
OEAPI_TAG = "v6.0-rc.3"
REFERENCE_POINTERS = (
    "oeapi-v6/",
    "oeapi-mapping.md",
    "hr-model.md",
    "hr-keten-testresultaten.md",
    "srdp.md",
    "ontsluitingslaag.md",
    "pseudonimisering.md",
    "openlakeforge.md",
    "tabelformaten.md",
    "lake-op-objectopslag.md",
    "semantische-laag.md",
    "datacatalogus.md",
)
REFERENCE_FILES = (
    "oeapi-v6/README.md",
    "oeapi-mapping.md",
    "hr-model.md",
    "hr-keten-testresultaten.md",
    "srdp.md",
    "ontsluitingslaag.md",
    "pseudonimisering.md",
    "openlakeforge.md",
    "tabelformaten.md",
    "lake-op-objectopslag.md",
    "semantische-laag.md",
    "datacatalogus.md",
)
ENTRA_DOC = REFERENCE_DIR / "zitadel-entra.md"
ENTRA_API_SECTION = "## Controleren met de API"
ENTRA_API_CALLS = ("demo-norole", "USER_TOKEN", "401", "403", "200")
ENTRA_OEAPI_ROUTE = '/persons"'
ENTRA_OEAPI_CALLS = 3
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
    """Each reference file is in docs/reference."""
    assert (REFERENCE_DIR / name).is_file()


@pytest.mark.parametrize("pointer", REFERENCE_POINTERS)
def test_claude_md_points_to_reference(pointer: str) -> None:
    """CLAUDE.md names each reference by its repo path."""
    claude_md = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert f"docs/reference/{pointer}" in claude_md


@pytest.mark.parametrize("path", OEAPI_CITED_FILES)
def test_oeapi_cited_file_is_pinned(path: str) -> None:
    """Every OEAPI file in OEAPI_CITED_FILES is in the pinned copy."""
    assert (OEAPI_DIR / path).is_file()


def test_oeapi_readme_names_tag() -> None:
    """The pin README names the pinned tag."""
    assert OEAPI_TAG in (OEAPI_DIR / "README.md").read_text(encoding="utf-8")


def _entra_api_section() -> str:
    text = ENTRA_DOC.read_text(encoding="utf-8")
    assert ENTRA_API_SECTION in text
    return text.split(ENTRA_API_SECTION, 1)[1]


@pytest.mark.parametrize("term", ENTRA_API_CALLS)
def test_entra_doc_names_api_calls(term: str) -> None:
    """The Entra doc names each AC call and status in its API section."""
    assert term in _entra_api_section()


def test_entra_doc_ties_calls_to_oeapi() -> None:
    """The API section sends the three AC calls to the OEAPI route."""
    assert _entra_api_section().count(ENTRA_OEAPI_ROUTE) >= ENTRA_OEAPI_CALLS
