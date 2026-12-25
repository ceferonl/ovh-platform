"""Offline tests for the filming with a privacy check in `e2e/film_screen.py`."""

from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import film_screen
import pytest
from film_screen import FilmScreen, ScanGapError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page
from playwright.sync_api._generated import Screencast
from secret_guard import SecretGuard, SecretLeakError
from subtitles import SubtitleError

SECRET = "sec" + "ret-" + "x" * 12
TEXTS = ("Stap een.",)
UUID = "12345678-1234-1234-1234-123456789abc"
Shown = str | Exception


class FakeClock:
    """Time that only moves when the page waits."""

    def __init__(self) -> None:
        """Start at an arbitrary moment."""
        self.now = 100.0

    def monotonic(self) -> float:
        """Return the current time in seconds."""
        return self.now

    def wait(self, milliseconds: float) -> None:
        """Move the time forward."""
        self.now += milliseconds / 1000


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(film_screen.time, "monotonic", fake.monotonic)
    return fake


def _page(clock: FakeClock, shown: Sequence[Shown], field: str = "") -> MagicMock:
    """Make a page whose scans see `shown` in turn, and then the last one again."""
    page = create_autospec(Page, instance=True)
    page.wait_for_timeout.side_effect = clock.wait
    page.screencast = create_autospec(Screencast, instance=True)
    page.screencast.start.side_effect = lambda **options: Path(options["path"]).touch()
    left = list(shown)

    def evaluate(script: str) -> dict[str, str | list[str]]:
        now = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(now, Exception):
            raise now
        return {"text": now, "inputs": [field]}

    frame = create_autospec(Frame, instance=True)
    frame.evaluate.side_effect = evaluate
    page.frames = [frame]
    return page


def _film(page: MagicMock, folder: Path, **options: object) -> film_screen.FilmSegment:
    screen = FilmScreen(page, SecretGuard({"probe": SECRET}), folder)
    return screen.film("01", TEXTS, "gezien", **options)


def test_clean_scene_is_kept(clock: FakeClock, tmp_path: Path) -> None:
    """The segment lasts the hold time plus the tail and its file stays."""
    page = _page(clock, ["schoon"])

    segment = _film(page, tmp_path)

    assert segment.path == tmp_path / "01.webm"
    assert segment.path.is_file()
    assert (segment.texts, segment.check) == (TEXTS, "gezien")
    # "Stap een." needs 1.3 s, plus 1 s tail.
    assert segment.seconds == pytest.approx(2.3, abs=0.01)
    # One scan at the start, then one at 0, 0.5, 1, 1.5, 2 and 2.3 s.
    assert page.frames[0].evaluate.call_count == 7
    page.screencast.stop.assert_called_once_with()


@pytest.mark.parametrize(
    ("late", "match"),
    [("10.0.0.1", "ipv4 in 01 text"), (SECRET, "probe in 01 text")],
    ids=["address", "secret"],
)
def test_late_value_stops_film(clock: FakeClock, tmp_path: Path, late: str, match: str) -> None:
    """A value that only the second scan sees stops the film and removes the file."""
    page = _page(clock, ["schoon", late, "schoon"])

    with pytest.raises(SecretLeakError, match=match) as caught:
        _film(page, tmp_path)

    assert late not in str(caught.value)
    assert list(tmp_path.iterdir()) == []
    page.screencast.stop.assert_called_once_with()


