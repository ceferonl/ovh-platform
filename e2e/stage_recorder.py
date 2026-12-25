"""Film a video in stages, with one process per stage, and join the stages at the end.

A video gives a `StagedVideo` to `run_stages`. Everything else is the same for every video.
"""

import argparse
import logging
import os
import shutil
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from entra_session import settings_reason
from film import FilmMeta, FilmSegment, finish_film, narrations
from platform_plan import PlatformScene
from playwright.sync_api import Browser, BrowserContext, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from record import NOISY_LOGGERS, SCENES_DIR_MODE, TOOL_TIMEOUT_SECONDS, check_probe, check_tools, cookie_values
from record_full import RetakeScreen
from record_platform import (
    LABEL_NAME,
    REPO_ROOT,
    Shot,
    Stage,
    check_log,
    launch,
    masked_playwright,
    removed_on_error,
    save_label,
    shoot,
    show_local,
)
from record_session import (
    LOG_FORMAT,
    LOG_NAME,
    SCENES_DIR_NAME,
    RecordingTooLongError,
    exit_on_stop_signals,
    output_dir_for,
    run_tool,
)
from recording_plan import RecordingMeta
from secret_guard import MIN_KNOWN_LENGTH, SecretGuard, SecretLeakError, UnsafeEnvironmentError, check_debug_env
from stage_film import (
    Manifest,
    StageError,
    add_stage,
    check_stage,
    find_manifest,
    ordered_segments,
    replace_stage,
    save_manifest,
)
from subtitles import place_cues

logger = logging.getLogger(__name__)

FINISH = "finish"
RETAKE = "retake"
HIDDEN = "<hidden>"


