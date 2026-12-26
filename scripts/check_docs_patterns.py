"""Fail when the docs hold a sensitive value, such as an IP address or a home directory.

Gitleaks does the search with the patterns of ``.gitleaks-docs.toml``.
"""

import logging
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / ".gitleaks-docs.toml"
NO_IGNORE_FILE = ".no-gitleaksignore"
SCANNED_PATHS = ("docs", "AGENTS.md", "CLAUDE.md", "README.md", "DEMO-CHANGES.md")
SKIPPED_DIRECTORIES = ("docs/specs", "docs/research")
# gitleaks gets the second path as its ignore file, so that no ignore file of the root applies.
REFUSED_FILES = ("docs/.gitleaksignore", NO_IGNORE_FILE)


def find_path_errors(root: Path) -> list[str]:
    """Find paths that make gitleaks miss a hit and still exit with 0.

    Args:
        root: The repository root that holds the scanned paths.

    Returns:
        One message per path.
    """
    errors = []
    for path in SCANNED_PATHS:
        target = root / path
        if target.is_symlink():
            errors.append(f"{path} is a symlink, which gitleaks does not follow.")
        elif path == "docs" and not target.is_dir():
            errors.append(f"{path} is not a directory.")
        elif path != "docs" and not target.is_file():
            errors.append(f"{path} is not a regular file.")
    for target in sorted((root / "docs").rglob("*")):
        relative = target.relative_to(root)
        if target.is_symlink() and not any(relative.is_relative_to(skipped) for skipped in SKIPPED_DIRECTORIES):
            errors.append(f"{relative} is a symlink, which gitleaks does not follow.")
    errors.extend(f"remove {path}, because it hides hits." for path in REFUSED_FILES if (root / path).exists())
    return errors


def scan(root: Path) -> int:
    """Scan the docs below a repository root for sensitive values.

    Args:
        root: The repository root that holds the scanned paths.

    Returns:
        0 when all paths are clean, 1 on a hit or an error.
    """
    errors = find_path_errors(root)
    for error in errors:
        logger.error("Error: %s", error)
    failed = bool(errors)
    for path in SCANNED_PATHS:
        command = [
            "gitleaks",
            "dir",
            path,
            "--config",
            str(CONFIG),
            "--gitleaks-ignore-path",
            str(root / NO_IGNORE_FILE),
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
