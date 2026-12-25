"""Offline tests for the retakes, the preparation and the cleanup in `e2e/record_full.py`."""

import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from unittest.mock import Mock, create_autospec

import pytest
import record_full
from film import FilmSegment
from film_screen import FilmScreen, ScanGapError
from full_plan import FULL_SCENES, PANELS
from playwright.sync_api import Browser, BrowserContext, Page
from pydantic import SecretStr
from record_full import (
    Cameras,
    ChainRun,
    FullFilm,
    RetakeScreen,
    Session,
    film_chain,
    film_scenes,
    panel_answer,
    prepare_delivery,
    receiver_stopped,
    replay,
    retry_check,
    run_seconds,
)
from recording_plan import RecordingCheckError, RecordingMeta
from secret_guard import SecretGuard, SecretLeakError

from stack import ACTIVE_RUNS, LOCATION_RUNS, RESET_SCHEDULE, SCHEDULE_ID, STOP_SCHEDULE, StackError

RUN_ID = "11111111-2222-3333-4444-555555555555"
FILE = f"hr-medewerkers-{RUN_ID}.csv"
STOP = "uc3 stop uc3-sftp-receiver"
START = "uc3 start uc3-sftp-receiver"
START_CAMEL = "uc3 start uc3-camel"
SEGMENT = FilmSegment(path=Path("x.webm"), seconds=1, texts=("Tekst.",), check="gezien")


class FakeClock:
    """Time that only moves when the script sleeps."""

    def __init__(self, log: list[str]) -> None:
        """Start at zero and write each sleep to the log."""
        self.now = 0.0
        self._log = log

    def sleep(self, seconds: float) -> None:
        """Move the time forward."""
        self.now += seconds
        self._log.append(f"sleep {seconds:.0f}")

    def monotonic(self) -> float:
        """Return the current time in seconds."""
        return self.now


class FakeJust:
    """Runner that logs each recipe, answers with a text and fails on chosen recipes."""

    def __init__(self, log: list[str], answers: dict[str, bytes] | None = None) -> None:
        """Store the log and the answer per recipe. A recipe without an answer prints nothing."""
        self._log = log
        self._answers = answers or {}
        self.failing: dict[str, BaseException] = {}

    def __call__(self, argv: Sequence[str], stdin: bytes | None) -> bytes:
        """Log the recipe, and raise its error or return its answer."""
        assert stdin is None
        recipe = " ".join(argv)
        self._log.append(recipe)
        if recipe in self.failing:
            raise self.failing[recipe]
        return self._answers.get(recipe, b"")


@pytest.fixture
def log() -> list[str]:
    """Give the shared log of the recipes, the sleeps and the scenes."""
    return []


@pytest.mark.parametrize("error", [StackError("kapot"), KeyboardInterrupt(), SystemExit(143)], ids=repr)
def test_receiver_restarts_on_error(log: list[str], error: BaseException) -> None:
    with pytest.raises(type(error)), receiver_stopped(FakeJust(log)):
        raise error

    assert log == [STOP, START]


def test_receiver_restarts_after_half_stop(log: list[str]) -> None:
    """A stop that fails is followed by a start, and the block does not run."""
    just = FakeJust(log)
    just.failing[STOP] = StackError("timed out")

    with pytest.raises(StackError, match="timed out"), receiver_stopped(just):
        pytest.fail("the block ran")

    assert log == [STOP, START]


@pytest.mark.parametrize("error", [StackError("timed out"), KeyboardInterrupt()], ids=repr)
def test_failed_replay_starts_camel(log: list[str], error: BaseException) -> None:
    just = FakeJust(log)
    just.failing["uc3-replay"] = error

    with pytest.raises(type(error)):
        replay(just)

    assert log == ["uc3-replay", START_CAMEL]


def test_replay_gives_its_output(log: list[str]) -> None:
    assert replay(FakeJust(log, {"uc3-replay": b"klaar"})) == "klaar"
    assert log == ["uc3-replay"]


def _failing_film(monkeypatch: pytest.MonkeyPatch, errors: list[Exception]) -> list[str]:
    """Make `FilmScreen.film` raise the errors in turn and then give a segment. Return the filmed names."""
    filmed: list[str] = []

    def film(_self: FilmScreen, name: str, *_args: object) -> FilmSegment:
        filmed.append(name)
        if errors:
            raise errors.pop(0)
        return SEGMENT

    monkeypatch.setattr(FilmScreen, "film", film)
    return filmed


def _retake_screen(tmp_path: Path) -> RetakeScreen:
    return RetakeScreen(create_autospec(Page, instance=True), SecretGuard({}), tmp_path)


