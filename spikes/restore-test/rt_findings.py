# SPDX-License-Identifier: MPL-2.0
"""Keep the findings of a run in the log directory, which stays after `restore-test-down`."""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter
from rt_cluster import Context
from rt_report import Finding
from rt_state import write_private

logger = logging.getLogger(__name__)

Mode = Literal["full", "omit-zitadel-secrets"]
LOG_DIR = "restore-test-logs"
FINDINGS_FILE = "findings.json"
HEAD_LINES = 4
TAIL_LINES = 20
LINE_LENGTH = 400
FINDINGS = TypeAdapter(tuple[Finding, ...])


def _run_dir(ctx: Context) -> Path:
    """Return the directory of the run in the log directory."""
    return ctx.settings.config_dir / LOG_DIR / ctx.store.load().run_id


def findings_file(ctx: Context, mode: Mode) -> Path:
    """Return the path of the findings of the last restore and its check, apart for the exploring restore."""
    folder = _run_dir(ctx) if mode == "full" else _run_dir(ctx) / "explore"
    return folder / FINDINGS_FILE


def report_file(ctx: Context) -> Path:
    """Return the path of the report of the run."""
    return _run_dir(ctx) / "report.md"


def _aside(path: Path, number: int) -> Path:
    """Return the name of a file of an earlier attempt."""
    return path.with_name(f"{path.stem}-attempt-{number}{path.suffix}")


def start_attempt(ctx: Context, mode: Mode) -> None:
    """Move the findings of the earlier attempt in this mode, and the report about them, to a name with a number."""
    files = [findings_file(ctx, mode), *([report_file(ctx)] if mode == "full" else [])]
    number = 1
    while any(_aside(path, number).exists() for path in files):
        number += 1
    for path in files:
        if path.exists():
            path.rename(_aside(path, number))


def load(path: Path) -> tuple[Finding, ...]:
    """Return the findings in a file, or nothing when it does not exist."""
    return FINDINGS.validate_json(path.read_text(encoding="utf-8")) if path.exists() else ()


def record(ctx: Context, path: Path, finding: Finding) -> None:
    """Add a masked finding to a file."""
    masked = finding.model_copy(update={"detail": ctx.shell.clean(finding.detail)})
    write_private(path, FINDINGS.dump_json((*load(path), masked), indent=2).decode())


def shorten(text: str) -> str:
    """Return the first and the last lines of a masked text, without the end of a long line."""
    lines = [line[:LINE_LENGTH] for line in text.splitlines()]
    if len(lines) > HEAD_LINES + TAIL_LINES:
        lines = [*lines[:HEAD_LINES], "...", *lines[-TAIL_LINES:]]
    return "\n".join(lines)


def run_step(ctx: Context, path: Path, name: str, step: Callable[[], str]) -> None:
    """Run a step and record its result; the text that the step returns is the detail.

    Raises:
        Exception: The step failed. The finding holds the message.
    """
    try:
        detail = step()
    except Exception as err:
        # Masked before the cut, because a part of a value is not recognised.
        detail = shorten(ctx.shell.clean(f"{type(err).__name__}: {err}"))
        record(ctx, path, Finding(step=name, ok=False, detail=detail))
        raise
    record(ctx, path, Finding(step=name, ok=True, detail=detail))
    logger.info("Step done: %s", name)


def try_step(ctx: Context, path: Path, name: str, step: Callable[[], str]) -> None:
    """Run a step and record its result, and go on after a failure."""
    try:
        run_step(ctx, path, name, step)
    except Exception:
        logger.exception("Step failed: %s", name)
