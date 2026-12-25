"""Offline tests for the files, the log and the exit codes of a recording in stages in `e2e/stage_recorder.py`."""

import logging
import stat
import sys
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from film import FilmMeta, FilmSegment
from playwright.sync_api import Browser
from playwright.sync_api import Error as PlaywrightError
from record_session import run_tool
from secret_guard import SecretGuard, SecretLeakError, read_env_file
from stage_film import StageError, find_manifest, save_manifest
from stage_recorder import (
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_stage,
    finish_video,
    run_command,
    run_stages,
)

NAME = "video-test"
DOMAIN = "10.0.0.1.nip.io"
logger = logging.getLogger(__name__)


def _film(content: str, action: Callable[[], None] = lambda: None) -> StageFilm:
    """Give a stage that writes one segment file with this content and then does the action."""

    def film(studio: Studio) -> list[FilmSegment]:
        path = studio.folder / "scene-1.webm"
        path.write_text(content, encoding="utf-8")
        action()
        return [FilmSegment(path=path, seconds=5, texts=("Tekst.",), check=content)]

    return film


def _fail() -> None:
    msg = "kapot"
    raise RuntimeError(msg)


def _video(root: Path, **stages: StageFilm | PreparedStage) -> StagedVideo:
    films = {"first": _film("first"), "second": _film("second"), **stages}
    return StagedVideo(
        name=NAME, environment="Test", limit_seconds=180, output_root=root, known={"domain": DOMAIN}, stages=films
    )


def _shown(root: Path, stage: str) -> list[str]:
    """Return the content of the segment files that the manifest names for a stage."""
    return [segment.path.read_text(encoding="utf-8") for segment in find_manifest(root, NAME).segments[stage]]


def _files(root: Path) -> dict[Path, bytes]:
    """Return every file except the log, with its content."""
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and path.name != "record.log"}


def _log(root: Path) -> str:
    return (find_manifest(root, NAME).directory / "record.log").read_text(encoding="utf-8")


def _probe(argv: Sequence[str], _timeout: float) -> bytes:
    """Answer like ffprobe: 5 seconds, half a second for a short file, and an error for a bad one."""
    path = Path(argv[-1])
    content = path.read_text(encoding="utf-8") if path.is_file() else "missing"
    if content in ("missing", "broken"):
        msg = "ffprobe failed with exit code 1"
        raise RuntimeError(msg)
    return b'{"format": {"duration": "0.5"}}' if content == "short" else b'{"format": {"duration": "5"}}'


