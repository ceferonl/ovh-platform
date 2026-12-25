"""Offline tests for the results of background recipes in `e2e/recipe_log.py`."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from recipe_log import RecipeRun, RecipeRunError, read_recipe_run

RECIPE = "prod-apply"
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
        started_at=datetime(2027, 1, 15, 8, 0, 0, tzinfo=UTC),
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
