"""Browser-free part of a recording session: cleanup, seed commands, scene timing, ffmpeg calls and the report."""

import logging
import math
import shutil
import signal
import subprocess
from collections.abc import Callable, Generator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from types import FrameType

from pydantic import BaseModel, SecretStr
from recording_plan import RECORDING_LIMIT_SECONDS, RecordingMeta, Scene
from secret_guard import MediaReport, read_env_file

from stack import Clock, Runner, cdc_offsets, seed_log, wait_for_cdc

VIDEO_NAME = "demo-keten.webm"
SCENES_DIR_NAME = "scenes"
LOG_NAME = "record.log"
REPORT_NAME = "rapport.txt"
SHEET_NAME = "contactvel.png"
LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
NOISY_LOGGERS = ("httpx", "httpcore")
OUTPUT_ARTIFACTS = (VIDEO_NAME, SCENES_DIR_NAME, LOG_NAME, SHEET_NAME, REPORT_NAME)
VIEWER_FILE_MODE = 0o600
OUTPUT_DIR_MODE = 0o700
OUTPUT_DIR_FORMAT = "%Y%m%d-%H%M%S"
VIEWER_LOGIN_KEY = "VIEWER_LOGIN_NAME"
VIEWER_PASSWORD_KEY = "VIEWER_PASSWORD"  # noqa: S105
VIEWER_SECRETS_HINT = "~/.config/platform/demo-viewer.secrets"
SIGNAL_EXIT_BASE = 128
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
CONTACT_SHEET_FILTER = "fps=1/2,scale=320:-1,tile=10x9"


class SceneOverrunError(AssertionError):
    """A scene took longer than its maximum."""


class RecordingTooLongError(AssertionError):
    """The recording is longer than the limit."""


class LoginError(RuntimeError):
    """The login of the viewer failed."""


class ViewerLogin(BaseModel):
    """The account the recording logs in with."""

    login_name: str
    password: SecretStr


class RecordingReport(BaseModel):
    """What `rapport.txt` states about one recording."""

    meta: RecordingMeta
    probe_ok: bool
    measurements: dict[int, int]
    checks: dict[int, str]
    duration_seconds: float
    metadata: dict[str, str]
    ignored_names: tuple[str, ...]


def load_viewer(path: Path) -> ViewerLogin:
    """Read the viewer account from a secrets file.

    Args:
        path: File with `VIEWER_LOGIN_NAME` and `VIEWER_PASSWORD`.

    Returns:
        The login name and the password.

    Raises:
        FileNotFoundError: The file is missing.
        PermissionError: The file mode is not 600.
        KeyError: A key is missing or empty. The message names the key and no value.
    """
    mode = path.stat().st_mode & 0o777
    if mode != VIEWER_FILE_MODE:
        msg = f"viewer file {path} has mode {mode:o}, expected 600"
        raise PermissionError(msg)
    values = read_env_file(path)
    for key in (VIEWER_LOGIN_KEY, VIEWER_PASSWORD_KEY):
        if not values.get(key):
            raise KeyError(key)
    return ViewerLogin(login_name=values[VIEWER_LOGIN_KEY], password=SecretStr(values[VIEWER_PASSWORD_KEY]))


def _raise_exit(signum: int, _frame: FrameType | None) -> None:
    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, signal.SIG_IGN)
    raise SystemExit(SIGNAL_EXIT_BASE + signum)


def exit_on_stop_signals() -> None:
    """Make SIGTERM and SIGHUP raise `SystemExit` with code 128 plus the signal, so that every open guard cleans up.

    The first of these signals sets both to ignored, so that the cleanup runs once without a break.
    """
    for stop_signal in STOP_SIGNALS:
        signal.signal(stop_signal, _raise_exit)


def seed_published(runner: Runner, clock: Clock, command: str) -> str:
    """Run a seed command and wait until Debezium published its changes to the CDC topics.

    Args:
        runner: Runner that calls `docker`.
        clock: Clock that waits between the polls of the topics.
        command: Seed command, such as `mutate-fte`.

    Returns:
        Stdout and stderr of the seed command as text.

    Raises:
        StackError: The seed command failed, or the topics did not grow and settle in time.
    """
    before = cdc_offsets(runner)
    output = seed_log(runner, command)
    wait_for_cdc(runner, clock, before)
    return output


@contextmanager
def recording_guard(schedules: AbstractContextManager[frozenset[str]], output_dir: Path) -> Generator[frozenset[str]]:
    """Hold the chain schedule stopped and remove the video and scenes after any exit with an error.

    Args:
        schedules: Context manager that stops the chain schedule and resets it on exit.
        output_dir: Folder that holds `demo-keten.webm` and `scenes/`.

    Yields:
        The value of `schedules`.
    """
    with schedules as snapshot:
        try:
            yield snapshot
        except BaseException:
            (output_dir / VIDEO_NAME).unlink(missing_ok=True)
            shutil.rmtree(output_dir / SCENES_DIR_NAME, ignore_errors=True)
            raise


def output_artifacts(output_dir: Path) -> list[Path]:
    """Return every file and folder that a recording writes into its output folder."""
    return [output_dir / name for name in OUTPUT_ARTIFACTS]


def _remove(paths: Sequence[Path]) -> None:
    for path in paths:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


