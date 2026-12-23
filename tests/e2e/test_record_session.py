"""Offline tests for the browser-free recording session in `e2e/record_session.py`."""

import logging
import os
import signal
import sys
import time
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from record_session import (
    LOG_NAME,
    REPORT_NAME,
    SHEET_NAME,
    LoginError,
    RecordingReport,
    RecordingTooLongError,
    SceneOverrunError,
    check_scene_time,
    concat_argv,
    concat_list,
    contact_sheet_argv,
    exit_on_stop_signals,
    load_viewer,
    logged_output,
    masked_login,
    media_duration,
    output_dir_for,
    probe_argv,
    recording_guard,
    render_report,
    run_tool,
    seed_published,
)
from recording_plan import SCENES, RecordingMeta
from secret_guard import MediaReport

from stack import CDC_OFFSETS_SCRIPT, SEED_LOG_SCRIPT, Runner, StackError

DP3 = next(scene for scene in SCENES if scene.step == "DP-3")
SIGNAL_WAIT_SECONDS = 5
CLEANUP_WAIT_SECONDS = 0.2
SIGNAL_EXIT_BASE = 128
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
PASSWORD = "pass" + "word-" + "x" * 10
LOGIN_NAME = "hhs-demo-viewer"


def _schedules(log: list[str]):
    @contextmanager
    def schedules() -> Generator[frozenset[str]]:
        log.append("enter")
        try:
            yield frozenset({"run-1"})
        finally:
            log.append("exit")

    return schedules()


def _make_files(root: Path) -> None:
    (root / "demo-keten.webm").write_bytes(b"video")
    (root / "scenes").mkdir()
    (root / "scenes" / "01.webm").write_bytes(b"scene")


def _fail_inside_guard(root: Path, log: list[str], error: BaseException, *, make_files: bool = True) -> None:
    with recording_guard(_schedules(log), root):
        if make_files:
            _make_files(root)
        raise error


def _viewer_file(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def _report(duration: str | None) -> MediaReport:
    format_section = {"tags": {}} if duration is None else {"tags": {}, "duration": duration}
    return MediaReport.model_validate({"format": format_section, "streams": []})


def test_guard_resets_and_removes_on_error(tmp_path):
    """An error inside the guard exits the schedules, removes video and scenes and re-raises."""
    log: list[str] = []
    with pytest.raises(RuntimeError, match="boom"):
        _fail_inside_guard(tmp_path, log, RuntimeError("boom"))
    assert log == ["enter", "exit"]
    assert not (tmp_path / "demo-keten.webm").exists()
    assert not (tmp_path / "scenes").exists()


def test_guard_cleans_on_keyboard_interrupt(tmp_path):
    """Ctrl-C inside the guard also resets the schedules and removes the files."""
    log: list[str] = []
    with pytest.raises(KeyboardInterrupt):
        _fail_inside_guard(tmp_path, log, KeyboardInterrupt())
    assert log == ["enter", "exit"]
    assert not (tmp_path / "demo-keten.webm").exists()
    assert not (tmp_path / "scenes").exists()


def _ignore_signal(_signum: int, _frame: object) -> None:
    """Do nothing, so that a signal without the handler under test cannot stop pytest."""


@pytest.fixture
def stop_signal_handlers() -> Generator[None]:
    """Install a harmless handler for SIGTERM and SIGHUP, and restore the old handlers after the test."""
    previous = {signum: signal.getsignal(signum) for signum in STOP_SIGNALS}
    for signum in STOP_SIGNALS:
        signal.signal(signum, _ignore_signal)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _signal_inside_guard(root: Path, schedules: AbstractContextManager[frozenset[str]], signum: int) -> None:
    with recording_guard(schedules, root):
        _make_files(root)
        os.kill(os.getpid(), signum)
        time.sleep(SIGNAL_WAIT_SECONDS)


@pytest.mark.usefixtures("stop_signal_handlers")
@pytest.mark.parametrize("signum", STOP_SIGNALS)
def test_guard_cleans_on_stop_signal(tmp_path, signum):
    """SIGTERM or SIGHUP resets the schedules, removes the files and exits with 128 plus the signal."""
    log: list[str] = []
    exit_on_stop_signals()
    with pytest.raises(SystemExit) as caught:
        _signal_inside_guard(tmp_path, _schedules(log), signum)
    assert caught.value.code == SIGNAL_EXIT_BASE + signum
    assert log == ["enter", "exit"]
    assert not (tmp_path / "demo-keten.webm").exists()
    assert not (tmp_path / "scenes").exists()


def _schedules_signalled_on_exit(log: list[str]):
    @contextmanager
    def schedules() -> Generator[frozenset[str]]:
        log.append("enter")
        try:
            yield frozenset({"run-1"})
        finally:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(CLEANUP_WAIT_SECONDS)
            log.append("exit")

    return schedules()


@pytest.mark.usefixtures("stop_signal_handlers")
def test_second_signal_skips_cleanup_once(tmp_path):
    """A SIGTERM during the cleanup after a SIGHUP does not stop the cleanup, and the exit code stays 129."""
    log: list[str] = []
    exit_on_stop_signals()
    with pytest.raises(SystemExit) as caught:
        _signal_inside_guard(tmp_path, _schedules_signalled_on_exit(log), signal.SIGHUP)
    assert caught.value.code == SIGNAL_EXIT_BASE + signal.SIGHUP
    assert log == ["enter", "exit"]
    assert not (tmp_path / "demo-keten.webm").exists()
    assert [signal.getsignal(signum) for signum in STOP_SIGNALS] == [signal.SIG_IGN, signal.SIG_IGN]


def test_guard_keeps_files_on_success(tmp_path):
    """Without an error the guard keeps the video and exits the schedules."""
    log: list[str] = []
    with recording_guard(_schedules(log), tmp_path) as snapshot:
        _make_files(tmp_path)
    assert snapshot == frozenset({"run-1"})
    assert log == ["enter", "exit"]
    assert (tmp_path / "demo-keten.webm").exists()
    assert (tmp_path / "scenes" / "01.webm").exists()


def test_guard_tolerates_missing_files_on_error(tmp_path):
    """An error before any file exists still raises the original error."""
    with pytest.raises(RuntimeError, match="boom"):
        _fail_inside_guard(tmp_path, [], RuntimeError("boom"), make_files=False)


def _make_artifacts(root: Path) -> None:
    _make_files(root)
    (root / SHEET_NAME).write_bytes(b"sheet")
    (root / REPORT_NAME).write_text("report", encoding="utf-8")


def _file_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if isinstance(h, logging.FileHandler)]