def test_field_value_stops_film(clock: FakeClock, tmp_path: Path) -> None:
    """An address in an input field stops the film."""
    page = _page(clock, ["schoon"], field="iemand@example.org")

    with pytest.raises(SecretLeakError, match="email in 01 field"):
        _film(page, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_labelled_uuid_field_stops_film(clock: FakeClock, tmp_path: Path) -> None:
    """A UUID in a field stops the film when the page text holds its label."""
    page = _page(clock, ["Project ID"], field=UUID)

    with pytest.raises(SecretLeakError, match="account id in 01 field") as caught:
        _film(page, tmp_path)

    assert UUID not in str(caught.value)
    assert list(tmp_path.iterdir()) == []


def test_run_id_field_is_filmed(clock: FakeClock, tmp_path: Path) -> None:
    """A UUID in a field stays allowed on a page without an account word."""
    page = _page(clock, ["Run ID"], field=UUID)

    assert _film(page, tmp_path).path.is_file()


def test_during_runs_and_is_scanned(clock: FakeClock, tmp_path: Path) -> None:
    """The page is scanned after `during`, and the hold time starts after it."""
    page = _page(clock, ["schoon"])
    events: list[str] = []
    page.screencast.stop.side_effect = lambda: events.append("stop")

    def during() -> None:
        events.append("during")
        clock.wait(1500)

    segment = _film(page, tmp_path, during=during)

    assert events == ["during", "stop"]
    assert segment.seconds == pytest.approx(3.8, abs=0.01)

    page = _page(clock, ["schoon", "10.0.0.1"])
    with pytest.raises(SecretLeakError):
        _film(page, tmp_path, during=lambda: None)


def test_value_inside_pause_stops_film(clock: FakeClock, tmp_path: Path) -> None:
    """A value that shows and disappears while `during` pauses is seen."""
    page = _page(clock, ["schoon", "schoon", "10.0.0.1", "schoon"])
    screen = FilmScreen(page, SecretGuard({}), tmp_path)

    with pytest.raises(SecretLeakError, match="ipv4 in 01 text"):
        screen.film("01", TEXTS, "gezien", during=lambda: screen.pause(3))

    assert list(tmp_path.iterdir()) == []


def test_long_pause_is_scanned(clock: FakeClock, tmp_path: Path) -> None:
    """A clean pause longer than the scan gap limit keeps the segment."""
    page = _page(clock, ["schoon"])
    screen = FilmScreen(page, SecretGuard({}), tmp_path)

    segment = screen.film("01", TEXTS, "gezien", during=lambda: screen.pause(5))

    assert segment.seconds == pytest.approx(7.3, abs=0.01)


def test_blocking_action_stops_film(clock: FakeClock, tmp_path: Path) -> None:
    """A `during` that blocks longer than the scan gap limit is not kept."""
    page = _page(clock, ["schoon"])

    with pytest.raises(ScanGapError, match="01 was not scanned for more than 2 s"):
        _film(page, tmp_path, during=lambda: clock.wait(2100))

    assert list(tmp_path.iterdir()) == []


def test_pause_needs_a_segment(tmp_path: Path) -> None:
    """Pausing outside a segment is an error."""
    page = create_autospec(Page, instance=True)

    with pytest.raises(RuntimeError, match="no segment"):
        FilmScreen(page, SecretGuard({}), tmp_path).pause(1)


@pytest.mark.parametrize(
    ("words", "error", "match"),
    [
        ((("a@example.org",), "gezien"), SecretLeakError, "email in 01 subtitle"),
        ((("Stap een.",), "op 10.0.0.1"), SecretLeakError, "ipv4 in 01 check"),
        ((("x" * 50,), "gezien"), SubtitleError, "does not fit"),
    ],
    ids=["private-text", "private-check", "wrap"],
)
def test_bad_words_are_not_filmed(
    clock: FakeClock, tmp_path: Path, words: tuple[tuple[str, ...], str], error: type[Exception], match: str
) -> None:
    """A subtitle or check that cannot be used stops before the screencast starts."""
    page = _page(clock, ["schoon"])

    with pytest.raises(error, match=match):
        FilmScreen(page, SecretGuard({}), tmp_path).film("01", *words)

    page.screencast.start.assert_not_called()


def test_missed_last_scan_is_retried(clock: FakeClock, tmp_path: Path) -> None:
    """A scan that fails at the end is repeated, and its finding counts."""
    destroyed = PlaywrightError("Execution context was destroyed")
    page = _page(clock, ["schoon"] * 6 + [destroyed, "10.0.0.1"])

    with pytest.raises(SecretLeakError, match="ipv4") as caught:
        _film(page, tmp_path)

    assert not isinstance(caught.value, ScanGapError)


def test_unscanned_end_stops_film(clock: FakeClock, tmp_path: Path) -> None:
    """A page that cannot be scanned at the end is not kept."""
    page = _page(clock, ["schoon", PlaywrightError("Execution context was destroyed")])

    with pytest.raises(SecretLeakError, match="01 was not scanned for more than 2 s"):
        _film(page, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_failing_action_removes_file(clock: FakeClock, tmp_path: Path) -> None:
    """An error while filming removes the unfinished file."""
    page = _page(clock, ["schoon"])

    def during() -> None:
        msg = "click failed"
        raise PlaywrightError(msg)

    with pytest.raises(PlaywrightError, match="click failed"):
        _film(page, tmp_path, during=during)

    assert list(tmp_path.iterdir()) == []
    page.screencast.stop.assert_called_once_with()


def test_long_subtitle_is_not_filmed(clock: FakeClock, tmp_path: Path) -> None:
    """A subtitle above the maximum stops before the screencast starts."""
    page = _page(clock, ["schoon"])

    with pytest.raises(SubtitleError):
        FilmScreen(page, SecretGuard({}), tmp_path).film("01", ("woord " * 30,), "gezien")

    page.screencast.start.assert_not_called()


def test_terminal_shows_command(tmp_path: Path) -> None:
    """The terminal page holds the command and its escaped output."""
    page = create_autospec(Page, instance=True)

    FilmScreen(page, SecretGuard({}), tmp_path).show_terminal("just demo", "<ok>")

    document = page.set_content.call_args.args[0]
    assert "$ just demo" in document
    assert "&lt;ok&gt;" in document


def test_highlight_draws_a_ring(tmp_path: Path) -> None:
    """The first matching element gets an outline and no text."""
    page = create_autospec(Page, instance=True)
    locator = create_autospec(Locator, instance=True)
    page.locator.return_value = locator

    FilmScreen(page, SecretGuard({}), tmp_path).highlight("#row")

    page.locator.assert_called_once_with("#row")
    script = locator.first.evaluate.call_args.args[0]
    assert "outline" in script
    assert "textContent" not in script
    assert "innerHTML" not in script