@pytest.fixture(autouse=True)
def browser_starts(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> list[str]:
    """Replace the browser and the programs, and list the browser starts."""
    starts: list[str] = []

    @contextmanager
    def browser() -> Generator[Browser]:
        starts.append("start")
        yield create_autospec(Browser, instance=True)

    monkeypatch.setattr("stage_recorder.film_browser", browser)
    monkeypatch.setattr("stage_recorder.save_label", lambda _browser, path: path.write_text("label"))
    monkeypatch.setattr("stage_recorder.check_probe", lambda _context, _guard: None)
    monkeypatch.setattr("stage_recorder.check_tools", lambda: None)
    monkeypatch.setattr("film.run_tool", _probe)
    monkeypatch.setattr("stage_recorder.run_tool", lambda _argv, _timeout: b"abc1234\n")
    monkeypatch.setattr("stage_recorder.exit_on_stop_signals", lambda: None)
    caplog.set_level(logging.INFO)
    return starts


def test_first_stage_makes_a_private_folder(tmp_path: Path) -> None:
    """The first stage leaves a private folder with the label, its segment and the manifest."""
    film_stage(_video(tmp_path), "first", retake=False)

    manifest = find_manifest(tmp_path, NAME)
    assert stat.S_IMODE(manifest.directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((manifest.directory / "scenes").stat().st_mode) == 0o700
    assert (manifest.directory / "scenes/label.png").read_text() == "label"
    assert manifest.stages == ("first", "second")
    assert (manifest.meta.environment, manifest.meta.commit) == ("Test", "abc1234")
    assert _shown(tmp_path, "first") == ["first"]


def test_first_stage_starts_a_new_recording(tmp_path: Path) -> None:
    """An older recording of the same video stays as it is."""
    film_stage(_video(tmp_path), "first", retake=False)
    old = find_manifest(tmp_path, NAME).directory.rename(tmp_path / "20200101-000000")
    before = _files(old)

    film_stage(_video(tmp_path), "first", retake=False)

    assert _files(old) == before
    assert find_manifest(tmp_path, NAME).directory != old


def _start_again(root: Path, caplog: pytest.LogCaptureFixture) -> list[str]:
    """Move the only recording to an older folder, film the first stage again and return the warnings."""
    manifest = find_manifest(root, NAME)
    old = manifest.directory.rename(root / "20200101-000000")
    save_manifest(manifest.model_copy(update={"directory": old}))
    caplog.clear()
    film_stage(_video(root), "first", retake=False)
    assert f"A new recording starts in folder {find_manifest(root, NAME).directory.name}." in caplog.messages
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


def test_unfinished_recording_gives_a_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The warning names the older recording by its folder name only."""
    film_stage(_video(tmp_path), "first", retake=False)

    [warning] = _start_again(tmp_path, caplog)

    assert "Recording 20200101-000000 of video-test is not finished." in warning
    assert str(tmp_path) not in warning


def test_finished_recording_gives_no_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A recording with its video is done, so a new recording needs no warning."""
    film_stage(_video(tmp_path), "first", retake=False)
    (find_manifest(tmp_path, NAME).directory / f"{NAME}.webm").touch()

    assert _start_again(tmp_path, caplog) == []


def test_bad_old_manifest_stops_nothing(tmp_path: Path) -> None:
    """The first stage films when the manifest of an older recording cannot be read."""
    (tmp_path / "20200101-000000").mkdir()
    (tmp_path / "20200101-000000/manifest.json").write_text("{}")

    film_stage(_video(tmp_path), "first", retake=False)

    assert _shown(tmp_path, "first") == ["first"]


def test_later_stage_joins_the_recording(tmp_path: Path) -> None:
    """A later stage adds its segment and its log lines to the same folder."""
    film_stage(_video(tmp_path), "first", retake=False)
    film_stage(_video(tmp_path), "second", retake=False)

    assert len(list(tmp_path.iterdir())) == 1
    assert _shown(tmp_path, "first") == ["first"]
    assert _shown(tmp_path, "second") == ["second"]
    assert "Stage first is filmed." in _log(tmp_path)
    assert "Stage second is filmed." in _log(tmp_path)


def test_relative_root_gives_absolute_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later process in another folder finds the segments."""
    monkeypatch.chdir(tmp_path)

    film_stage(_video(Path("opname")), "first", retake=False)

    manifest = find_manifest(tmp_path / "opname", NAME)
    assert manifest.directory.is_absolute()
    assert manifest.segments["first"][0].path.is_absolute()


def test_failed_first_stage_leaves_nothing(tmp_path: Path) -> None:
    """A first stage that fails removes its new folder."""
    with pytest.raises(RuntimeError, match="kapot"):
        film_stage(_video(tmp_path, first=_film("first", _fail)), "first", retake=False)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("stage", "retake"), [("second", False), ("first", True)], ids=["later", "retake"])
def test_failed_stage_keeps_the_others(tmp_path: Path, stage: str, retake: bool) -> None:  # noqa: FBT001
    """A stage or a retake that fails removes only the files that it made."""
    film_stage(_video(tmp_path), "first", retake=False)
    before = _files(tmp_path)

    with pytest.raises(RuntimeError, match="kapot"):
        film_stage(_video(tmp_path, **{stage: _film("new", _fail)}), stage, retake=retake)

    assert _files(tmp_path) == before


def _remove_file(studio: Studio) -> list[FilmSegment]:
    segments = _film("second")(studio)
    segments[0].path.unlink()
    return segments


@pytest.mark.parametrize("film", [_remove_file, _film("broken"), _film("short")], ids=["missing", "broken", "short"])
def test_unusable_segment_is_not_saved(tmp_path: Path, film: StageFilm) -> None:
    """A stage is not done when a file is missing, unreadable or shorter than its subtitles."""
    film_stage(_video(tmp_path), "first", retake=False)
    before = _files(tmp_path)

    with pytest.raises(StageError, match=r"segment scene-1\.webm is not usable"):
        film_stage(_video(tmp_path, second=film), "second", retake=False)

    assert _files(tmp_path) == before
    assert "Stage second is filmed." not in _log(tmp_path)


def test_every_stage_knows_the_start(tmp_path: Path) -> None:
    """A later stage and a retake get the moment at which the recording started."""
    seen: list[datetime] = []

    def film(studio: Studio) -> list[FilmSegment]:
        seen.append(studio.started_at)
        return _film("new")(studio)

    before = datetime.now(tz=UTC).replace(microsecond=0)
    film_stage(_video(tmp_path, first=film), "first", retake=False)
    after = datetime.now(tz=UTC)
    film_stage(_video(tmp_path, second=film), "second", retake=False)
    film_stage(_video(tmp_path, first=film), "first", retake=True)

    assert before <= seen[0] <= after
    assert seen == [seen[0]] * 3


def test_filmed_stage_starts_no_browser(tmp_path: Path, browser_starts: list[str]) -> None:
    """A stage that is already filmed is refused before anything is filmed."""
    for stage in ("first", "second"):
        film_stage(_video(tmp_path), stage, retake=False)

    with pytest.raises(StageError, match="already filmed"):
        film_stage(_video(tmp_path), "second", retake=False)

    assert browser_starts == ["start", "start"]


def test_prepared_stage_looks_before_filming(tmp_path: Path, browser_starts: list[str]) -> None:
    """The preparation runs before the browser starts, logs to the recording and gives the film."""
    seen: list[list[str]] = []

    def prepare() -> StageFilm:
        seen.append(list(browser_starts))
        logger.info("Broker 0 is down.")
        return _film("prepared")

    film_stage(_video(tmp_path, first=PreparedStage(prepare)), "first", retake=False)

    assert seen == [[]]
    assert _shown(tmp_path, "first") == ["prepared"]
    assert "Broker 0 is down." in _log(tmp_path)


def test_filmed_stage_is_not_prepared(tmp_path: Path) -> None:
    """A stage that is already filmed is refused before its preparation."""
    film_stage(_video(tmp_path), "first", retake=False)
    film_stage(_video(tmp_path), "second", retake=False)

    with pytest.raises(StageError, match="already filmed"):
        film_stage(_video(tmp_path, second=PreparedStage(lambda: pytest.fail("prepared"))), "second", retake=False)


def test_retake_removes_the_old_files(tmp_path: Path) -> None:
    """A retake that is complete replaces the segment files of its stage."""
    for stage in ("first", "second"):
        film_stage(_video(tmp_path), stage, retake=False)
    old = find_manifest(tmp_path, NAME).segments["first"][0].path

    film_stage(_video(tmp_path, first=_film("again")), "first", retake=True)

    assert _shown(tmp_path, "first") == ["again"]
    assert _shown(tmp_path, "second") == ["second"]
    assert not old.exists()


def test_leak_in_the_log_stops_one_stage(tmp_path: Path) -> None:
    """A stage that logs private data is not saved, and its lines do not stop the next try."""
    film_stage(_video(tmp_path), "first", retake=False)
    leak = _film("second", lambda: logger.info("mail iemand@example.org"))

    with pytest.raises(SecretLeakError, match=r"email in record\.log"):
        film_stage(_video(tmp_path, second=leak), "second", retake=False)

    assert list(find_manifest(tmp_path, NAME).segments) == ["first"]
    assert "iemand" not in _log(tmp_path)
    film_stage(_video(tmp_path), "second", retake=False)
    assert "Stage first is filmed." in _log(tmp_path)


def test_known_value_is_hidden_in_the_log(tmp_path: Path) -> None:
    """The log holds a mark in place of a known value, also inside a longer text."""
    video = _video(tmp_path, first=_film("first", lambda: logger.info("open https://auth.%s/ui", DOMAIN)))

    film_stage(video, "first", retake=False)

    assert "open https://auth.<hidden>/ui" in _log(tmp_path)


@pytest.fixture
def finished(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Replace the encoder by one that lists the contents of the segments and writes a video."""
    calls: list[list[str]] = []

    def finish(output_dir: Path, segments: Sequence[FilmSegment], meta: FilmMeta, _guard: SecretGuard) -> Path:
        calls.append([segment.path.read_text(encoding="utf-8") for segment in segments])
        assert (meta.name, meta.limit_seconds, meta.label.read_text()) == (NAME, 180, "label")
        video = output_dir / f"{meta.name}.webm"
        video.write_text("video")
        return video

    monkeypatch.setattr("stage_recorder.finish_film", finish)
    return calls


def test_finish_joins_in_video_order(tmp_path: Path, finished: list[list[str]]) -> None:
    """The video has the stages in order, and the scenes stay for a retake and a new finish."""
    for stage in ("first", "second"):
        film_stage(_video(tmp_path), stage, retake=False)
    before = _files(tmp_path)

    video = finish_video(_video(tmp_path))
    film_stage(_video(tmp_path, first=_film("again")), "first", retake=True)
    finish_video(_video(tmp_path))

    assert finished == [["first", "second"], ["again", "second"]]
    assert video.read_text() == "video"
    assert set(before) - set(_files(tmp_path)) == {path for path, content in before.items() if content == b"first"}
    assert "raw scenes" in _log(tmp_path)


def test_finish_names_the_missing_stage(tmp_path: Path, finished: list[list[str]]) -> None:
    """An incomplete recording is not joined."""
    film_stage(_video(tmp_path), "first", retake=False)

    with pytest.raises(StageError, match="misses the stages: second"):
        finish_video(_video(tmp_path))

    assert finished == []


def test_failed_finish_keeps_the_scenes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The encoder removes the files it got after a leak, and the scenes of the recording stay."""

    def leak(_output_dir: Path, segments: Sequence[FilmSegment], _meta: FilmMeta, _guard: SecretGuard) -> Path:
        for segment in segments:
            segment.path.unlink()
        raise SecretLeakError

    for stage in ("first", "second"):
        film_stage(_video(tmp_path), stage, retake=False)
    before = _files(tmp_path)
    monkeypatch.setattr("stage_recorder.finish_film", leak)

    with pytest.raises(SecretLeakError):
        finish_video(_video(tmp_path))

    assert _files(tmp_path) == before


def test_run_films_and_finishes(tmp_path: Path, finished: list[list[str]]) -> None:
    """The arguments choose the stage, the retake and the finish."""
    for arguments in (["first"], ["second"], ["first", "retake"], ["finish"]):
        assert run_stages(arguments, lambda: _video(tmp_path)) == 0

    assert finished == [["first", "second"]]


@pytest.mark.parametrize("arguments", [["third"], [], ["finish", "retake"], ["first", "again"]])
def test_wrong_argument_films_nothing(tmp_path: Path, browser_starts: list[str], arguments: list[str]) -> None:
    """An unknown stage or a second word other than `retake` gives exit code 2."""
    with pytest.raises(SystemExit) as caught:
        run_stages(arguments, lambda: _video(tmp_path))

    assert caught.value.code == 2
    assert browser_starts == []


def test_failed_stage_gives_exit_code_1(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The log names the reason of a failed stage."""
    assert run_stages(["first"], lambda: _video(tmp_path, first=_film("first", _fail))) == 1

    assert "kapot" in caplog.text


def test_known_value_is_hidden_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The traceback of a failed stage holds no known value."""

    def fail() -> None:
        msg = f"login on auth.{DOMAIN} failed"
        raise RuntimeError(msg)

    monkeypatch.setattr(logging.getLogger(), "handlers", [])

    assert run_stages(["first"], lambda: _video(tmp_path, first=_film("first", fail))) == 1

    printed = capsys.readouterr().err
    assert "RuntimeError: login on auth.<hidden> failed" in printed
    assert DOMAIN not in printed


def test_timeout_hides_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The traceback of a program that takes too long names the program and not its arguments."""
    node_id = "synthetic-node-id"

    def ask() -> None:
        run_command([sys.executable, "-c", "import time; time.sleep(30)", node_id])

    film_stage(_video(tmp_path), "first", retake=False)
    monkeypatch.setattr("stage_recorder.run_tool", lambda argv, timeout: run_tool(argv, min(timeout, 0.1)))
    monkeypatch.setattr(logging.getLogger(), "handlers", [])

    assert run_stages(["second"], lambda: _video(tmp_path, second=_film("second", ask))) == 1

    printed = capsys.readouterr().err
    assert f"RuntimeError: {Path(sys.executable).name} timed out after 0.1s" in printed
    assert node_id not in printed


def test_playwright_text_is_hidden(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The log names the type of a Playwright error and not its text."""

    def fail() -> None:
        raise PlaywrightError("cookie: geheim")  # noqa: EM101

    assert run_stages(["first"], lambda: _video(tmp_path, first=_film("first", fail))) == 1

    assert "Stage first failed with Error" in caplog.text
    assert "geheim" not in caplog.text


def test_bad_setting_is_named(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A setting with a wrong value gives exit code 1 and its name without the value."""

    class Settings(StageSettings):
        count: int

    monkeypatch.setenv("SRDP_COUNT", "geheim")

    assert run_stages(["first"], lambda: _video(Settings().output_root)) == 1

    assert "invalid settings: count" in caplog.text
    assert "geheim" not in caplog.text


def test_missing_secrets_file_is_named(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A video that needs a file with known values stops with the name of that file."""

    def video() -> StagedVideo:
        read_env_file(tmp_path / "spike.secrets")
        return _video(tmp_path)

    assert run_stages(["first"], video) == 1

    assert "secret file not found" in caplog.text
    assert "spike.secrets" in caplog.text


def test_debug_mode_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Playwright logs its calls in debug mode, so nothing is filmed."""
    monkeypatch.setenv("PWDEBUG", "1")

    assert run_stages(["first"], lambda: _video(tmp_path)) == 1

    assert list(tmp_path.iterdir()) == []
