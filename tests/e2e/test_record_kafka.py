"""Offline tests for the settings and the stages of both Kafka videos in `e2e/record_kafka.py`."""

import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from unittest.mock import create_autospec

import pytest
from film import FilmSegment
from kafka_plan import MANAGED_STAGES, STRIMZI_STAGES
from platform_plan import PlatformCheckError, PlatformScene
from playwright.sync_api import Browser
from recipe_log import RecipeRunError
from record import SystemClock
from record_kafka import KafkaSettings, ManagedFilm, Spike, StrimziFilm, main, managed_video, strimzi_video
from record_platform import Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import PreparedStage, StagedVideo, Studio

REPO_ROOT = Path(__file__).resolve().parents[2]
META = RecordingMeta(environment="OVHcloud, regio RBX", commit="abc1234", recorded_on=date(2027, 1, 15))
RECORDING = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
CHANGE = RECORDING + timedelta(minutes=30)
PROJECT = "0123456789abcdef0123456789abcdef"
KAFKA_ID = "11111111-2222-3333-4444-555555555555"
KNOWN = {"TF_VAR_service_name": PROJECT, "KAFKA_SPIKE_KAFKA_ID": KAFKA_ID}
SERVICE_PATH = f"/cloud/project/{PROJECT}/database/kafka/{KAFKA_ID}"
NODES = [f"{number}1111111-2222-3333-4444-555555555555" for number in range(3)]
APPLY, SETTLE, FAULT = "kafka-spike-apply", "kafka-spike-settle", "kafka-profile-spike-fault"
APPLY_LOG = (
    'OK\n  ~ resource "ovh_cloud_project_database" "kafka" {\n'
    f'        id = "{KAFKA_ID}"\n      ~ version = "4.2" -> "4.3"\n    }}\ntotal: EUR 1.11\n'
)
FAULT_LOGS = {
    "broker": "2027-01-15T08:30:00Z delete pod srdp-kafka-brokers-0\n"
    "2027-01-15T08:30:36Z pod srdp-kafka-brokers-0 Ready after 36 s\n",
    "node": "2027-01-15T08:30:00Z hard reboot of node pool-a with broker pod srdp-kafka-brokers-0\n"
    "2027-01-15T08:31:15Z pod srdp-kafka-brokers-0 Ready after 75 s\n",
}
PROBE_LOG = 'probe: {"sent":1204,"received":1204,"unique":1204,"duplicates":0,"lost":0,"failed":0}\n'
COUNTS = "verstuurd   1204\nontvangen   1204\ndubbel      0\nverloren    0"
READY_TABLE = "BROKER   STATUS   VERSION\n{0}        Ready    4.2\n{1}        Ready    4.2\n{2}        Ready    4.2"


class Filmed(NamedTuple):
    """What a test sees of one scene."""

    key: str
    texts: tuple[str, ...]
    shown: str


class FakeClock:
    """Moves on only when something sleeps, and then does the actions that are due."""

    def __init__(self, start: datetime = CHANGE) -> None:
        """Start at this moment without actions."""
        self._start = start
        self.elapsed = 0.0
        self.actions: dict[float, Callable[[], None]] = {}

    def sleep(self, seconds: float) -> None:
        """Move the time and do the actions that are due."""
        self.elapsed += seconds
        for moment in [moment for moment in self.actions if moment <= self.elapsed]:
            self.actions.pop(moment)()

    def monotonic(self) -> float:
        """Return the seconds since the start."""
        return self.elapsed

    def now(self) -> datetime:
        """Return the moment."""
        return self._start + timedelta(seconds=self.elapsed)


class FakePrograms:
    """Answers per word in the call. A list gives one answer per call, and its last answer stays."""

    def __init__(self, answers: Mapping[str, str | list[str]]) -> None:
        """Store the answers."""
        self._answers = {word: [answer] if isinstance(answer, str) else answer for word, answer in answers.items()}
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str:
        """List the call, and fail like a program for the answer `error`."""
        self.calls.append(list(argv))
        answers = next(answers for word, answers in self._answers.items() if word in argv)
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if answer == "error":
            msg = f"{argv[0]} failed with exit code 1"
            raise RuntimeError(msg)
        return answer