class StageSettings(BaseSettings):
    """Settings that every video in stages has, read from the environment.

    Attributes:
        output_root: Folder that holds one folder per recording.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    output_root: Path = Field(default_factory=lambda: Path.home() / ".local/share/platform/opname")


class Studio(NamedTuple):
    """What a stage films with.

    Attributes:
        browser: The browser.
        guard: The guard with the known values of the video.
        folder: Folder for the segments of this try.
        meta: Origin of the video.
        started_at: Start of the first stage, in whole seconds.
    """

    browser: Browser
    guard: SecretGuard
    folder: Path
    meta: RecordingMeta
    started_at: datetime


StageFilm = Callable[[Studio], list[FilmSegment]]
Command = Callable[[Sequence[str]], str]


class PreparedStage(NamedTuple):
    """A stage that looks at the platform before the browser starts.

    Attributes:
        prepare: Looks, waits if needed, and returns the function that films the stage.
    """

    prepare: Callable[[], StageFilm]


class StagedVideo(NamedTuple):
    """One video in stages.

    Attributes:
        name: Name of the video file, without extension.
        environment: Environment on the title page and in the report.
        limit_seconds: Maximum length of the video.
        output_root: Folder that holds one folder per recording.
        known: Values that may not show in the video or the log, by name.
        stages: The function that films each stage, or its preparation, in video order.
    """

    name: str
    environment: str
    limit_seconds: float
    output_root: Path
    known: Mapping[str, str]
    stages: Mapping[str, StageFilm | PreparedStage]


class HidingFormatter(logging.Formatter):
    """Formats a log line and its traceback with `HIDDEN` in place of every known value."""

    def __init__(self, known: Mapping[str, str]) -> None:
        """Store the known values that are long enough to look for."""
        super().__init__(LOG_FORMAT)
        self._values = sorted((value for value in known.values() if len(value) >= MIN_KNOWN_LENGTH), key=len)

    def format(self, record: logging.LogRecord) -> str:
        """Return the text of the record without a known value."""
        text = super().format(record)
        for value in reversed(self._values):
            text = text.replace(value, HIDDEN)
        return text


def run_command(argv: Sequence[str], timeout_seconds: float = TOOL_TIMEOUT_SECONDS) -> str:
    """Run a program and return its standard output.

    Args:
        argv: Program and arguments.
        timeout_seconds: Time after which the call fails.

    Returns:
        Standard output of the program.

    Raises:
        RuntimeError: The program failed or timed out. The error holds the name of the program, without its
            arguments and its output.
    """
    try:
        output = run_tool(argv, timeout_seconds)
    except RuntimeError as err:
        # The cause of a timeout quotes all arguments, and those can hold an ID.
        raise RuntimeError(str(err)) from None
    return output.decode()


def open_stage(studio: Studio, context: BrowserContext) -> Stage:
    """Open a page with a camera that repeats a segment after a scan gap.

    Args:
        studio: The studio of the stage.
        context: Browser context of the page. Its cookies may not show either.

    Returns:
        The page and its camera.
    """
    page = context.new_page()
    guard = studio.guard.with_values(cookie_values(context))
    return Stage(page, RetakeScreen(page, guard, studio.folder))


def film_scene(stage: Stage, scene: PlatformScene, shots: Sequence[Shot], check: str) -> list[FilmSegment]:
    """Film one scene and log it.

    Args:
        stage: The page and its camera.
        scene: The scene.
        shots: One shot for all texts, or one shot per text.
        check: What the scene shows, for the report.

    Returns:
        The segments in video order.

    Raises:
        SceneFailedError: A page did not show.
        SecretLeakError: A page showed a secret or private data.
    """
    with masked_playwright(stage, scene.key):
        segments = shoot(stage, scene, shots, check)
    logger.info("Scene %s is filmed.", scene.key)
    return segments


def film_page(stage: Stage, scene: PlatformScene, document: str) -> list[FilmSegment]:
    """Film a scene that shows a local HTML document."""
    return film_scene(stage, scene, [lambda: show_local(stage.page, document)], f"{scene.key}: local page")


def film_terminal(stage: Stage, scene: PlatformScene, shown: tuple[str, str], check: str) -> list[FilmSegment]:
    """Film a scene that shows a command and its output.

    Args:
        stage: The page and its camera.
        scene: The scene.
        shown: The command and its output. Run the command before this call.
        check: What the scene shows, for the report.

    Returns:
        The segments in video order.
    """
    return film_scene(stage, scene, [lambda: stage.camera.show_terminal(*shown)], check)


@contextmanager
def film_browser() -> Generator[Browser]:
    """Start a browser with a temporary home folder."""
    with tempfile.TemporaryDirectory(prefix="srdp-record-") as home, sync_playwright() as playwright:
        browser = launch(playwright.chromium, {**os.environ, "HOME": home, "LANGUAGE": "nl"})
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def checked_log(output_dir: Path, known: Mapping[str, str]) -> Generator[None]:
    """Append the log of the block to `record.log` and check the file after the block.

    Args:
        output_dir: Folder of the recording.
        known: Values that the log hides.

    Yields:
        Nothing.

    Raises:
        SecretLeakError: The log holds a secret or private data. The lines of the block are removed.
    """
    path = output_dir / LOG_NAME
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(HidingFormatter(known))
    size = path.stat().st_size
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
        handler.close()
        try:
            check_log(output_dir, SecretGuard(known))
        except SecretLeakError:
            os.truncate(path, size)
            raise


def _new_manifest(video: StagedVideo) -> Manifest:
    """Create the folder of a new recording and return its empty manifest."""
    argv = ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"]
    commit = run_tool(argv, TOOL_TIMEOUT_SECONDS).decode().strip()
    now = datetime.now().astimezone().replace(microsecond=0)
    return Manifest(
        name=video.name,
        directory=output_dir_for(video.output_root.absolute(), now),
        meta=RecordingMeta(environment=video.environment, commit=commit, recorded_on=now.date()),
        started_at=now,
        stages=tuple(video.stages),
        segments={},
    )


def _warn_unfinished(video: StagedVideo) -> None:
    """Log a warning when the newest recording of the video has no finished video."""
    try:
        manifest = find_manifest(video.output_root.absolute(), video.name)
    except (FileNotFoundError, ValidationError):
        return
    if not (manifest.directory / f"{video.name}.webm").exists():
        logger.warning(
            "Recording %s of %s is not finished. Later stages join the new recording and not this one.",
            manifest.directory.name,
            video.name,
        )


def _check_segments(segments: Sequence[FilmSegment], limit_seconds: float) -> None:
    """Check that every segment file can be read and is long enough for its subtitles.

    Raises:
        StageError: A file is missing, unreadable, too short or longer than the video may be.
    """
    for segment in segments:
        try:
            place_cues(narrations([segment], limit_seconds))
        except (RuntimeError, ValueError, RecordingTooLongError) as err:
            msg = f"segment {segment.path.name} is not usable: {err}"
            raise StageError(msg) from err


def _film_into(video: StagedVideo, manifest: Manifest, stage: str) -> None:
    """Film a stage into its own new folder, check its files and the log, and save the manifest.

    An error leaves no segment.
    """
    scenes_dir = manifest.directory / SCENES_DIR_NAME
    folder = Path(tempfile.mkdtemp(prefix=f"{stage}-", dir=scenes_dir))
    change = replace_stage if stage in manifest.segments else add_stage
    with removed_on_error(folder):
        with checked_log(manifest.directory, video.known):
            logger.info("Stage %s starts.", stage)
            film = video.stages[stage]
            if isinstance(film, PreparedStage):
                film = film.prepare()
            with film_browser() as browser:
                guard = SecretGuard(video.known)
                check_probe(browser.new_context(), guard)
                label = scenes_dir / LABEL_NAME
                if not label.exists():
                    save_label(browser, label)
                segments = film(Studio(browser, guard, folder, manifest.meta, manifest.started_at))
            _check_segments(segments, video.limit_seconds)
            logger.info("Stage %s is filmed.", stage)
        save_manifest(change(manifest, stage, segments))


def _remove_segments(segments: Sequence[FilmSegment]) -> None:
    """Remove segment files and their folder."""
    for segment in segments:
        segment.path.unlink(missing_ok=True)
        with suppress(OSError):
            segment.path.parent.rmdir()


def film_stage(video: StagedVideo, stage: str, *, retake: bool) -> None:
    """Film one stage and add it to the manifest.

    The first stage starts a new recording, with a warning when the newest one is not finished.
    Every other stage and every retake continues the newest one.
    An error removes only the files that this call made.

    Args:
        video: The video.
        stage: Name of the stage.
        retake: True to replace the segments of a stage that is already filmed.

    Raises:
        FileNotFoundError: A program is missing, or the video has no recording to continue.
        StageError: The stage is already filmed, there is nothing to retake, or a segment file is not usable.
        SecretLeakError: A page or the log holds a secret or private data.
    """
    check_tools()
    if stage == next(iter(video.stages)) and not retake:
        _warn_unfinished(video)
        manifest = _new_manifest(video)
        logger.info("A new recording starts in folder %s.", manifest.directory.name)
        with removed_on_error(manifest.directory):
            (manifest.directory / SCENES_DIR_NAME).mkdir(mode=SCENES_DIR_MODE)
            _film_into(video, manifest, stage)
        return
    manifest = find_manifest(video.output_root.absolute(), video.name)
    check_stage(manifest, stage, retake=retake)
    _film_into(video, manifest, stage)
    _remove_segments(manifest.segments.get(stage, []))


def finish_video(video: StagedVideo) -> Path:
    """Make the video from the stages of the newest recording. The scenes and the manifest stay.

    Args:
        video: The video.

    Returns:
        The video file.

    Raises:
        FileNotFoundError: A program is missing, or the video has no recording.
        StageError: A stage is not filmed. The message names all missing stages.
        SecretLeakError: An output or the log holds a secret or private data.
        RecordingTooLongError: The video is longer than its limit.
    """
    check_tools()
    manifest = find_manifest(video.output_root.absolute(), video.name)
    segments = ordered_segments(manifest)
    scenes_dir = manifest.directory / SCENES_DIR_NAME
    meta = FilmMeta(
        **manifest.meta.model_dump(),
        name=video.name,
        limit_seconds=video.limit_seconds,
        label=scenes_dir / LABEL_NAME,
    )
    # `finish_film` removes the segments that it gets after a leak, so it gets copies.
    with (
        checked_log(manifest.directory, video.known),
        tempfile.TemporaryDirectory(prefix=f"{FINISH}-", dir=scenes_dir) as folder,
    ):
        copies = [
            segment.model_copy(update={"path": shutil.copy2(segment.path, Path(folder) / f"{number}.webm")})
            for number, segment in enumerate(segments)
        ]
        path = finish_film(manifest.directory, copies, meta, SecretGuard(video.known))
        logger.info("The video is ready. The raw scenes are still in %s, remove them after the check.", SCENES_DIR_NAME)
    return path


def _parse(arguments: Sequence[str], stages: Sequence[str]) -> tuple[str, bool]:
    """Return the stage and whether it is a retake, or stop with exit code 2."""
    parser = argparse.ArgumentParser(description="Film one stage of a video, or finish the video.")
    parser.add_argument("stage", choices=[*stages, FINISH])
    parser.add_argument("retake", nargs="?", choices=[RETAKE], help="replace a stage that is already filmed")
    parsed = parser.parse_args(arguments)
    if parsed.stage == FINISH and parsed.retake:
        parser.error(f"{FINISH} has no {RETAKE}")
    return parsed.stage, parsed.retake is not None


def run_stages(arguments: Sequence[str], make_video: Callable[[], StagedVideo]) -> int:
    """Film the stage that the arguments name, or finish the video, and log the result.

    Args:
        arguments: Name of a stage and optionally `retake`, or `finish`.
        make_video: Reads the settings and returns the video.

    Returns:
        The exit code.

    Raises:
        SystemExit: The arguments are wrong, with exit code 2.
    """
    exit_on_stop_signals()
    handler = logging.StreamHandler()
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=[handler])
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        check_debug_env(os.environ)
        video = make_video()
    except (UnsafeEnvironmentError, ValidationError, FileNotFoundError) as err:
        logger.error("%s. Run the recording with its `just` recipe.", settings_reason(err))  # noqa: TRY400  # no traceback for a setting
        return 1
    handler.setFormatter(HidingFormatter(video.known))
    stage, retake = _parse(arguments, tuple(video.stages))
    try:
        if stage == FINISH:
            logger.info("The video is %s.", finish_video(video))
        else:
            film_stage(video, stage, retake=retake)
    except PlaywrightError as err:
        # The text of a Playwright error can hold a cookie or a login URL.
        logger.error("Stage %s failed with %s. The other stages are kept.", stage, type(err).__name__)  # noqa: TRY400
        return 1
    except Exception:
        logger.exception("Stage %s failed. The other stages are kept.", stage)
        return 1
    return 0