def _fail_in_output(root: Path, error: BaseException) -> None:
    with logged_output(root):
        logging.getLogger(__name__).warning("a line for the log")
        _make_artifacts(root)
        raise error


@pytest.mark.parametrize("error", [RuntimeError("boom"), KeyboardInterrupt()])
def test_failed_output_removes_all_artifacts(tmp_path, error):
    """An error removes video, scenes, log, contact sheet and report after the log closes."""
    before = _file_handlers()
    with pytest.raises(type(error)):
        _fail_in_output(tmp_path, error)
    assert list(tmp_path.iterdir()) == []
    assert _file_handlers() == before


def test_output_kept_and_log_written(tmp_path):
    """Without an error the artefacts stay, the log holds the line and its handler is gone."""
    before = _file_handlers()
    with logged_output(tmp_path):
        logging.getLogger(__name__).warning("a line for the log")
        _make_artifacts(tmp_path)
    assert "a line for the log" in (tmp_path / LOG_NAME).read_text(encoding="utf-8")
    assert (tmp_path / SHEET_NAME).exists()
    assert (tmp_path / REPORT_NAME).exists()
    assert _file_handlers() == before


def test_scene_overrun_stops():
    """Segments that add up to more than max_seconds raise SceneOverrunError."""
    with pytest.raises(SceneOverrunError, match="DP-3"):
        check_scene_time(DP3, [15.0, 14.0])


def test_scene_within_max_passes():
    """Segments that add up to exactly max_seconds raise nothing."""
    check_scene_time(DP3, [DP3.max_seconds - 10.0, 10.0])


def test_scene_without_step_names_number():
    """An overrun in a scene without a step id names the scene number."""
    title = next(scene for scene in SCENES if scene.step is None)
    with pytest.raises(SceneOverrunError, match=f"scene {title.number}"):
        check_scene_time(title, [title.max_seconds + 1.0])


def test_login_error_hides_password():
    """A failing login raises LoginError without the password and without a cause."""
    secret = PASSWORD

    def action() -> None:
        msg = f"fill('{secret}') timed out"
        raise TimeoutError(msg)

    with pytest.raises(LoginError) as info:
        masked_login(action, "d.test")
    assert secret not in str(info.value)
    assert "auth.d.test" in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_login_success_passes_through():
    """A login action that succeeds is called once and raises nothing."""
    calls: list[int] = []
    masked_login(lambda: calls.append(1), "d.test")
    assert calls == [1]


