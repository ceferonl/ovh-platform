# SPDX-License-Identifier: MPL-2.0
"""docs/research holds reports, and the code of a spike lives in spikes/."""

import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_SUFFIXES = {".md", ".jpg", ".png", ".svg"}


def test_research_holds_only_reports() -> None:
    """Every tracked file in docs/research is Markdown or an image."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    files = subprocess.run(  # noqa: S603
        [git, "ls-files", "docs/research"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert [name for name in files if Path(name).suffix not in REPORT_SUFFIXES] == []
