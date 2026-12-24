"""Packs `demo/presentatie` and a recording into `presentatie.zip` after a scan for secrets."""

import html
import logging
import re
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from record_session import VIDEO_NAME
from recording_plan import format_date_nl
from secret_guard import SecretGuard, SecretLeakError, load_known_secrets

logger = logging.getLogger(__name__)

SOURCE_DIR = Path(__file__).resolve().parents[1] / "demo" / "presentatie"
SECRETS_DIR = Path(".config") / "ovh-platform"
PACKAGE_DIR = "presentatie"
ZIP_NAME = "presentatie.zip"
INDEX_NAME = "index.html"
DATE_SLOT = re.compile(r"(<(\w+)\b[^>]*\sdata-demo-date(?:\s[^>]*)?>)\s*(</\2>)")
MIN_ARGS = 2
MAX_ARGS = 3


def fill_demo_date(index_html: str, demo_date: date | None) -> str:
    """Fill the empty element with `data-demo-date`.

    Args:
        index_html: The deck page.
        demo_date: The date, or None to leave the slot empty.

    Returns:
        The page with the date text in the slot.

    Raises:
        ValueError: The page does not hold exactly one empty date slot.
    """
    found = len(DATE_SLOT.findall(index_html))
    if found != 1:
        msg = f"expected exactly one empty data-demo-date element, found {found}"
        raise ValueError(msg)
    text = html.escape(format_date_nl(demo_date)) if demo_date else ""
    return DATE_SLOT.sub(lambda match: f"{match.group(1)}{text}{match.group(3)}", index_html, count=1)


def _leaks(root: Path, guard: SecretGuard) -> list[str]:
    return [
        f"{finding.name} in {path.relative_to(root.parent).as_posix()}"
        for path in sorted(root.rglob("*"))
        if path.is_file()
        for finding in guard.scan_bytes(path.read_bytes(), path.name)
    ]


def build_package(source_dir: Path, video: Path, guard: SecretGuard, demo_date: date | None) -> Path:
    """Copy the deck and the video, fill the date, scan every file and write the zip.

    Args:
        source_dir: The deck folder.
        video: The recording. The zip goes next to it.
        guard: The guard that scans every packaged file.
        demo_date: The demo date, or None for an empty slot.

    Returns:
        The path of `presentatie.zip`.

    Raises:
        FileNotFoundError: The video is missing.
        ValueError: The deck has no single date slot.
        SecretLeakError: A packaged file holds a secret. The message names the file and the key.
    """
    if not video.is_file():
        msg = f"recording not found: {video}"
        raise FileNotFoundError(msg)
    target = video.parent / ZIP_NAME
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / PACKAGE_DIR
        shutil.copytree(source_dir, package)
        shutil.copyfile(video, package / VIDEO_NAME)
        index = package / INDEX_NAME
        index.write_text(fill_demo_date(index.read_text(encoding="utf-8"), demo_date), encoding="utf-8")
        leaks = _leaks(package, guard)
        if leaks:
            msg = "secret found in the package: " + "; ".join(leaks)
            raise SecretLeakError(msg)
        partial = target.with_suffix(".zip.part")
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(package.rglob("*")):
                    if path.is_file():
                        archive.write(path, path.relative_to(package.parent).as_posix())
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return target


def main(argv: Sequence[str]) -> int:
    """Build `presentatie.zip` from the command line.

    Args:
        argv: The video, the `.env` file and an optional date as YYYY-MM-DD. An empty date means no date.

    Returns:
        The exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not MIN_ARGS <= len(argv) <= MAX_ARGS:
        logger.error("usage: presentation_package.py <video> <env-file> [<YYYY-MM-DD>]")
        return 2
    video, env_file = Path(argv[0]), Path(argv[1])
    demo_date = date.fromisoformat(argv[2]) if len(argv) == MAX_ARGS and argv[2] else None
    secret_files = sorted((Path.home() / SECRETS_DIR).glob("*.secrets"))
    try:
        guard = SecretGuard(load_known_secrets(env_file, secret_files))
    except FileNotFoundError as err:
        logger.error("%s", err)  # noqa: TRY400
        return 1
    zip_path = build_package(SOURCE_DIR, video, guard, demo_date)
    logger.info("Wrote %s", zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
