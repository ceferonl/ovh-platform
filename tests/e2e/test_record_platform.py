"""Offline tests for the settings, the segments and the cleanup in `e2e/record_platform.py`."""

from datetime import date
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from film import FilmSegment, finish_film
from film_screen import FilmScreen
from platform_plan import PLATFORM_SCENES, PlatformScene
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from record_platform import (
    PlatformSettings,
    SceneFailedError,
    Stage,
    finish_recording,
    main,
    masked_playwright,
    record,
    removed_on_error,
    shoot,
)
from recording_plan import RecordingMeta
from secret_guard import SecretGuard, SecretLeakError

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
        ("SRDP_RECORD_ENV", "stage"),
        ("SRDP_RECORD_ENV", "prod"),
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


def test_failed_filming_leaves_no_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An error while filming removes the output folder that `record` made."""
    made: list[Path] = []

    def fail(_settings: object, _scenes: object, _meta: object, output_dir: Path) -> Path:
        (output_dir / "scenes").mkdir()
        made.append(output_dir)
        raise SceneFailedError

    monkeypatch.setattr("record_platform.check_tools", lambda: None)
    monkeypatch.setattr("record_platform.run_tool", lambda *_: b"abc1234\n")
    monkeypatch.setattr("record_platform.film_scenes", fail)
    for key, good in {**GOOD_ENV, "SRDP_OUTPUT_ROOT": str(tmp_path)}.items():
        monkeypatch.setenv(key, good)

    with pytest.raises(SceneFailedError):
        record(PlatformSettings(), PLATFORM_SCENES)

    assert [folder.parent for folder in made] == [tmp_path]
    assert list(tmp_path.iterdir()) == []


def test_kept_folder_is_named(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    """A folder that cannot be removed gives a warning with its path."""
    monkeypatch.setattr("record_platform.shutil.rmtree", lambda *_, **__: None)

    with pytest.raises(KeyboardInterrupt), removed_on_error(tmp_path):
        raise KeyboardInterrupt

    assert [(r.levelname, str(tmp_path) in r.getMessage()) for r in caplog.records] == [("WARNING", True)]


def test_main_hides_playwright_text(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """The log names the type of a Playwright error and not its text."""

    def fail(*_: object) -> Path:
        raise PlaywrightError("cookie: geheim")  # noqa: EM101

    monkeypatch.setattr("record_platform.exit_on_stop_signals", lambda: None)
    monkeypatch.setattr("record_platform.record", fail)
    for key, good in GOOD_ENV.items():
        monkeypatch.setenv(key, good)

    assert main() == 1

    assert "The recording failed with Error" in caplog.text
    assert "geheim" not in caplog.text


@pytest.mark.parametrize(
    ("line", "refused"), [("Scene hub is filmed.", False), ("Ingelogd als iemand@example.org", True)]
)
def test_log_is_checked_at_the_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, line: str, *, refused: bool
) -> None:
    """A log with an email address stops the recording after the video is finished."""
    (tmp_path / "scenes").mkdir()
    (tmp_path / "record.log").write_text(line, encoding="utf-8")
    video = tmp_path / "video.webm"
    finish = create_autospec(finish_film, return_value=video)
    monkeypatch.setattr("record_platform.finish_film", finish)
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))

    if refused:
        with pytest.raises(SecretLeakError, match=r"email in record\.log"):
            finish_recording(tmp_path, [], meta, SecretGuard({}))
    else:
        assert finish_recording(tmp_path, [], meta, SecretGuard({})) == video
        assert finish.call_args.args[2].label == tmp_path / "scenes" / "label.png"
        assert not (tmp_path / "scenes").exists()
