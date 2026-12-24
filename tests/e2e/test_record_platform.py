"""Offline tests for the settings, the segments and the cleanup in `e2e/record_platform.py`."""

from pathlib import Path
from unittest.mock import create_autospec

import pytest
from film import FilmSegment
from film_screen import FilmScreen
from platform_plan import PLATFORM_SCENES, PlatformScene
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from record_platform import SceneFailedError, Stage, main, masked_playwright, removed_on_error, shoot

SCENE = PlatformScene(key="run", texts=("Eerst dit.", "Dan dat."))
GOOD_ENV = {
    "SRDP_RECORD_ENV": "dev",
    "SRDP_DOMAIN": "dev.example.test",
    "MESH_PROXY": "localhost:1055",
    "MESH_OPS_ADDRESS": "192.0.2.7",
}


@pytest.fixture
def stage() -> Stage:
    """Give a stage whose camera returns the segment that it was asked for."""
    camera = create_autospec(FilmScreen, instance=True)
    camera.film.side_effect = lambda name, texts, check: FilmSegment(
        path=Path(f"{name}.webm"), seconds=1, texts=texts, check=check
    )
    page = create_autospec(Page, instance=True)
    page.url = "https://auth.example.test/login?code=geheim"
    return Stage(page, camera)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MESH_PROXY", None),
        ("MESH_PROXY", "zonder-poort"),
        ("MESH_OPS_ADDRESS", None),
        ("MESH_OPS_ADDRESS", ""),
        ("SRDP_RECORD_ENV", "beelink"),
    ],
)
def test_bad_setting_stops_before_filming(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, name: str, value: str | None
) -> None:
    """A missing or unusable setting gives exit code 1 and its name in the log."""
    monkeypatch.setattr("record_platform.exit_on_stop_signals", lambda: None)
    monkeypatch.setattr("record_platform.record", lambda *_: pytest.fail("the recording started"))
    for key, good in GOOD_ENV.items():
        monkeypatch.setenv(key, good)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)

    assert main() == 1

    assert name.removeprefix("SRDP_").lower() in caplog.text.lower()


def test_one_shot_carries_all_texts(stage: Stage) -> None:
    segments = shoot(stage, SCENE, [lambda: None], "gezien")

    assert [segment.texts for segment in segments] == [("Eerst dit.", "Dan dat.")]


def test_each_shot_carries_one_text(stage: Stage) -> None:
    """The shots run in order, and each one gets the text at its place."""
    done: list[str] = []

    segments = shoot(stage, SCENE, [lambda: done.append("a"), lambda: done.append("b")], "gezien")

    assert done == ["a", "b"]
    assert [(str(s.path), s.texts) for s in segments] == [
        ("run-1.webm", ("Eerst dit.",)),
        ("run-2.webm", ("Dan dat.",)),
    ]


def test_playwright_error_is_masked(stage: Stage) -> None:
    """Neither the message nor the chain holds the text of the Playwright error."""
    with pytest.raises(SceneFailedError) as caught, masked_playwright(stage, "run"):
        raise PlaywrightError("cookie: geheim")  # noqa: EM101

    assert str(caught.value) == "run stopped on auth.example.test: Error"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_failed_recording_leaves_no_folder(tmp_path: Path) -> None:
    folder = tmp_path / "opname"
    (folder / "scenes").mkdir(parents=True)
    (folder / "video.webm").touch()

    with pytest.raises(KeyboardInterrupt), removed_on_error(folder):
        raise KeyboardInterrupt

    assert not folder.exists()


def test_main_films_every_scene(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The recording gets the settings of the environment and all scenes."""
    seen = []
    monkeypatch.setattr("record_platform.exit_on_stop_signals", lambda: None)
    monkeypatch.setattr("record_platform.record", lambda *args: seen.append(args) or tmp_path)
    for key, good in GOOD_ENV.items():
        monkeypatch.setenv(key, good)

    assert main() == 0

    [(settings, scenes)] = seen
    assert (settings.domain, settings.mesh_proxy, str(settings.mesh_ops_address)) == (
        "dev.example.test",
        "localhost:1055",
        "192.0.2.7",
    )
    assert scenes == PLATFORM_SCENES
