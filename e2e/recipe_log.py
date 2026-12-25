"""Read the results of `just` recipes: of a recipe in its own unit, and of `kafka-spike-run`."""

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import AwareDatetime, BaseModel

COLOR_CODE = re.compile(r"\x1b\[[0-9;]*m")
RUN_ID_FORMAT = "%Y%m%d%H%M%S"
RUN_ID_GLOB = "[0-9]" * 14


class RecipeRunError(AssertionError):
    """A recipe has no usable result. The message holds no line of its log."""


class RecipeRun(BaseModel, frozen=True):
    """The log, the start and the end of a recipe that ended with exit code 0."""

    log: str
    started_at: AwareDatetime
    ended_at: AwareDatetime

    @property
    def seconds(self) -> float:
        """Length of the run."""
        return (self.ended_at - self.started_at).total_seconds()


class TargetRun(BaseModel, frozen=True):
    """The log of one `kafka-spike-run`, the moment in its run ID and the moment of its last line."""

    run_id: str
    log: str
    started_at: AwareDatetime
    written_at: AwareDatetime


def _read(folder: Path, name: str) -> str:
    try:
        return (folder / name).read_text(encoding="utf-8")
    except FileNotFoundError as err:
        msg = f"{name} is missing in {folder}"
        raise RecipeRunError(msg) from err


def _read_number(folder: Path, name: str) -> int:
    text = _read(folder, name).strip()
    if not text.isdecimal():
        msg = f"{name} holds no whole number"
        raise RecipeRunError(msg)
    return int(text)


def _read_moment(folder: Path, name: str) -> datetime:
    seconds = _read_number(folder, name)
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, ValueError, OSError) as err:
        msg = f"{name} holds no moment"
        raise RecipeRunError(msg) from err


def has_result(folder: Path, recipe: str) -> bool:
    """Return whether a recipe in its own unit has ended, with success or not."""
    return (folder / f"{recipe}.rc").is_file()


def read_recipe_run(folder: Path, recipe: str) -> RecipeRun:
    """Read the result of a recipe from its files `.log`, `.start`, `.end` and `.rc`.

    Args:
        folder: Folder with the files. `.start` and `.end` hold epoch seconds, `.rc` holds the exit code.
        recipe: Name of the recipe, which is also the name of the files.

    Returns:
        The log, the start and the end of the run, in whole seconds.

    Raises:
        RecipeRunError: The recipe still runs or failed, or a file is missing or unusable.
    """
    if not has_result(folder, recipe):
        msg = f"{recipe} has no result in {folder}, so it still runs or never started"
        raise RecipeRunError(msg)
    exit_code = _read_number(folder, f"{recipe}.rc")
    if exit_code != 0:
        msg = f"{recipe} ended with exit code {exit_code}"
        raise RecipeRunError(msg)
    started_at = _read_moment(folder, f"{recipe}.start")
    ended_at = _read_moment(folder, f"{recipe}.end")
    if ended_at < started_at:
        msg = f"{recipe} ended before it started"
        raise RecipeRunError(msg)
    return RecipeRun(log=_read(folder, f"{recipe}.log"), started_at=started_at, ended_at=ended_at)


def read_target_run(folder: Path, target: str, run_id: str) -> TargetRun:
    """Read the log of one run of `just kafka-spike-run`.

    Args:
        folder: Folder with the files `run-<target>-<run ID>.log`.
        target: Name of the target, such as `local`.
        run_id: ID of the run.

    Returns:
        The log and its moments.

    Raises:
        RecipeRunError: The run has no log.
    """
    name = f"run-{target}-{run_id}.log"
    return TargetRun(
        run_id=run_id,
        log=_read(folder, name),
        started_at=datetime.strptime(run_id, RUN_ID_FORMAT).replace(tzinfo=UTC),
        written_at=datetime.fromtimestamp((folder / name).stat().st_mtime, tz=UTC),
    )


def read_newest_run(folder: Path, target: str) -> TargetRun:
    """Read the log with the highest run ID of a target of `just kafka-spike-run`.

    Args:
        folder: Folder with the files `run-<target>-<run ID>.log`.
        target: Name of the target, such as `local`.

    Returns:
        The log and its moments.

    Raises:
        RecipeRunError: The target has no log.
    """
    prefix = f"run-{target}-"
    paths = sorted(folder.glob(f"{prefix}{RUN_ID_GLOB}.log"))
    if not paths:
        msg = f"{folder} has no log {prefix}<run ID>.log"
        raise RecipeRunError(msg)
    return read_target_run(folder, target, paths[-1].stem.removeprefix(prefix))


def check_fresh(name: str, started_at: datetime, recording_start: datetime) -> None:
    """Check that a run belongs to this recording.

    Args:
        name: Name of the run, for the message.
        started_at: Start of the run, timezone-aware.
        recording_start: Start of the recording, timezone-aware.

    Raises:
        RecipeRunError: The run started before the recording.
    """
    if started_at < recording_start:
        msg = f"{name} started before this recording, so its log is of an earlier run"
        raise RecipeRunError(msg)


def plain_text(log: str) -> str:
    """Return a log without color codes."""
    return COLOR_CODE.sub("", log)
