"""Tests for the architecture documents per area under docs/architecture/."""

import re
import shutil
import subprocess
import tomllib
from collections.abc import Iterable
from pathlib import Path

import pytest
import yaml
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCHITECTURE_DIR = REPO_ROOT / "docs" / "architecture"
AREAS: tuple[str, ...] = ("lakehouse", "integration", "api", "access", "deploy", "hr")
# Section 4.3 of the design in issue #464: code that has no area on purpose.
EXCEPTIONS: tuple[str, ...] = (
    "tests",
    "e2e",
    "spikes",
    "demo",
    "docs/demo",
    "projects/cbs-example",
    "architecture",
    ".lighthouse",
    ".claude",
    ".agents",
)
# Tracked files that are documents, media, forms or pinned schemas.
NOT_CODE: tuple[str, ...] = (
    "docs/assets",
    "docs/images",
    "docs/stylesheets",
    "docs/reference/oeapi-v6",
    "docs/research",
    ".github/ISSUE_TEMPLATE",
    ".github/CODEOWNERS",
)
NAMES_FILE = ".github/instructions/names.instructions.md"
# The kinds of the replacement table, section 6.1 of the design in issue #464.
KINDS = ("customer", "machine", "IP address", "domain", "Email", "cloud account", "weakness")


type NavEntry = str | dict[str, str | list[NavEntry]]


class SiteProject(BaseModel):
    """The `[project]` table of zensical.toml."""

    nav: list[NavEntry]


class AreaPath(BaseModel):
    """One entry of `paths` in the front matter of an area document."""

    path: str
    affects: bool = True


class FrontMatter(BaseModel):
    """The front matter of an area document."""

    paths: list[AreaPath]


def area_paths() -> set[str]:
    """Return the paths of all area documents, without entries with `affects: false`."""
    paths: set[str] = set()
    for area in AREAS:
        text = (ARCHITECTURE_DIR / f"{area}.md").read_text(encoding="utf-8")
        front_matter = FrontMatter.model_validate(yaml.safe_load(text.split("---\n")[1]))
        paths.update(entry.path.rstrip("/") for entry in front_matter.paths if entry.affects)
    return paths


def tracked_files() -> list[str]:
    """Return the repo paths of all files that git tracks."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [git, "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()


def uncovered(files: Iterable[str], covered: Iterable[str]) -> list[str]:
    """Return the code files that lie under no area, exception or non-code path.

    Files in the root and Markdown files do not count.

    Args:
        files: Repo paths with `/` as separator.
        covered: Area paths, each a directory or a file.

    Returns:
        The uncovered files, sorted.
    """
    known = (*covered, *EXCEPTIONS, *NOT_CODE)
    prefixes = tuple(f"{path}/" for path in known)
    return sorted(
        file
        for file in files
        if "/" in file and not file.endswith(".md") and file not in known and not file.startswith(prefixes)
    )


def nav_pages(entries: Iterable[NavEntry]) -> set[str]:
    """Return the page paths of a site menu, also those in sections."""
    pages: set[str] = set()
    for entry in entries:
        if isinstance(entry, str):
            pages.add(entry)
            continue
        for value in entry.values():
            pages.update(nav_pages([value] if isinstance(value, str) else value))
    return pages


def test_area_doc_per_area() -> None:
    """The folder holds the README and exactly one document per area."""
    assert {p.name for p in ARCHITECTURE_DIR.glob("*.md")} == {"README.md", *(f"{a}.md" for a in AREAS)}


def test_lighthouse_knows_the_folder() -> None:
    """The key [paths] architecture in lighthouse.toml points to the folder."""
    config = tomllib.loads((REPO_ROOT / "lighthouse.toml").read_text(encoding="utf-8"))
    assert config["paths"]["architecture"] == "docs/architecture"


def test_code_has_an_area_or_exception() -> None:
    """Every tracked folder with code is in an area or in the exceptions."""
    assert uncovered(tracked_files(), area_paths()) == []


def test_area_paths_are_tracked() -> None:
    """Each area path is a tracked file or a folder with a tracked file."""
    files = tracked_files()
    gone = [path for path in area_paths() if path not in files and not any(f.startswith(f"{path}/") for f in files)]
    assert gone == []


def test_unknown_dir_is_reported() -> None:
    """A code folder outside every area is reported, also under docs."""
    files = ["services/new/app.py", "docs/tools/run.py", "docs/tools/README.md"]
    assert uncovered(files, {"services/hub"}) == ["docs/tools/run.py", "services/new/app.py"]


def test_prefix_needs_a_slash() -> None:
    """A folder name that starts like an area path is not covered."""
    assert uncovered(["src/srdp/api_v2/a.py"], {"src/srdp/api"}) == ["src/srdp/api_v2/a.py"]


def test_loose_module_is_reported() -> None:
    """A module next to covered modules is reported by its own path."""
    assert uncovered(["src/srdp/cdc.py", "src/srdp/x.py"], {"src/srdp/cdc.py"}) == ["src/srdp/x.py"]


def test_readme_names_exceptions() -> None:
    """The README section on code without an area names exactly the exceptions."""
    text = (ARCHITECTURE_DIR / "README.md").read_text(encoding="utf-8")
    section = text.split("\n## Zonder gebied\n")[1].split("\n## ")[0]
    assert set(re.findall(r"`([^`\n]+)/`", section)) == set(EXCEPTIONS)


def test_agents_md_imports_the_names() -> None:
    """AGENTS.md imports the names file, so Claude Code loads it."""
    assert f"\n@{NAMES_FILE}\n" in (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_agents_md_points_to_the_readme() -> None:
    """AGENTS.md names the system document as the starting point."""
    assert "Start with `docs/architecture/README.md`" in (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_claude_md_names_no_old_spec() -> None:
    """CLAUDE.md does not refer to docs/specs."""
    assert "docs/specs" not in (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", KINDS)
def test_names_table_has_kind(kind: str) -> None:
    """The replacement table has a row for each kind of sensitive name."""
    rows = [row for row in (REPO_ROOT / NAMES_FILE).read_text(encoding="utf-8").splitlines() if row.startswith("|")]
    assert any(kind in row.split("|")[1] and row.split("|")[2].strip() for row in rows)


def test_architecture_docs_in_nav() -> None:
    """The site menu lists every document in docs/architecture."""
    config = tomllib.loads((REPO_ROOT / "zensical.toml").read_text(encoding="utf-8"))
    pages = nav_pages(SiteProject.model_validate(config["project"]).nav)
    missing = [p.name for p in ARCHITECTURE_DIR.glob("*.md") if f"architecture/{p.name}" not in pages]
    assert missing == []
