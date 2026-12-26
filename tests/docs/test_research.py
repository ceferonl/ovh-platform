# SPDX-License-Identifier: MPL-2.0
"""docs/research holds reports, and no tracked file names a removed spec or report."""

import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_SUFFIXES = {".md", ".jpg", ".png", ".svg"}
NOTE_DIRS: tuple[str, ...] = ("docs/specs", "docs/research")
NOTE_NAME = r"(\d{4}-\d\d-\d\d-[\w-]+\.md)"
PATH_REFERENCE = re.compile(rf"(?:specs|research)/{NOTE_NAME}")
SIBLING_LINK = re.compile(rf"\]\({NOTE_NAME}")
LINE_CITATION = re.compile(r"\bspec:(?:\d+|<regel>)")
SKIPPED_FILES: tuple[str, ...] = (
    # The log of changes. Issue #598 replaces its old paths.
    "DEMO-CHANGES.md",
    # The examples in this module name notes that do not exist.
    "tests/docs/test_research.py",
)
# Lighthouse manages these folders.
SKIPPED_DIRS: tuple[str, ...] = (".agents/", ".claude/")
# A design in another repository. Remove this when issue #598 removes the report that names it.
NAME_ELSEWHERE = "2026-12-18-onderwijsdata-schema-design.md"


def tracked_files(*folders: str) -> list[str]:
    """Return the repo paths of the files that git tracks, in all folders or in the given ones."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [git, "ls-files", "--", *folders], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()


def dangling(path: str, text: str, known: set[str]) -> list[str]:
    """Return the references in a file to a spec or report that does not exist.

    A bare link to a file name counts only in a file in `NOTE_DIRS`.

    Args:
        path: Repo path of the file, with `/` as separator.
        text: Content of the file.
        known: File names of the existing specs and reports.

    Returns:
        One `<path>:<line>: <name>` entry per missing note.
    """
    patterns = [PATH_REFERENCE]
    if path.startswith(tuple(f"{folder}/" for folder in NOTE_DIRS)):
        patterns.append(SIBLING_LINK)
    return [
        f"{path}:{number}: {name}"
        for number, line in enumerate(text.splitlines(), start=1)
        for pattern in patterns
        for name in pattern.findall(line)
        if name not in known
    ]


def test_research_holds_only_reports() -> None:
    """Every tracked file in docs/research is Markdown or an image."""
    files = tracked_files("docs/research")
    assert [name for name in files if Path(name).suffix not in REPORT_SUFFIXES] == []


def test_dangling_reports_a_missing_note() -> None:
    """A path to a missing note is reported with its line."""
    text = "ok\n[a](../research/2026-01-02-gone.md#x)"
    assert dangling("docs/a.md", text, {"2026-01-02-here.md"}) == ["docs/a.md:2: 2026-01-02-gone.md"]


def test_dangling_reads_sibling_links() -> None:
    """A bare link counts only inside the two old folders."""
    text = "[a](2026-01-02-gone.md)"
    assert dangling("docs/research/b.md", text, set()) == ["docs/research/b.md:1: 2026-01-02-gone.md"]
    assert dangling("docs/a.md", text, set()) == []


def test_no_reference_to_a_removed_note() -> None:
    """No tracked file outside the exceptions names a removed spec or report."""
    known = {Path(name).name for name in tracked_files(*NOTE_DIRS)} | {NAME_ELSEWHERE}
    found: list[str] = []
    for path in tracked_files():
        if path in SKIPPED_FILES or path.startswith(SKIPPED_DIRS):
            continue
        # The target of a symlink is a tracked file itself.
        if (REPO_ROOT / path).is_symlink():
            continue
        try:
            text = (REPO_ROOT / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        found += dangling(path, text, known)
    assert found == []


def test_no_line_citation_of_a_spec() -> None:
    """No reference document cites a line of a spec, because the specs are removed."""
    found = [
        f"{path}:{number}"
        for path in tracked_files("docs/reference", "docs/architecture")
        if path.endswith(".md")
        for number, line in enumerate((REPO_ROOT / path).read_text(encoding="utf-8").splitlines(), start=1)
        if LINE_CITATION.search(line)
    ]
    assert found == []
