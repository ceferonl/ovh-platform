"""Fail when the docs hold a sensitive value, such as an IP address or a home directory.

Gitleaks does the search with the patterns of ``.gitleaks-docs.toml``.
"""

import logging
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / ".gitleaks-docs.toml"
SCANNED_PATHS = ("docs", "AGENTS.md", "CLAUDE.md", "README.md", "DEMO-CHANGES.md")


def scan(root: Path) -> int:
    """Scan the docs below a repository root for sensitive values.

    Args:
        root: The repository root that holds the scanned paths.

    Returns:
        0 when all paths are clean, 1 on a hit or an error.
    """
    failed = False
    for path in SCANNED_PATHS:
        # gitleaks exits with 0 for a path that does not exist.
        if not (root / path).exists():
            logger.error("Error: %s does not exist.", path)
            failed = True
    # gitleaks applies an ignore file in the scanned directory, whatever its flags say.
    if (root / "docs" / ".gitleaksignore").exists():
        logger.error("Error: remove docs/.gitleaksignore, because it hides hits.")
        failed = True
    for path in SCANNED_PATHS:
        command = [
            "gitleaks",
            "dir",
            path,
            "--config",
            str(CONFIG),
            # A path without a file, so that no ignore file of the root applies.
            "--gitleaks-ignore-path",
            str(root / ".no-gitleaksignore"),
            "--redact",
            "--ignore-gitleaks-allow",
            "--no-banner",
            "--no-color",
            "--verbose",
        ]
        try:
            result = subprocess.run(command, cwd=root, check=False)  # noqa: S603
        except FileNotFoundError:
            logger.error("Error: gitleaks is not on PATH.")  # noqa: TRY400
            return 1
        failed = failed or result.returncode != 0
    if failed:
        logger.error("Replace each value as .github/instructions/names.instructions.md shows.")
    return int(failed)


def main() -> int:
    """Scan the docs of this repository.

    Returns:
        0 when the docs are clean, else 1.
    """
    logging.basicConfig(format="%(message)s")
    return scan(REPO_ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