@contextmanager
def logged_output(output_dir: Path) -> Generator[None]:
    """Write the log to `record.log` for the block, and remove every artefact after any exit with an error.

    The log handler closes before the files go, so no later line reaches a removed log.

    Args:
        output_dir: The output folder of the recording.

    Yields:
        Nothing.
    """
    handler = logging.FileHandler(output_dir / LOG_NAME, encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        try:
            yield
        finally:
            root.removeHandler(handler)
            handler.close()
    except BaseException:
        _remove(output_artifacts(output_dir))
        raise


def check_scene_time(scene: Scene, segment_seconds: Sequence[float]) -> None:
    """Stop when the recorded segments of a scene add up to more than its maximum.

    Args:
        scene: The scene that was recorded.
        segment_seconds: Lengths of the recorded segments.

    Raises:
        SceneOverrunError: The total is above `scene.max_seconds`.
    """
    total = sum(segment_seconds)
    if total > scene.max_seconds:
        label = scene.step or f"scene {scene.number}"
        msg = f"{label} recorded {total:.1f}s, maximum {scene.max_seconds}s"
        raise SceneOverrunError(msg)


def masked_login(action: Callable[[], None], domain: str) -> None:
    """Run the login and replace any error by one that holds no input.

    Args:
        action: The login steps.
        domain: Base domain of the stack.

    Raises:
        LoginError: The action failed.
    """
    try:
        action()
    except Exception:  # noqa: BLE001
        msg = f"login on auth.{domain} failed, check {VIEWER_SECRETS_HINT}"
        # The cause and context are dropped on purpose: a Playwright error quotes the typed password.
        raise LoginError(msg) from None


def concat_list(paths: Sequence[Path]) -> str:
    """Return the ffmpeg concat list for the scene files."""
    return "".join("file '" + str(path).replace("'", "'\\''") + "'\n" for path in paths)


def concat_argv(list_file: Path, output: Path) -> list[str]:
    """Return the `ffmpeg` call that joins the scenes without audio and without metadata."""
    return [
        "ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-c", "copy", "-an", "-map_metadata", "-1", "-fflags", "+bitexact", "-y", str(output),
    ]  # fmt: skip


def probe_argv(video: Path) -> list[str]:
    """Return the `ffprobe` call that prints format and streams as JSON."""
    return ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)]


def contact_sheet_argv(video: Path, sheet: Path) -> list[str]:
    """Return the `ffmpeg` call that makes one frame per two seconds into one image."""
    return [
        "ffmpeg", "-v", "error", "-i", str(video), "-vf", CONTACT_SHEET_FILTER,
        "-frames:v", "1", "-y", str(sheet),
    ]  # fmt: skip


def run_tool(argv: Sequence[str], timeout_seconds: float) -> bytes:
    """Run a program without a shell.

    Args:
        argv: Program and arguments.
        timeout_seconds: Time after which the call fails.

    Returns:
        Standard output of the program.

    Raises:
        RuntimeError: The program timed out or exited with a code other than 0.
    """
    program = Path(argv[0]).name
    try:
        done = subprocess.run(  # noqa: S603
            list(argv), capture_output=True, timeout=timeout_seconds, check=False
        )
    except subprocess.TimeoutExpired as err:
        msg = f"{program} timed out after {timeout_seconds}s"
        raise RuntimeError(msg) from err
    if done.returncode != 0:
        msg = f"{program} failed with exit code {done.returncode}"
        raise RuntimeError(msg)
    return done.stdout


def media_duration(report: MediaReport, limit_seconds: float = RECORDING_LIMIT_SECONDS) -> float:
    """Return the duration in seconds and stop when it is above the limit.

    Args:
        report: Parsed `ffprobe` output.
        limit_seconds: Longest duration that passes.

    Returns:
        Duration of the video.

    Raises:
        ValueError: The report has no duration, or it is not a finite number.
        RecordingTooLongError: The duration is above `limit_seconds`.
    """
    if report.format.duration is None:
        msg = "ffprobe report has no format duration"
        raise ValueError(msg)
    try:
        seconds = float(report.format.duration)
    except ValueError as err:
        msg = f"ffprobe format duration {report.format.duration!r} is not a number"
        raise ValueError(msg) from err
    if not math.isfinite(seconds):
        msg = f"ffprobe format duration {report.format.duration!r} is not finite"
        raise ValueError(msg)
    if seconds > limit_seconds:
        msg = f"recording lasts {seconds:.1f}s, limit {limit_seconds}s"
        raise RecordingTooLongError(msg)
    return seconds


def _measurement_text(count: int | None) -> str:
    return "niet gemeten" if count is None else f"{count} metingen"


def render_report(report: RecordingReport) -> str:
    """Return the text of `rapport.txt`. It holds names and numbers, never a secret value."""
    meta = report.meta
    lines = [
        f"omgeving: {meta.environment}",
        f"commit: {meta.commit}",
        f"opgenomen op: {meta.recorded_on.isoformat()}",
        f"proef: {'geslaagd' if report.probe_ok else 'mislukt'}",
        f"duur: {report.duration_seconds:.1f} seconden",
    ]
    lines.extend(
        f"scène {number}: {_measurement_text(report.measurements.get(number))}, {check}"
        for number, check in sorted(report.checks.items())
    )
    lines.append("metadata: " + (", ".join(f"{k}={v}" for k, v in report.metadata.items()) or "geen"))
    lines.append("niet gescand (te kort): " + (", ".join(report.ignored_names) or "geen"))
    return "\n".join(lines) + "\n"


def output_dir_for(root: Path, moment: datetime) -> Path:
    """Create the output folder of one recording.

    Args:
        root: Folder that holds all recordings.
        moment: Start time of the recording.

    Returns:
        The new folder `<root>/<YYYYMMDD-HHMMSS>` with mode 700.

    Raises:
        FileExistsError: The folder exists.
    """
    root.mkdir(parents=True, exist_ok=True)
    folder = root / moment.strftime(OUTPUT_DIR_FORMAT)
    folder.mkdir(mode=OUTPUT_DIR_MODE, exist_ok=False)
    return folder