def test_scan_gap_gives_a_retake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Two scan gaps cost two retakes of that segment only."""
    filmed = _failing_film(monkeypatch, [ScanGapError("gat"), ScanGapError("gat")])

    assert _retake_screen(tmp_path).film("DP-1-1", ("Tekst.",), "gezien") == SEGMENT
    assert filmed == ["DP-1-1"] * 3


def test_third_scan_gap_stops(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    filmed = _failing_film(monkeypatch, [ScanGapError("gat") for _ in range(3)])

    with pytest.raises(ScanGapError):
        _retake_screen(tmp_path).film("DP-1-1", ("Tekst.",), "gezien")

    assert len(filmed) == 3


def test_real_finding_has_no_retake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    filmed = _failing_film(monkeypatch, [SecretLeakError("secret found")])

    with pytest.raises(SecretLeakError):
        _retake_screen(tmp_path).film("DP-1-1", ("Tekst.",), "gezien")

    assert len(filmed) == 1


def test_check_is_repeated_until_it_passes(log: list[str]) -> None:
    results: list[str | None] = [None, None, "gezien"]

    def check() -> str:
        result = results.pop(0)
        if result is None:
            raise RecordingCheckError
        return result

    assert retry_check(FakeClock(log), check) == "gezien"
    assert log == ["sleep 5", "sleep 5"]


def test_check_stops_after_five_minutes(log: list[str]) -> None:
    clock = FakeClock(log)

    def check() -> str:
        msg = "geen bericht"
        raise RecordingCheckError(msg)

    with pytest.raises(RecordingCheckError, match="geen bericht"):
        retry_check(clock, check)

    assert clock.now == 300


def test_preparation_waits_for_the_file(monkeypatch: pytest.MonkeyPatch, log: list[str]) -> None:
    """The replay and the reset come first, and only a file of a new run ends the preparation."""
    old = f"hr-medewerkers-{RUN_ID.replace('1', '9')}.csv"
    listings = [f"{old}\n{old}.done\n", f"{old}\n{old}.done\n{FILE}\n{FILE}.done\n"]
    just = FakeJust(log)

    def run(argv: Sequence[str], stdin: bytes | None) -> bytes:
        just(argv, stdin)
        return listings.pop(0).encode() if list(argv) == ["uc3-files"] else b""

    def prepare(stack: record_full.Stack) -> str:
        log.append("prepare_start")
        stack.known.add(RUN_ID)
        return "2027-01-14T12:00:00Z"

    monkeypatch.setattr(record_full, "prepare_start", prepare)
    stack = record_full.Stack(FakeJust([]), create_autospec(record_full.Chain), {"oud"}, FakeClock(log))

    assert prepare_delivery(run, stack) == "2027-01-14T12:00:00Z"
    assert log == [START, "uc3-replay", "uc3-reset", "prepare_start", "uc3-files", "sleep 5", "uc3-files"]


def _logging_film(log: list[str]) -> FullFilm:
    """Make a film whose scenes only write their key to the log."""
    film = create_autospec(FullFilm, instance=True)
    run = ChainRun(run_id=RUN_ID, launched_at=0)

    def scene(key: str, result: object) -> object:
        return lambda *_args: log.append(key) or result

    film.title.side_effect = scene("title", [SEGMENT])
    film.start_position.side_effect = scene("DP-1", [SEGMENT])
    film.mutation.side_effect = scene("DP-2", [SEGMENT])
    film.chain_run.side_effect = scene("DP-3", (run, [SEGMENT]))
    film.layers.side_effect = scene("DP-4", [SEGMENT])
    film.gateway.side_effect = scene("GW-3", [SEGMENT])
    film.cdc.side_effect = scene("SB-1", [SEGMENT])
    film.dead_letter.side_effect = scene("SB-3", [SEGMENT])
    film.recovery.side_effect = scene("SB-4", [SEGMENT])
    film.lineage.side_effect = scene("ML-1", [SEGMENT])
    film.monitoring.side_effect = scene("ML-2", [SEGMENT])
    film.closing.side_effect = scene("closing", [SEGMENT])
    return film


def test_scenes_are_filmed_in_order(log: list[str]) -> None:
    """The receiver is off from DP-1 to SB-3, and Prometheus gets two minutes before the recovery."""
    segments = film_scenes(_logging_film(log), FakeJust(log), FakeClock(log))

    keys = [scene.key for scene in FULL_SCENES]
    recovery = keys.index("SB-4")
    assert log == [STOP, *keys[:recovery], "sleep 120", START, *keys[recovery:]]
    assert len(segments) == len(keys)


def test_failed_scene_starts_the_receiver(log: list[str]) -> None:
    film = _logging_film(log)
    film.layers.side_effect = SecretLeakError("secret found")

    with pytest.raises(SecretLeakError):
        film_scenes(film, FakeJust(log), FakeClock(log))

    assert log[-1] == START


def test_run_time_is_the_one_of_dagster() -> None:
    """The seconds come from the start and the end that Dagster keeps for the run."""
    asked: list[bytes] = []

    def docker(_argv: Sequence[str], stdin: bytes | None) -> bytes:
        asked.append(stdin or b"")
        return json.dumps({"data": {"runOrError": {"startTime": 1000.5, "endTime": 1067.75}}}).encode()

    assert run_seconds(docker, RUN_ID) == 67.25
    assert RUN_ID.encode() in asked[0]


def test_panel_query_starts_at_the_run() -> None:
    """Prometheus gets the query of the panel, from the launch of the run until now."""
    calls: list[Sequence[str]] = []

    def docker(argv: Sequence[str], _stdin: bytes | None) -> bytes:
        calls.append(argv)
        return b"[]"

    assert panel_answer(docker, PANELS[1], 1_800_000_000) == "[]"
    [argv] = calls
    assert argv[:5] == ["exec", "srdp-prometheus", "promtool", "query", "range"]
    assert argv[argv.index("--start") + 1] == "1800000000"
    assert argv[-1] == PANELS[1].query


def test_failed_recording_leaves_no_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An error while filming gives exit code 1 and removes the output folder."""
    made: list[Path] = []

    def fail(_session: object, _domain: object, output_dir: Path, _meta: object) -> Path:
        (output_dir / "scenes").mkdir()
        made.append(output_dir)
        raise StackError

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    monkeypatch.setenv("SRDP_DOMAIN", "example.test")
    monkeypatch.setenv("SRDP_PROJECT_ID", "1")
    monkeypatch.setenv("SRDP_OUTPUT_ROOT", str(tmp_path / "opname"))
    monkeypatch.setattr(record_full, "exit_on_stop_signals", lambda: None)
    monkeypatch.setattr(record_full, "check_tools", lambda: None)
    monkeypatch.setattr(record_full, "run_tool", lambda *_: b"abc1234\n")
    monkeypatch.setattr(record_full, "signed_in", create_autospec(record_full.signed_in))
    monkeypatch.setattr(record_full, "film_chain", fail)

    assert record_full.main() == 1

    assert len(made) == 1
    assert not made[0].exists()