@pytest.fixture
def filmed(monkeypatch: pytest.MonkeyPatch) -> list[Filmed]:
    """Replace the camera by a list of the scenes."""
    scenes: list[Filmed] = []

    def page(_stage: Stage, scene: PlatformScene, document: str) -> list[FilmSegment]:
        heading = re.search(r"<h1>(.*)</h1>", document)
        assert heading is not None
        scenes.append(Filmed(scene.key, scene.texts, heading[1]))
        return [FilmSegment(path=Path(scene.key), seconds=1, texts=scene.texts, check="page")]

    def terminal(_stage: Stage, scene: PlatformScene, shown: tuple[str, str], check: str) -> list[FilmSegment]:
        scenes.append(Filmed(scene.key, scene.texts, "\n".join(shown)))
        return [FilmSegment(path=Path(scene.key), seconds=1, texts=scene.texts, check=check)]

    monkeypatch.setattr("record_kafka.film_page", page)
    monkeypatch.setattr("record_kafka.film_terminal", terminal)
    monkeypatch.setattr("record_kafka.open_stage", lambda _studio, _context: create_autospec(Stage, instance=True))
    return scenes


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, META, RECORDING)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _managed(logs: Path, programs: FakePrograms) -> ManagedFilm:
    return ManagedFilm(Spike(logs, programs, FakeClock()), programs, KNOWN)


def _strimzi(logs: Path, programs: FakePrograms, clock: FakeClock | None = None) -> StrimziFilm:
    clock = clock or FakeClock()
    return StrimziFilm(Spike(logs, programs, clock), programs, clock, Path("/k/config"))


def _write_recipe(
    logs: Path, recipe: str, log: str, start: datetime = CHANGE, length: timedelta = timedelta(minutes=24)
) -> None:
    end = start + length
    files = {"log": log, "start": f"{start.timestamp():.0f}", "end": f"{end.timestamp():.0f}", "rc": "0"}
    for suffix, text in files.items():
        (logs / f"{recipe}.{suffix}").write_text(text, encoding="utf-8")


APPLY_LENGTH = timedelta(seconds=41)


def _write_upgrade(logs: Path, start: datetime = CHANGE, settled: str = "settled on 4.3\n") -> None:
    """Write an apply of 41 s, and a wait that ends 24 minutes after the start of the apply."""
    _write_recipe(logs, APPLY, APPLY_LOG, start, APPLY_LENGTH)
    _write_recipe(logs, SETTLE, settled, start + APPLY_LENGTH, timedelta(minutes=24) - APPLY_LENGTH)


def _write_run(logs: Path, target: str, log: str, moments: tuple[datetime, datetime]) -> None:
    started, written = moments
    path = logs / f"run-{target}-{started:%Y%m%d%H%M%S}.log"
    path.write_text(log, encoding="utf-8")
    os.utime(path, (written.timestamp(), written.timestamp()))


def _api(version: str = "4.2", status: str = "READY") -> FakePrograms:
    answers: dict[str, str | list[str]] = {
        SERVICE_PATH: json.dumps({"id": KAFKA_ID, "status": status, "version": version}),
        f"{SERVICE_PATH}/node": json.dumps(NODES),
    }
    return FakePrograms(answers | {f"{SERVICE_PATH}/node/{node}": '{"status": "READY"}' for node in NODES})


def _pods(*down: int, gone: tuple[int, ...] = ()) -> str:
    items = [
        {
            "metadata": {"name": f"srdp-kafka-brokers-{number}"},
            "status": {"conditions": [{"type": "Ready", "status": "False" if number in down else "True"}]},
        }
        for number in range(3)
        if number not in gone
    ]
    return json.dumps({"items": items})


KAFKA = json.dumps({"status": {"kafkaVersion": "4.2"}})


