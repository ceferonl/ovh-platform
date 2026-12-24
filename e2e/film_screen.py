"""Film one browser page without captions and scan every picture for secrets and private data."""

import logging
import time
from collections.abc import Callable
from pathlib import Path

from film import FilmSegment
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from record import (
    MS_PER_SECOND,
    SCAN_INTERVAL_MS,
    SCAN_SCRIPT,
    SCREEN_TIMEOUT_MS,
    SCREENCAST_SIZE,
    ScreenText,
    raise_findings,
)
from recording_plan import SEGMENT_TAIL_SECONDS, terminal_page
from secret_guard import Finding, SecretGuard, SecretLeakError, private_findings
from subtitles import hold_seconds

logger = logging.getLogger(__name__)

RING_SCRIPT = "(element) => { element.style.outline = '4px solid #F27A21'; element.style.outlineOffset = '2px'; }"


class FilmScreen:
    """Films segments of one page into the scenes folder."""

    def __init__(self, page: Page, guard: SecretGuard, scenes_dir: Path) -> None:
        """Store the page, the guard and the scenes folder."""
        self._page = page
        self._guard = guard
        self._scenes_dir = scenes_dir

    def film(
        self, name: str, texts: tuple[str, ...], check: str, during: Callable[[], None] | None = None
    ) -> FilmSegment:
        """Film one segment that lasts long enough for its subtitles.

        The page is scanned at the start, every `SCAN_INTERVAL_MS` and at the end.
        The hold time starts after `during`. Any error removes the segment file.

        Args:
            name: File name without extension.
            texts: Subtitle texts of the segment.
            check: What the segment shows, for the report.
            during: Action on the page while it is filmed.

        Returns:
            The segment with its filmed length.

        Raises:
            SubtitleError: A subtitle lasts too long.
            SecretLeakError: A scan found a secret or private data, or the end could not be scanned.
        """
        hold = hold_seconds(texts) + SEGMENT_TAIL_SECONDS
        path = self._scenes_dir / f"{name}.webm"
        screencast = self._page.screencast
        self._page.bring_to_front()
        try:
            screencast.start(path=str(path), size=SCREENCAST_SIZE)
            started = time.monotonic()
            try:
                self._scan(name)
                if during is not None:
                    during()
                self._hold(hold, name)
                seconds = time.monotonic() - started
            finally:
                screencast.stop()
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return FilmSegment(path=path, seconds=seconds, texts=texts, check=check)

    def show_terminal(self, command: str, output: str) -> None:
        """Show a command and its output as a local page.

        Args:
            command: Command line, shown as typed.
            output: Output of the command.
        """
        self._page.goto("about:blank", timeout=SCREEN_TIMEOUT_MS)
        self._page.set_content(terminal_page(command, output), timeout=SCREEN_TIMEOUT_MS)

    def highlight(self, selector: str) -> None:
        """Draw a ring around the first element that matches the selector."""
        self._page.locator(selector).first.evaluate(RING_SCRIPT, timeout=SCREEN_TIMEOUT_MS)

    def _hold(self, seconds: float, name: str) -> None:
        deadline = time.monotonic() + seconds
        while True:
            complete = self._scan(name)
            now = time.monotonic()
            if complete and now >= deadline:
                return
            if now >= deadline + SCREEN_TIMEOUT_MS / MS_PER_SECOND:
                msg = f"segment {name} has no complete scan at its end"
                raise SecretLeakError(msg)
            left_ms = (deadline - now) * MS_PER_SECOND
            self._page.wait_for_timeout(min(SCAN_INTERVAL_MS, left_ms) if left_ms > 0 else SCAN_INTERVAL_MS)

    def _scan(self, name: str) -> bool:
        """Scan the text and fields of every frame, and return False when a frame could not be read."""
        complete = True
        for frame in self._page.frames:
            try:
                raw = frame.evaluate(SCAN_SCRIPT)
            except PlaywrightError:
                logger.info("%s: a frame navigated during a scan.", name)
                complete = False
                continue
            shown = ScreenText.model_validate(raw)
            findings = self._find(shown.text, f"{name} text")
            for value in shown.inputs:
                findings.extend(self._find(value, f"{name} field"))
            raise_findings(findings)
        return complete

    def _find(self, text: str, place: str) -> list[Finding]:
        return [*self._guard.scan(text, place), *private_findings(text, place)]
