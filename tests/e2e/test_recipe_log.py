"""Offline tests for the results of background recipes in `e2e/recipe_log.py`."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from recipe_log import (
    RecipeRun,
    RecipeRunError,
    check_fresh,
    has_result,
    plain_text,
    read_newest_run,
    read_recipe_run,
    read_target_run,
)

RECIPE = "prod-apply"
START = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
FILES = {"log": "bucket 10.0.0.1\nklaar\n", "start": "1800000000\n", "end": "1800000410\n", "rc": "0\n"}


def _write_run(folder: Path, **changes: str | None) -> None:
    for suffix, text in {**FILES, **changes}.items():
        if text is not None:
            (folder / f"{RECIPE}.{suffix}").write_text(text, encoding="utf-8")


def test_finished_run_is_read(tmp_path: Path) -> None:
    """A run with exit code 0 gives its log, its moments and its length."""
    _write_run(tmp_path)

    run = read_recipe_run(tmp_path, RECIPE)

    assert run == RecipeRun(
        log="bucket 10.0.0.1\nklaar\n",
        started_at=START,
        ended_at=datetime(2027, 1, 15, 8, 6, 50, tzinfo=UTC),
    )
    assert run.seconds == 410


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"rc": None}, "prod-apply has no result"),
        ({"rc": "2\n"}, "prod-apply ended with exit code 2"),
        ({"rc": "\n"}, r"prod-apply\.rc holds no whole number"),
        ({"end": None}, r"prod-apply\.end is missing"),
        ({"start": "gisteren"}, r"prod-apply\.start holds no whole number"),
        ({"end": "9" * 30}, r"prod-apply\.end holds no moment"),
        ({"end": "1799999999"}, "prod-apply ended before it started"),
        ({"log": None}, r"prod-apply\.log is missing"),
    ],
    ids=["running", "failed", "empty-code", "no-end", "bad-start", "bad-end", "negative", "no-log"],
)
def test_unusable_run_is_refused(tmp_path: Path, changes: dict[str, str | None], match: str) -> None:
    """A run without a good result stops with a reason that quotes no log line."""
    _write_run(tmp_path, **changes)

    with pytest.raises(RecipeRunError, match=match) as caught:
        read_recipe_run(tmp_path, RECIPE)

    assert "10.0.0.1" not in str(caught.value)


def test_result_shows_the_end(tmp_path: Path) -> None:
    """The exit code comes last, so only that file shows that the recipe ended."""
    _write_run(tmp_path, rc=None)
    assert not has_result(tmp_path, RECIPE)

    _write_run(tmp_path, rc="1")
    assert has_result(tmp_path, RECIPE)


def test_colors_are_removed() -> None:
    assert plain_text('\x1b[33m~\x1b[0m\x1b[0m version = "4.2" \x1b[33m->\x1b[0m "4.3"') == '~ version = "4.2" -> "4.3"'


@pytest.mark.parametrize(("seconds", "fresh"), [(-1, False), (0, True), (600, True)])
def test_run_must_follow_the_start(seconds: int, fresh: bool) -> None:  # noqa: FBT001
    """A run from before the recording belongs to an earlier recording."""
    if fresh:
        check_fresh(RECIPE, START + timedelta(seconds=seconds), START)
    else:
        with pytest.raises(RecipeRunError, match="prod-apply started before this recording"):
            check_fresh(RECIPE, START + timedelta(seconds=seconds), START)


def test_newest_run_of_a_target_is_read(tmp_path: Path) -> None:
    """The run ID in the name chooses the log, also when another target or an older run was written later."""
    for name in ("local-20270115080000", "local-20270114080000", "probe-stop-20270116080000", "local-kopie"):
        (tmp_path / f"run-{name}.log").write_text(name, encoding="utf-8")
    written = (START + timedelta(minutes=5)).timestamp()
    os.utime(tmp_path / "run-local-20270115080000.log", (written, written))

    run = read_newest_run(tmp_path, "local")

    assert (run.run_id, run.log) == ("20270115080000", "local-20270115080000")
    assert (run.started_at, run.written_at) == (START, START + timedelta(minutes=5))


def test_missing_target_run_is_refused(tmp_path: Path) -> None:
    (tmp_path / "run-local-20270115080000.log").touch()

    with pytest.raises(RecipeRunError, match=r"no log run-probe-stop-<run ID>\.log"):
        read_newest_run(tmp_path, "probe-stop")


def test_run_of_an_id_is_read(tmp_path: Path) -> None:
    """The start of a probe belongs to its run ID, also when a newer one exists."""
    for run_id in ("20270115080000", "20270116080000"):
        (tmp_path / f"run-probe-start-{run_id}.log").write_text(run_id, encoding="utf-8")

    run = read_target_run(tmp_path, "probe-start", "20270115080000")

    assert (run.run_id, run.log, run.started_at) == ("20270115080000", "20270115080000", START)
    with pytest.raises(RecipeRunError, match=r"run-probe-start-20270114080000\.log is missing"):
        read_target_run(tmp_path, "probe-start", "20270114080000")
