"""Read the log, the length and the exit code of a `just` recipe that ran in its own unit."""

from pathlib import Path

from pydantic import BaseModel


class RecipeRunError(AssertionError):
    """A recipe has no usable result. The message holds no line of its log."""


class RecipeRun(BaseModel, frozen=True):
    """The log and the length in seconds of a recipe that ended with exit code 0."""

    log: str
    seconds: int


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


def read_recipe_run(folder: Path, recipe: str) -> RecipeRun:
    """Read the result of a recipe from its files `.log`, `.start`, `.end` and `.rc`.

    Args:
        folder: Folder with the files. `.start` and `.end` hold epoch seconds, `.rc` holds the exit code.
        recipe: Name of the recipe, which is also the name of the files.

    Returns:
        The log and the length of the run.

    Raises:
        RecipeRunError: The recipe still runs or failed, or a file is missing or unusable.
    """
    if not (folder / f"{recipe}.rc").is_file():
        msg = f"{recipe} has no result in {folder}, so it still runs or never started"
        raise RecipeRunError(msg)
    exit_code = _read_number(folder, f"{recipe}.rc")
    if exit_code != 0:
        msg = f"{recipe} ended with exit code {exit_code}"
        raise RecipeRunError(msg)
    seconds = _read_number(folder, f"{recipe}.end") - _read_number(folder, f"{recipe}.start")
    if seconds < 0:
        msg = f"{recipe} ended before it started"
        raise RecipeRunError(msg)
    return RecipeRun(log=_read(folder, f"{recipe}.log"), seconds=seconds)
