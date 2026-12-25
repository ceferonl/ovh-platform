"""Film one browser page without captions and scan every picture for secrets and private data."""

import time
from collections.abc import Callable
from pathlib import Path

from film import FilmSegment
from playwright.sync_api import Page
from record import MS_PER_SECOND, SCAN_INTERVAL_MS, SCREEN_TIMEOUT_MS, SCREENCAST_SIZE, scan_frame
from recording_plan import SEGMENT_TAIL_SECONDS, terminal_page
from secret_guard import Finding, SecretGuard, SecretLeakError, private_findings, raise_findings
from subtitles import hold_seconds, wrap_cue

MAX_SCAN_GAP_SECONDS = 2
RING_SCRIPT = "(element) => { element.style.outline = '4px solid #F27A21'; element.style.outlineOffset = '2px'; }"


class ScanGapError(SecretLeakError):
    """Too much time passed between two complete scans, so a secret could have shown unseen."""


class FilmScreen:
    """Films segments of one page into the scenes folder.

    A scan reads the text and fields of every frame and of open shadow roots.
    Closed shadow roots, images, canvases and CSS generated content are not read.
    """

    def __init__(self, page: Page, guard: SecretGuard, scenes_dir: Path) -> None:
        """Store the page, the guard and the scenes folder."""
        self._page = page
        self._guard = guard
        self._scenes_dir = scenes_dir
        self._segment = ""
        self._scanned_at = 0.0

    def film(
        self, name: str, texts: tuple[str, ...], check: str, during: Callable[[], None] | None = None
    ) -> FilmSegment:
        """Film one segment that lasts long enough for its subtitles.

        The page is scanned at the start, during `pause` and during the hold time after `during`,
        every `SCAN_INTERVAL_MS`. At most `MAX_SCAN_GAP_SECONDS` may pass between two complete scans,
        so `during` must use `pause` to wait. Any error removes the segment file.

        Args:
            name: File name without extension.
            texts: Subtitle texts of the segment.
            check: What the segment shows, for the report.
            during: Action on the page while it is filmed.

        Returns:
            The segment with its filmed length.

        Raises:
            SubtitleError: A subtitle does not fit its lines or lasts too long.
            SecretLeakError: A subtitle, the check or a scan holds a secret or private data.
            ScanGapError: The page was not scanned in time.
        """
        for text in texts:
            raise_findings(self._find(text, f"{name} subtitle"))
            wrap_cue(text)
        raise_findings(self._find(check, f"{name} check"))
        hold = hold_seconds(texts) + SEGMENT_TAIL_SECONDS
        path = self._scenes_dir / f"{name}.webm"
        screencast = self._page.screencast
        self._page.bring_to_front()
        try:
            screencast.start(path=str(path), size=SCREENCAST_SIZE)
            started = self._scanned_at = time.monotonic()
            self._segment = name
            try:
                self._scan()
                if during is not None:
                    during()
                self.pause(hold)
                seconds = time.monotonic() - started
            finally:
                self._segment = ""
                screencast.stop()
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return FilmSegment(path=path, seconds=seconds, texts=texts, check=check)

    def pause(self, seconds: float) -> None:
        """Wait while the segment is filmed, and scan every `SCAN_INTERVAL_MS`.

        Returns after a complete scan at or after the end of the time.

        Args:
            seconds: How long to wait.

        Raises:
            RuntimeError: No segment is being filmed.
            SecretLeakError: A scan found something.
            ScanGapError: The page was not scanned in time.
        """
        if not self._segment:
            msg = "pause: no segment is being filmed"
            raise RuntimeError(msg)
        deadline = time.monotonic() + seconds
        while True:
            complete = self._scan()
            left_ms = (deadline - time.monotonic()) * MS_PER_SECOND
            if complete and left_ms <= 0:
                return
            self._page.wait_for_timeout(min(SCAN_INTERVAL_MS, left_ms) if left_ms > 0 else SCAN_INTERVAL_MS)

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

    def _scan(self) -> bool:
        """Scan every frame, and return False when a frame could not be read.

        Raises:
            SecretLeakError: There is a finding.
            ScanGapError: The last complete scan is too long ago.
        """
        read = [scan_frame(frame, self._find, self._segment) for frame in self._page.frames]
        complete = all(read)
        now = time.monotonic()
        if now - self._scanned_at > MAX_SCAN_GAP_SECONDS:
            msg = f"segment {self._segment} was not scanned for more than {MAX_SCAN_GAP_SECONDS} s"
            raise ScanGapError(msg)
        if complete:
            self._scanned_at = now
        return complete

    def _find(self, text: str, place: str) -> list[Finding]:
        return [*self._guard.scan(text, place), *private_findings(text, place)]
