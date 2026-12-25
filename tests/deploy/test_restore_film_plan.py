"""Check the scenes, texts and checks of the recovery test video (#383) offline."""

import importlib
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from recording_plan import RecordingMeta
from secret_guard import private_findings
from subtitles import hold_seconds, wrap_cue

# The rt_* modules import each other by plain name, so the tests use the same names.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "spikes" / "restore-test"))
plan = importlib.import_module("rt_film_plan")
rt_report = importlib.import_module("rt_report")
rt_stand = importlib.import_module("rt_stand")
rt_state = importlib.import_module("rt_state")


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, 12, 25, hour, minute, second, tzinfo=UTC)


STAMPS = {name: _at(12, 0) for _, first, last in rt_report.STEPS for name in (first, last)} | {
    "restore_started": _at(12, 0),
    "restore_ended": _at(12, 15, 36),
    "lost_at": _at(11, 40),
    "cleanup_started": _at(11, 40),
    "cleanup_ended": _at(11, 43, 25),
}
STATE = rt_state.RunState(stamps=STAMPS)
ITEM = {"primaryCode": {"code": "100001"}, "displayName": "Test Persoon", "ext": {"x-ceda-hr": {"fte": 0.8}}}
ENDED = datetime.fromtimestamp(1798201000, UTC)


def stand(**rows: int) -> "rt_stand.Stand":
    """Make a stand with one table per name and three filled services."""
    return rt_stand.Stand(
        taken_at=_at(11, 0),
        tables={name: rt_stand.TableStand(rows=count, checksum=f"sum-{name}") for name, count in rows.items()},
        services={name: frozenset({"id-1"}) for name in rt_stand.REQUIRED_SERVICES},
    )


FULL = {
    "lake.bronze.a": 2,
    "lake.bronze.b": 3,
    "lake.silver.a": 1,
    "lake.gold.a": 1,
    "lake.platinum.a": 1,
    "ods.x": 4,
    "hr.y": 1,
}


def _run_answer(origin: dict[str, str] | None) -> dict[str, object]:
    run = {"runId": "run-1", "endTime": 1798201000.0, "repositoryOrigin": origin}
    return {"data": {"runsOrError": {"results": [run]}}}


def test_scenes_fit_the_limits() -> None:
    """Every text fits its lines and time, and the whole video stays well below its limit."""
    scenes = (*plan.BEFORE_SCENES, *(plan.with_minutes(scene, STATE) for scene in plan.AFTER_SCENES))
    for text in (text for scene in scenes for text in scene.texts):
        wrap_cue(text)
    # A segment ends about 2.2 s after its last subtitle.
    assert sum(hold_seconds(scene.texts) + 2.2 for scene in scenes) < 150


@pytest.mark.parametrize(("seconds", "shown"), [(936, "16 minuten"), (62, "1 minuut"), (5, "1 minuut")])
def test_restore_time_is_named(seconds: int, shown: str) -> None:
    """The restore scene names the time of the restore in whole minutes."""
    ended = STAMPS["restore_started"] + timedelta(seconds=seconds)
    state = rt_state.RunState(stamps=STAMPS | {"restore_ended": ended})
    scene = next(scene for scene in plan.AFTER_SCENES if scene.key == "restore")
    assert plan.with_minutes(scene, state).texts[1] == f"Dit herstel duurde ongeveer {shown}."


def test_scene_without_time_is_unchanged() -> None:
    assert plan.with_minutes(plan.BEFORE_SCENES[0], STATE) == plan.BEFORE_SCENES[0]


def test_missing_stamp_stops() -> None:
    """A state without stamps stops with the name of the missing stamp."""
    empty = rt_state.RunState()
    restore = next(scene for scene in plan.AFTER_SCENES if scene.key == "restore")
    with pytest.raises(plan.FilmCheckError, match="restore_started"):
        plan.with_minutes(restore, empty)
    with pytest.raises(plan.FilmCheckError, match="restore_started"):
        plan.restore_lines(empty)
    with pytest.raises(plan.FilmCheckError, match="cleanup_started"):
        plan.loss_lines(empty)


def test_latest_run() -> None:
    answer = _run_answer({"repositoryLocationName": "hr"})
    assert plan.latest_run(answer, None) == plan.ChainRun(run_id="run-1", location="hr", ended_at=ENDED)


def test_old_run_is_refused() -> None:
    answer = _run_answer({"repositoryLocationName": "hr"})
    with pytest.raises(plan.FilmCheckError, match="before the restore"):
        plan.latest_run(answer, ENDED + timedelta(seconds=1))


@pytest.mark.parametrize("answer", [{}, {"data": {"runsOrError": {"results": []}}}, _run_answer(None)])
def test_unusable_answer_is_refused(answer: dict[str, object]) -> None:
    with pytest.raises(plan.FilmCheckError):
        plan.latest_run(answer, None)


