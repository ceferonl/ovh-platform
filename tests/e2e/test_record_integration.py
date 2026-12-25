"""Offline tests for the stages of video 7 in `e2e/record_integration.py`."""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from film import FilmSegment
from integration_plan import INTEGRATION_STAGES
from platform_plan import PlatformCheckError, PlatformScene
from playwright.sync_api import Browser
from record_integration import IntegrationFilm, integration_video
from record_platform import Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import PreparedStage, Studio

META = RecordingMeta(environment="OVHcloud, omgeving dev", commit="abc1234", recorded_on=date(2027, 1, 15))
READY = {"conditions": [{"type": "Ready", "status": "True"}]}
ANSWERS = {
    "kustomization": {"status": {**READY, "lastAppliedRevision": f"main@sha1:{'ab' * 20}"}},
    "helmreleases": {
        "items": [
            {"metadata": {"name": name}, "status": {**READY, "history": [{"chartVersion": "1.2.3"}]}}
            for name in ("gravitee", "integration")
        ]
    },
    "deployments": {
        "items": [
            {"metadata": {"name": name}, "status": {"readyReplicas": 1}}
            for name in ("kafka-connect", "uc3", "camel-soap", "gravitee-apim-gateway")
        ]
    },
}
NAMESPACES = {"kustomization": "flux-system", "helmreleases": "integration", "deployments": "integration"}
LOGS = {
    "padd-uc3-check": "UC3 delivered hr-1.csv with 12 lines\n",
    "padd-soap-send": "new message on srdp.hr.contract.changed with timestamp 1800000007500 ms,"
    " the send started at 1800000000000 ms\n",
}


class FakeClock:
    """A clock on which every recipe takes 480 seconds."""

    def __init__(self) -> None:
        """Start at zero."""
        self.elapsed = 0.0

    def sleep(self, seconds: float) -> None:
        """Move the time."""
        self.elapsed += seconds

    def monotonic(self) -> float:
        """Return the seconds since the start."""
        return self.elapsed


@pytest.fixture
def scenes(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[PlatformScene, str]]:
    """Replace the camera by the scenes that were filmed, with what they showed."""
    filmed: dict[str, tuple[PlatformScene, str]] = {}

    def page(_stage: Stage, scene: PlatformScene, document: str) -> list[FilmSegment]:
        filmed[scene.key] = scene, document
        return [FilmSegment(path=Path(scene.key), seconds=1, texts=scene.texts, check="page")]

    def terminal(_stage: Stage, scene: PlatformScene, shown: tuple[str, str], check: str) -> list[FilmSegment]:
        filmed[scene.key] = scene, "\n".join(shown)
        return [FilmSegment(path=Path(scene.key), seconds=1, texts=scene.texts, check=check)]

    monkeypatch.setattr("record_integration.film_page", page)
    monkeypatch.setattr("record_integration.film_terminal", terminal)
    monkeypatch.setattr("record_integration.open_stage", lambda _studio, _context: create_autospec(Stage))
    return filmed


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    started = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, META, started)


def _film(logs: dict[str, str]) -> IntegrationFilm:
    clock = FakeClock()

    def command(argv: Sequence[str]) -> str:
        assert "--kubeconfig=/k/config" in argv
        word = next(word for word in ANSWERS if word in argv)
        assert f"--namespace={NAMESPACES[word]}" in argv
        return json.dumps(ANSWERS[word])

    def recipe(argv: Sequence[str]) -> str:
        clock.sleep(480)
        return logs[argv[1]]

    return IntegrationFilm(Path("/k/config"), command, recipe, clock)


def test_rollout_films_releases_and_programs(scenes: dict[str, tuple[PlatformScene, str]], studio: Studio) -> None:
    _film(LOGS).rollout(studio)

    assert list(scenes) == ["title", "releases", "workloads"]
    assert "main abababa" in scenes["releases"][1]
    assert "kafka-connect" in scenes["workloads"][1]


def test_uc3_films_the_file_and_the_wait(scenes: dict[str, tuple[PlatformScene, str]], studio: Studio) -> None:
    _film(LOGS).uc3()(studio)

    scene, shown = scenes["uc3"]
    assert "hr-1.csv" in shown
    assert scene.texts[-1] == "Hier is ongeveer 8 minuten geknipt."


def test_soap_films_the_event_and_the_end(scenes: dict[str, tuple[PlatformScene, str]], studio: Studio) -> None:
    _film(LOGS).soap()(studio)

    assert list(scenes) == ["soap", "closing"]
    assert "08:00:07 UTC" in scenes["soap"][1]


def test_recipe_without_a_result_films_nothing(scenes: dict[str, tuple[PlatformScene, str]]) -> None:
    with pytest.raises(PlatformCheckError):
        _film({"padd-uc3-check": ""}).uc3()

    assert not scenes


@pytest.fixture
def platform_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Give a folder with a made-up secrets file."""
    monkeypatch.setenv("SRDP_PLATFORM_DIR", str(tmp_path))
    (tmp_path / "ovhcloud-dev.secrets").write_text("KEY=known-value\n", encoding="utf-8")
    return tmp_path


@pytest.mark.usefixtures("platform_dir")
def test_video_has_its_stages_and_secrets() -> None:
    """The stages that wait for the platform do so before the browser starts."""
    video = integration_video()

    assert video.name == "video-7-integratielaag"
    assert tuple(video.stages) == INTEGRATION_STAGES
    assert [isinstance(stage, PreparedStage) for stage in video.stages.values()] == [False, True, True]
    assert video.known == {"KEY": "known-value"}


@pytest.mark.usefixtures("platform_dir")
def test_uc3_may_wait_for_two_chain_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The recipe itself waits at most 20 minutes, and the recorder must not stop it earlier."""
    limits: list[float] = []

    def run_tool(_argv: Sequence[str], timeout_seconds: float) -> bytes:
        limits.append(timeout_seconds)
        return LOGS["padd-uc3-check"].encode()

    monkeypatch.setattr("stage_recorder.run_tool", run_tool)
    stage = integration_video().stages["uc3"]
    assert isinstance(stage, PreparedStage)

    stage.prepare()

    assert limits[0] > 20 * 60