def test_viewer_loads_values(tmp_path):
    """A file with mode 600 and both keys gives the login name and the password."""
    path = _viewer_file(tmp_path / "v.secrets", f"VIEWER_LOGIN_NAME={LOGIN_NAME}\nVIEWER_PASSWORD={PASSWORD}\n")
    viewer = load_viewer(path)
    assert viewer.login_name == LOGIN_NAME
    assert viewer.password.get_secret_value() == PASSWORD
    assert PASSWORD not in repr(viewer)


def test_viewer_needs_mode_600(tmp_path):
    """A viewer file with mode 644 fails and the message holds no value."""
    path = _viewer_file(tmp_path / "v.secrets", f"VIEWER_LOGIN_NAME={LOGIN_NAME}\nVIEWER_PASSWORD={PASSWORD}\n", 0o644)
    with pytest.raises(PermissionError) as info:
        load_viewer(path)
    assert "600" in str(info.value)
    assert PASSWORD not in str(info.value)


def test_viewer_missing_file_names_path(tmp_path):
    """A missing viewer file raises FileNotFoundError that names the path."""
    with pytest.raises(FileNotFoundError, match=r"v\.secrets"):
        load_viewer(tmp_path / "v.secrets")


def test_viewer_missing_key_hides_values(tmp_path):
    """A viewer file without the password key names the key and holds no value."""
    path = _viewer_file(tmp_path / "v.secrets", f"VIEWER_LOGIN_NAME={LOGIN_NAME}\n")
    with pytest.raises(KeyError, match="VIEWER_PASSWORD") as info:
        load_viewer(path)
    assert LOGIN_NAME not in str(info.value)


def test_viewer_empty_value_fails(tmp_path):
    """A viewer key with an empty value counts as missing."""
    path = _viewer_file(tmp_path / "v.secrets", f"VIEWER_LOGIN_NAME={LOGIN_NAME}\nVIEWER_PASSWORD=\n")
    with pytest.raises(KeyError, match="VIEWER_PASSWORD"):
        load_viewer(path)


def test_concat_list_quotes_paths():
    """The concat list holds one quoted file line per path and escapes a quote."""
    text = concat_list([Path("/a/01.webm"), Path("/a/it's.webm")])
    assert text == "file '/a/01.webm'\nfile '/a/it'\\''s.webm'\n"


def test_concat_argv_strips_metadata():
    """The concat call copies the streams, drops audio and metadata, and is bitexact."""
    argv = concat_argv(Path("l.txt"), Path("o.webm"))
    assert argv[0] == "ffmpeg"
    assert argv[argv.index("-map_metadata") :][:2] == ["-map_metadata", "-1"]
    assert argv[argv.index("-fflags") :][:2] == ["-fflags", "+bitexact"]
    assert argv[argv.index("-c") :][:2] == ["-c", "copy"]
    assert "-an" in argv
    assert argv[-2:] == ["-y", "o.webm"]
    assert argv[argv.index("-i") + 1] == "l.txt"


def test_contact_sheet_two_seconds():
    """The contact sheet takes one frame per two seconds into one tiled image."""
    argv = contact_sheet_argv(Path("v.webm"), Path("s.png"))
    assert argv[argv.index("-vf") + 1] == "fps=1/2,scale=320:-1,tile=10x9"
    assert argv[argv.index("-frames:v") :][:2] == ["-frames:v", "1"]
    assert argv[-2:] == ["-y", "s.png"]


def test_probe_argv_asks_json():
    """The probe call shows format and streams as JSON."""
    argv = probe_argv(Path("v.webm"))
    assert argv == ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", "v.webm"]


def test_run_tool_returns_stdout():
    """A tool that exits 0 gives back its standard output."""
    assert run_tool([sys.executable, "-c", "print('ok')"], 30).strip() == b"ok"


def test_run_tool_failure_names_program_and_code():
    """A tool that exits non-zero raises with the program name and the exit code."""
    with pytest.raises(RuntimeError, match=r"exit code 3") as info:
        run_tool([sys.executable, "-c", "import sys; sys.exit(3)"], 30)
    assert Path(sys.executable).name in str(info.value)