def test_managed_cluster_is_read_from_the_api(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The title and the table of the three brokers show, and the calls only read."""
    programs = _api()

    segments = _managed(tmp_path, programs).cluster(studio)

    assert [call[:3] for call in programs.calls] == [["just", "_kafka-spike-api", "GET"]] * 5
    assert [scene.key for scene in filmed] == ["title", "cluster"] == [str(segment.path) for segment in segments]
    assert filmed[1].shown.endswith(READY_TABLE.format(1, 2, 3))
    assert KAFKA_ID not in filmed[1].shown


def test_missing_kafka_id_is_named(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """Without the files of kafka-spike-apply there is no service to show."""
    programs = _api()

    with pytest.raises(ValueError, match="KAFKA_SPIKE_KAFKA_ID"):
        ManagedFilm(Spike(tmp_path, programs, FakeClock()), programs, {"TF_VAR_service_name": PROJECT}).cluster(studio)

    assert filmed == []


def _local_log(unit: str) -> str:
    event = json.dumps({"payload": {"before": None, "after": {"id": 2, "unit": unit}, "op": "u"}})
    return f"OK cost\ntotal: EUR 1.11\nOK source update\nUPDATE 1\nOK cdc read\nnoise\n{event}\nOK python event\n"


def test_change_shows_source_and_message(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """Both pages show the unit of the same run, and nothing of the other steps."""
    _write_run(tmp_path, "local", _local_log("HR-20270115083000"), (CHANGE, CHANGE))

    _managed(tmp_path, FakePrograms({})).change(studio)

    source, event = filmed
    assert (source.key, event.key) == ("change_source", "change_event")
    assert "SET unit = 'HR-20270115083000' WHERE id = 2" in source.shown
    assert source.shown.endswith("\nUPDATE 1")
    assert event.shown.splitlines()[-1].split() == ["afdeling", "HR-20270115083000"]
    assert "EUR" not in source.shown + event.shown


def test_old_change_is_not_filmed(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    old = RECORDING - timedelta(days=1)
    _write_run(tmp_path, "local", _local_log(f"HR-{old:%Y%m%d%H%M%S}"), (old, old))

    with pytest.raises(RecipeRunError, match="before this recording"):
        _managed(tmp_path, FakePrograms({})).change(studio)

    assert filmed == []


def test_flow_reads_the_counter_twice(tmp_path: Path, filmed: list[Filmed], studio: Studio, clock: FakeClock) -> None:
    """At least three seconds pass between both values, and the page names the real time."""
    programs = FakePrograms({"_kafka-spike-probe-seq": ["118\n", "122\n"]})

    Spike(tmp_path, programs, clock).flow(studio)

    assert programs.calls == [["just", "_kafka-spike-probe-seq"]] * 2
    assert clock.elapsed >= 3
    [scene] = filmed
    assert scene.key == "flow"
    assert scene.shown.endswith(f"eerste meting   118\ntweede meting   122   {clock.elapsed:.0f} seconden later")


@pytest.mark.parametrize("answers", [["118", "118"], ["", "1"]], ids=["flat", "empty"])
def test_flow_needs_a_running_probe(
    tmp_path: Path, filmed: list[Filmed], studio: Studio, clock: FakeClock, answers: list[str]
) -> None:
    with pytest.raises(PlatformCheckError, match="counter"):
        Spike(tmp_path, FakePrograms({"_kafka-spike-probe-seq": answers}), clock).flow(studio)

    assert filmed == []


def test_upgrade_shows_both_versions(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The versions come from the log and the API, and the cut names the real duration."""
    _write_upgrade(tmp_path)

    _managed(tmp_path, _api("4.3")).upgrade(studio)

    old, new = filmed
    assert old.shown.splitlines() == ["just kafka-spike-apply kafka_version=4.3", 'version = "4.2" -> "4.3"']
    assert old.texts[0].endswith("van versie 4.2 naar versie 4.3.")
    assert old.texts[-1] == "Hier is ongeveer 24 minuten geknipt."
    assert new.shown.endswith(READY_TABLE.format(1, 2, 3).replace("4.2", "4.3"))
    assert "versie 4.3" in new.texts[0]


@pytest.mark.parametrize(
    ("start", "version"),
    [(CHANGE, "4.2"), (RECORDING - timedelta(hours=1), "4.3")],
    ids=["other-version", "old-log"],
)
def test_other_upgrade_is_not_filmed(
    tmp_path: Path,
    filmed: list[Filmed],
    studio: Studio,
    start: datetime,
    version: str,
) -> None:
    """The service must run the version of the log, and the log must be of this recording."""
    _write_upgrade(tmp_path, start)

    with pytest.raises((PlatformCheckError, RecipeRunError), match=r"runs version 4\.2|before this recording"):
        _managed(tmp_path, _api(version)).upgrade(studio)

    assert filmed == []


@pytest.mark.parametrize("settled", ["still waiting\n", "settled on 4.2\n"], ids=["not-settled", "other-version"])
def test_unsettled_upgrade_is_not_filmed(tmp_path: Path, filmed: list[Filmed], studio: Studio, settled: str) -> None:
    """The API can report the new version while every broker still runs the old one."""
    _write_upgrade(tmp_path, settled=settled)

    with pytest.raises(PlatformCheckError, match="kafka-spike-settle"):
        _managed(tmp_path, _api("4.3")).upgrade(studio)

    assert filmed == []


def test_settle_before_the_apply_is_refused(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """A wait that started before the end of the apply belongs to another upgrade."""
    _write_upgrade(tmp_path)
    _write_recipe(tmp_path, SETTLE, "settled on 4.3\n", CHANGE)

    with pytest.raises(PlatformCheckError, match="kafka-spike-settle"):
        _managed(tmp_path, _api("4.3")).upgrade(studio)

    assert filmed == []


def _write_probe(logs: Path, stopped: datetime) -> None:
    """Write both logs of a probe that ran since a minute before the change. The stop log ends 70 s after the stop."""
    started = CHANGE - timedelta(minutes=3)
    _write_run(logs, "probe-start", "started\n", (started, CHANGE - timedelta(minutes=1)))
    log = f"producer stops at {stopped:%Y-%m-%dT%H:%M:%SZ}\nOK stop producer\n{PROBE_LOG}"
    _write_run(logs, "probe-stop", log, (started, stopped + timedelta(seconds=70)))


AFTER_CHANGE = CHANGE + timedelta(minutes=25)


def test_count_ends_the_managed_video(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The counts show with Dutch labels, and the closing page names both versions."""
    _write_upgrade(tmp_path)
    _write_probe(tmp_path, AFTER_CHANGE)

    _managed(tmp_path, FakePrograms({})).count(studio)

    count, closing = filmed
    assert (count.key, count.shown) == ("count", f"just kafka-spike-run probe-stop\n{COUNTS}")
    assert closing == ("closing", closing.texts, "Van versie 4.2 naar 4.3, zonder verloren testberichten")


def test_probe_that_stopped_early_is_refused(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The producer stopped before the end of the upgrade, and the log was complete only after it."""
    _write_upgrade(tmp_path)
    _write_probe(tmp_path, CHANGE + timedelta(minutes=23, seconds=30))

    with pytest.raises(PlatformCheckError, match="whole change"):
        _managed(tmp_path, FakePrograms({})).count(studio)

    assert filmed == []


def test_probe_that_started_late_is_refused(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The run ID is from before the upgrade, and the probe ran only after its start."""
    _write_upgrade(tmp_path)
    _write_probe(tmp_path, AFTER_CHANGE)
    late = CHANGE + timedelta(seconds=30)
    _write_run(tmp_path, "probe-start", "started\n", (CHANGE - timedelta(minutes=3), late))

    with pytest.raises(PlatformCheckError, match="whole change"):
        _managed(tmp_path, FakePrograms({})).count(studio)

    assert filmed == []


def test_probe_without_start_log_is_refused(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    _write_upgrade(tmp_path)
    _write_probe(tmp_path, AFTER_CHANGE)
    next(tmp_path.glob("run-probe-start-*.log")).unlink()

    with pytest.raises(RecipeRunError, match="run-probe-start"):
        _managed(tmp_path, FakePrograms({})).count(studio)

    assert filmed == []


def test_strimzi_cluster_is_read_with_kubectl(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    programs = FakePrograms({"pods": _pods(), "kafka": KAFKA})

    _strimzi(tmp_path, programs).cluster(studio)

    for call in programs.calls:
        assert call[:2] == ["kubectl", "--kubeconfig=/k/config"]
        assert "get" in call
    assert [scene.key for scene in filmed] == ["title", "cluster"]
    assert filmed[1].shown.endswith(READY_TABLE.format(0, 1, 2))


@pytest.mark.parametrize("film", ["managed", "strimzi"])
def test_unready_cluster_is_not_filmed(tmp_path: Path, filmed: list[Filmed], studio: Studio, film: str) -> None:
    if film == "managed":
        stage = _managed(tmp_path, _api(status="UPDATING")).cluster
    else:
        stage = _strimzi(tmp_path, FakePrograms({"pods": _pods(1), "kafka": KAFKA})).cluster

    with pytest.raises(PlatformCheckError):
        stage(studio)

    assert filmed == []


@pytest.mark.parametrize("kind", ["broker", "node"])
@pytest.mark.parametrize("down", [_pods(0), _pods(gone=(0,))], ids=["not-ready", "gone"])
def test_fault_keeps_the_table_of_the_outage(
    filmed: list[Filmed], studio: Studio, clock: FakeClock, kind: str, down: str
) -> None:
    """The look starts at once, passes a failed call, and films after the end of the recipe."""
    clock.actions[60.0] = lambda: _write_recipe(studio.folder, FAULT, FAULT_LOGS[kind])
    programs = FakePrograms({"pods": [_pods(), "error", down, _pods()], "kafka": KAFKA})

    film = _strimzi(studio.folder, programs, clock).fault(kind)

    assert "pods" in programs.calls[0]
    assert clock.elapsed >= 60
    assert filmed == []
    film(studio)
    outage, back = filmed
    seconds = {"broker": 36, "node": 75}[kind]
    assert (outage.key, back.key) == (f"{kind}_down", f"{kind}_back")
    rows = [line.split(maxsplit=1) for line in outage.shown.splitlines()[-3:]]
    assert rows == [["0", "Not ready   4.2"], ["1", "Ready       4.2"], ["2", "Ready       4.2"]]
    assert "broker 0 niet klaar" in outage.texts[-1]
    assert back.shown == f"just kafka-profile-spike-fault {kind}\npod srdp-kafka-brokers-0 Ready after {seconds} s"
    assert back.texts[-1].startswith(f"Na {seconds} seconden was broker 0 ")


@pytest.mark.parametrize("answer", [_pods(), "error"], ids=["ready", "no-answer"])
def test_fault_without_outage_is_refused(tmp_path: Path, clock: FakeClock, answer: str) -> None:
    """The recipe ends before a broker was seen as not ready. A failing kubectl is the cause of the error."""
    clock.actions[40.0] = lambda: _write_recipe(tmp_path, FAULT, FAULT_LOGS["broker"])

    with pytest.raises(PlatformCheckError, match="before a broker was seen as not ready") as caught:
        _strimzi(tmp_path, FakePrograms({"pods": answer, "kafka": KAFKA}), clock).fault("broker")

    assert isinstance(caught.value.__cause__, RuntimeError) == (answer == "error")


def test_outage_after_the_recipe_is_refused(tmp_path: Path) -> None:
    """A broker that is not ready after the end of the recipe has another cause."""
    _write_recipe(tmp_path, FAULT, FAULT_LOGS["broker"])

    with pytest.raises(PlatformCheckError, match="before a broker was seen as not ready"):
        _strimzi(tmp_path, FakePrograms({"pods": _pods(0), "kafka": KAFKA})).fault("broker")


def test_outage_before_the_fault_is_refused(tmp_path: Path) -> None:
    """A broker that was down before the first line of the log has another cause."""
    clock = FakeClock(CHANGE - timedelta(seconds=5))
    clock.actions[60.0] = lambda: _write_recipe(tmp_path, FAULT, FAULT_LOGS["broker"])

    with pytest.raises(PlatformCheckError, match="not seen as down during the fault"):
        _strimzi(tmp_path, FakePrograms({"pods": _pods(0), "kafka": KAFKA}), clock).fault("broker")


@pytest.mark.parametrize("pods", [_pods(), _pods(0)], ids=["no-outage", "no-end"])
def test_fault_waits_twenty_minutes(tmp_path: Path, clock: FakeClock, pods: str) -> None:
    """A recipe that never ends does not hold the stage for ever."""
    with pytest.raises(PlatformCheckError, match="20 minutes"):
        _strimzi(tmp_path, FakePrograms({"pods": pods, "kafka": KAFKA}), clock).fault("broker")

    assert 20 * 60 <= clock.elapsed < 21 * 60


@pytest.mark.parametrize(
    ("kind", "pods", "match"),
    [("node", _pods(0), "no complete node fault"), ("broker", _pods(1), "not seen as down")],
    ids=["other-kind", "other-broker"],
)
def test_fault_must_match_the_outage(tmp_path: Path, clock: FakeClock, kind: str, pods: str, match: str) -> None:
    """The log is of the kind of the stage and of the broker in the table."""
    clock.actions[60.0] = lambda: _write_recipe(tmp_path, FAULT, FAULT_LOGS["broker"])

    with pytest.raises(PlatformCheckError, match=match):
        _strimzi(tmp_path, FakePrograms({"pods": [_pods(), _pods(), pods], "kafka": KAFKA}), clock).fault(kind)


def test_old_fault_is_not_filmed(filmed: list[Filmed], studio: Studio, clock: FakeClock) -> None:
    """The recipe started before the recording."""
    clock.actions[60.0] = lambda: _write_recipe(studio.folder, FAULT, FAULT_LOGS["broker"])
    programs = FakePrograms({"pods": [_pods(), _pods(), _pods(0)], "kafka": KAFKA})
    film = _strimzi(studio.folder, programs, clock).fault("broker")

    with pytest.raises(RecipeRunError, match="before this recording"):
        film(studio._replace(started_at=CHANGE + timedelta(seconds=1)))

    assert filmed == []


@pytest.mark.parametrize(("kind", "keys"), [("broker", ["broker_count"]), ("node", ["node_count", "closing"])])
def test_fault_count_closes_after_the_node(
    tmp_path: Path, filmed: list[Filmed], studio: Studio, kind: str, keys: list[str]
) -> None:
    """Each fault has its own counts, and only the last one films the closing page."""
    _write_recipe(tmp_path, FAULT, FAULT_LOGS[kind])
    _write_probe(tmp_path, AFTER_CHANGE)

    _strimzi(tmp_path, FakePrograms({})).count(kind, studio)

    assert [scene.key for scene in filmed] == keys
    assert filmed[0].shown.endswith(COUNTS)


def test_count_needs_its_own_fault(tmp_path: Path, filmed: list[Filmed], studio: Studio) -> None:
    """The counts of the broker fault do not pass for the counts of the node fault."""
    _write_recipe(tmp_path, FAULT, FAULT_LOGS["broker"])
    _write_probe(tmp_path, AFTER_CHANGE)

    with pytest.raises(PlatformCheckError, match="no complete node fault"):
        _strimzi(tmp_path, FakePrograms({})).count("node", studio)

    assert filmed == []


def test_real_clock_gives_the_moment_in_utc() -> None:
    """The moments of the recipes are in UTC too."""
    before = datetime.now(tz=UTC)

    assert before <= SystemClock().now() <= datetime.now(tz=UTC)


@pytest.fixture
def platform_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give a fake home with the files of the spike recipes."""
    folder = tmp_path / ".config/platform"
    (folder / "kafka-spike").mkdir(parents=True)
    (folder / "kafka-profile-spike").mkdir()
    (folder / "ovhcloud-kafka-spike.secrets").write_text(f"TF_VAR_service_name={PROJECT}\nKAFKA_SPIKE_CLIENT_ID=abc\n")
    (folder / "kafka-spike/spike.env").write_text(f"KAFKA_SPIKE_KAFKA_ID='{KAFKA_ID}'\n")
    (folder / "kafka-profile-spike/region").write_text("GRA11\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("SRDP_PLATFORM_DIR", "SRDP_KAFKA_REGION", "SRDP_OUTPUT_ROOT"):
        monkeypatch.delenv(name, raising=False)
    return folder


@pytest.mark.parametrize(
    ("make_video", "name", "stages", "environment"),
    [
        (managed_video, "video-5-managed-kafka", MANAGED_STAGES, "OVHcloud, regio RBX"),
        (strimzi_video, "video-6-strimzi-uitval", STRIMZI_STAGES, "OVHcloud, regio GRA11"),
    ],
    ids=["managed", "strimzi"],
)
def test_video_hides_every_value(
    platform_dir: Path, make_video: Callable[[], StagedVideo], name: str, stages: tuple[str, ...], environment: str
) -> None:
    """Every value of both files is known, and the stages have the fixed order."""
    video = make_video()

    assert (video.name, tuple(video.stages), video.environment) == (name, stages, environment)
    assert video.known == {**KNOWN, "KAFKA_SPIKE_CLIENT_ID": "abc"}
    prepared = [stage for stage, film in video.stages.items() if isinstance(film, PreparedStage)]
    assert prepared == [stage for stage in stages if stage in ("broker", "node")]


def test_video_can_finish_after_the_teardown(platform_dir: Path) -> None:
    """The teardown removes both folders and keeps the secrets file. The title then names no region."""
    (platform_dir / "kafka-spike/spike.env").unlink()
    (platform_dir / "kafka-profile-spike/region").unlink()

    assert strimzi_video().environment == "OVHcloud"
    assert strimzi_video().known["TF_VAR_service_name"] == PROJECT


def test_video_needs_the_secrets_file(platform_dir: Path) -> None:
    """Without the known values the guard cannot look for them."""
    (platform_dir / "ovhcloud-kafka-spike.secrets").unlink()

    with pytest.raises(FileNotFoundError, match=r"ovhcloud-kafka-spike\.secrets"):
        managed_video()


def test_region_matches_opentofu() -> None:
    """The title page names the region where OpenTofu orders the managed Kafka."""
    kafka = (REPO_ROOT / "deploy/opentofu/ovhcloud/kafka-spike/kafka.tf").read_text(encoding="utf-8")

    assert re.findall(r'region\s*=\s*"(\w+)"', kafka) == [KafkaSettings().kafka_region]


@pytest.mark.parametrize(("variant", "video"), [("managed", managed_video), ("strimzi", strimzi_video)])
def test_variant_chooses_the_video(
    monkeypatch: pytest.MonkeyPatch, variant: str, video: Callable[[], StagedVideo]
) -> None:
    """The first word chooses the video, and the rest goes to the shared recorder."""
    seen: list[tuple[Sequence[str], Callable[[], StagedVideo]]] = []
    monkeypatch.setattr("record_kafka.run_stages", lambda arguments, make: seen.append((arguments, make)) or 0)

    assert main([variant, "cluster", "retake"]) == 0

    assert seen == [(["cluster", "retake"], video)]


def test_unknown_variant_is_refused() -> None:
    with pytest.raises(SystemExit) as caught:
        main(["redpanda", "cluster"])

    assert caught.value.code == 2