def test_run_query_asks_for_the_chain() -> None:
    assert 'pipelineName: "hr_chain_job", statuses: [SUCCESS]}, limit: 1' in plan.RUN_QUERY
    assert "repositoryOrigin { repositoryLocationName }" in plan.RUN_QUERY


def _row(lines: str, label: str) -> list[str]:
    return next(line.split() for line in lines.splitlines() if line.startswith(label))


def test_stand_lines_per_layer() -> None:
    """Each layer has a line with its tables and rows, and the last line has the total."""
    tables = {"lake.bronze.a": 2, "lake.bronze.b": 3, "lake.quarantine.a": 1, "ods.x": 4}
    lines = plan.stand_lines(stand(**tables), None)
    assert _row(lines, "Brons") == ["Brons", "2", "5"]
    assert _row(lines, "ODS") == ["ODS", "1", "4"]
    assert _row(lines, "Quarantaine") == ["Quarantaine", "1", "1"]
    assert _row(lines.splitlines()[-1], "Totaal") == ["Totaal", "4", "10"]
    assert max(map(len, lines.splitlines())) <= 60


def test_stand_lines_after_restore() -> None:
    before = stand(**{"lake.bronze.a": 2, "lake.bronze.b": 3, "new.z": 1})
    lines = plan.stand_lines(before, before)
    assert "back-up" in lines.splitlines()[0]
    assert "herstel" in lines.splitlines()[0]
    assert _row(lines, "Brons") == ["Brons", "2", "5", "5"]
    assert _row(lines, "new") == ["new", "1", "1", "1"]


def test_equal_stand_passes() -> None:
    plan.require_equal_stand(stand(**FULL), stand(**FULL))


def test_changed_stand_is_refused() -> None:
    """Another checksum with the same number of rows is a difference."""
    now = stand(**FULL)
    tables = now.tables | {"lake.gold.a": rt_stand.TableStand(rows=1, checksum="other")}
    with pytest.raises(plan.FilmCheckError, match=r"lake\.gold\.a"):
        plan.require_equal_stand(stand(**FULL), now.model_copy(update={"tables": tables}))


def test_stand_without_layer_is_refused() -> None:
    """Two equal stands still fail when a layer has no table."""
    empty = stand(**{name: rows for name, rows in FULL.items() if name != "ods.x"})
    with pytest.raises(plan.FilmCheckError, match=r"ods\."):
        plan.require_equal_stand(empty, empty)


def test_restore_lines() -> None:
    """There is one line per restore step, without its prefix and with its duration."""
    lines = plan.restore_lines(STATE).splitlines()
    assert any(line.startswith("hr en ods vergelijken met de back-up ") for line in lines)
    steps = [step for step in rt_report.STEPS if step[0].startswith("Herstel: ")]
    assert len(lines) == len(steps)
    for line, (name, first, last) in zip(lines, steps, strict=True):
        assert line.startswith(name.removeprefix("Herstel: "))
        assert line.endswith(rt_report.duration(STATE, first, last))
        assert len(line) <= 60


def test_loss_lines() -> None:
    lines = plan.loss_lines(STATE)
    assert "vernietigd" in lines
    assert "3 min 25 s" in lines
    assert private_findings(lines, "loss") == []


def test_api_lines() -> None:
    """The page shows both status codes and the first three employees."""
    lines = plan.api_lines(403, [ITEM] * 4)
    assert "HTTP 403" in lines
    assert "HTTP 200" in lines
    rows = [json.loads(line) for line in lines.splitlines() if line.startswith("{")]
    assert rows == [{"medewerker": "100001", "naam": "Test Persoon", "fte": 0.8}] * 3


@pytest.mark.parametrize(("refused", "items"), [(200, [ITEM]), (403, []), (403, [{"displayName": "x"}])])
def test_api_lines_refuse(refused: int, items: list[dict[str, object]]) -> None:
    with pytest.raises(plan.FilmCheckError):
        plan.api_lines(refused, items)


def test_commands_name_the_recipes() -> None:
    assert plan.BACKUP_COMMAND == "just restore-test-backup"
    assert plan.LOSE_COMMAND == "just restore-test-lose"
    assert plan.RESTORE_COMMAND == "just restore-test-restore"
    assert plan.CHECK_COMMAND == "just restore-test-check"


def test_film_pages() -> None:
    """The title page escapes the meta values and the closing page names the back-up."""
    meta = RecordingMeta(environment="<test>", commit="abc1234", recorded_on=date(2026, 12, 25))
    title = plan.film_title_page(meta)
    assert "Hersteltest van het hele platform" in title
    assert "25 december 2026" in title
    assert "&lt;test&gt;" in title
    assert "abc1234" in title
    assert "Hersteld vanaf een back-up buiten het cluster" in plan.film_closing_page()