def test_run_tool_timeout_raises():
    """A tool that runs past the timeout raises a RuntimeError that names the program."""
    with pytest.raises(RuntimeError, match="timed out"):
        run_tool([sys.executable, "-c", "import time; time.sleep(30)"], 0.2)


def test_duration_reads_format():
    """A report with duration 164.2 gives that number."""
    assert media_duration(_report("164.2")) == pytest.approx(164.2)


def test_duration_at_limit_passes():
    """A report with exactly 180 seconds is allowed."""
    assert media_duration(_report("180.0")) == pytest.approx(180.0)


def test_duration_over_limit_fails():
    """A report with 180.5 seconds raises RecordingTooLongError."""
    with pytest.raises(RecordingTooLongError, match="180"):
        media_duration(_report("180.5"))


@pytest.mark.parametrize("value", ["abc", "nan", "inf", "-inf", ""])
def test_duration_invalid_value_fails(value):
    """A non-numeric or non-finite duration raises ValueError that names the value."""
    with pytest.raises(ValueError, match="duration") as info:
        media_duration(_report(value))
    assert repr(value) in str(info.value)


def test_duration_missing_fails():
    """A report without a duration raises ValueError."""
    with pytest.raises(ValueError, match="duration"):
        media_duration(_report(None))


def _recording_report(*, probe_ok: bool = True, skip_measurement: int | None = None) -> RecordingReport:
    return RecordingReport(
        meta=RecordingMeta(environment="lokaal", commit="abc1234", recorded_on=date(2026, 12, 23)),
        probe_ok=probe_ok,
        measurements={scene.number: scene.number + 1 for scene in SCENES if scene.number != skip_measurement},
        checks={scene.number: f"controle {scene.number}" for scene in SCENES},
        duration_seconds=164.25,
        metadata={"encoder": "Lavf"},
        ignored_names=("SHORT_KEY",),
    )


def test_report_names_probe_and_scenes():
    """The report says the probe passed, gives a line per scene, the duration, metadata and names."""
    text = render_report(_recording_report())
    assert "proef: geslaagd" in text
    for scene in SCENES:
        assert f"controle {scene.number}" in text
    assert len([line for line in text.splitlines() if line.startswith("scène ")]) == len(SCENES)
    assert "164.2" in text
    assert "encoder" in text
    assert "SHORT_KEY" in text
    assert "abc1234" in text


def test_report_marks_missing_measurement():
    """A scene without a measurement says niet gemeten and not 0 metingen."""
    text = render_report(_recording_report(skip_measurement=SCENES[0].number))
    first = next(line for line in text.splitlines() if line.startswith(f"scène {SCENES[0].number}:"))
    assert "niet gemeten" in first
    assert "0 metingen" not in first


def test_report_failed_probe():
    """A failed probe does not print the passed text."""
    assert "proef: geslaagd" not in render_report(_recording_report(probe_ok=False))


def test_output_dir_is_new(tmp_path):
    """A second call with the same moment raises FileExistsError."""
    moment = datetime(2026, 12, 23, 10, 30, 5, tzinfo=UTC)
    first = output_dir_for(tmp_path / "opname", moment)
    assert first.name == "20261223-103005"
    assert first.stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError):
        output_dir_for(tmp_path / "opname", moment)


class _Clock:
    """Clock that advances on each sleep."""

    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def _cdc_runner(log: list[str], before: int, after: int) -> Runner:
    """Answer the offsets script with `before` until the seed command ran, and with `after` from then on."""

    def runner(argv, stdin):
        if CDC_OFFSETS_SCRIPT in argv:
            log.append("offsets")
            return f"{after if 'seed' in log else before}\n".encode()
        if SEED_LOG_SCRIPT in argv:
            log.append("seed")
            return f"seed {argv[-1]} done".encode()
        raise AssertionError(argv)

    return runner


def test_seed_published_waits_for_cdc():
    """The offsets are read before the seed command, and polled after it until they grew and settled."""
    log: list[str] = []
    output = seed_published(_cdc_runner(log, 10, 11), _Clock(), "mutate-fte")
    assert output == "seed mutate-fte done"
    assert log[:2] == ["offsets", "seed"]
    assert log.count("offsets") > 2


def test_seed_published_fails_without_change():
    """Offsets that do not grow after the seed command fail the wait."""
    with pytest.raises(StackError, match="did not grow"):
        seed_published(_cdc_runner([], 10, 10), _Clock(), "mutate-fte")