class FakeSchedule:
    """GraphQL fake of an idle code location with one running chain schedule."""

    def __init__(self) -> None:
        """Start with the schedule on."""
        self.running = True

    def __call__(self, document: str, _variables: Mapping[str, object]) -> Mapping[str, object]:
        """Stop or reset the schedule, and answer without any run."""
        if document == SCHEDULE_ID:
            return {"scheduleOrError": {"__typename": "Schedule", "scheduleState": {"id": "s"}}}
        if document == STOP_SCHEDULE:
            self.running = False
            return {"stopRunningSchedule": {"__typename": "ScheduleStateResult"}}
        if document == RESET_SCHEDULE:
            self.running = True
            return {"resetSchedule": {"__typename": "ScheduleStateResult"}}
        assert document in {ACTIVE_RUNS, LOCATION_RUNS}
        return {"runsOrError": {"__typename": "Runs", "results": []}}


def test_failed_scene_restores_the_schedule(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: list[str]) -> None:
    """The schedule is off while the scenes are filmed, and on again after a scene fails."""
    schedule = FakeSchedule()
    running_while_filming: list[bool] = []

    def fail(*_args: object) -> list[FilmSegment]:
        running_while_filming.append(schedule.running)
        msg = "secret found"
        raise SecretLeakError(msg)

    monkeypatch.setattr(record_full, "save_label", lambda *_: None)
    monkeypatch.setattr(record_full, "docker_runner", lambda: FakeJust(log))
    monkeypatch.setattr(record_full, "command_runner", lambda *_: FakeJust(log))
    monkeypatch.setattr(record_full, "docker_graphql", lambda _docker: schedule)
    monkeypatch.setattr(record_full, "SystemClock", lambda: FakeClock(log))
    monkeypatch.setattr(record_full, "prepare_delivery", lambda *_: "2027-01-14T12:00:00Z")
    monkeypatch.setattr(record_full, "open_cameras", lambda *_: create_autospec(Cameras, instance=True))
    monkeypatch.setattr(record_full, "film_scenes", fail)
    session = Session(
        browser=create_autospec(Browser, instance=True),
        context=create_autospec(BrowserContext, instance=True),
        guard=SecretGuard({}),
        http=Mock(),
        token=SecretStr("token"),
    )
    meta = RecordingMeta(environment="test", commit="abc1234", recorded_on=date(2027, 1, 14))

    with pytest.raises(SecretLeakError):
        film_chain(session, "example.test", tmp_path, meta)

    assert running_while_filming == [False]
    assert schedule.running
