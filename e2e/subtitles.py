"""Subtitle timing, line wrapping, SubRip text and limits table of the demo video."""

import textwrap
from collections.abc import Sequence
from typing import Self

from pydantic import BaseModel, model_validator

WORDS_PER_SECOND = 2.5
SPOKEN_CHARS_PER_SECOND = 13
STEP_PAUSE_SECONDS = 0.5
MAX_CHARS_PER_SECOND = 17
MAX_LINES = 2
MAX_LINE_CHARS = 42
MIN_CUE_SECONDS = 1
MAX_CUE_SECONDS = 7
# SubRip times have millisecond precision.
TIME_TOLERANCE_SECONDS = 0.001


class SubtitleError(ValueError):
    """A subtitle does not fit the reading limits or its segment."""


class Cue(BaseModel, frozen=True):
    """One subtitle with its start and end in seconds of the video."""

    text: str
    start: float
    end: float

    @model_validator(mode="after")
    def _ends_after_start(self) -> Self:
        if self.end <= self.start:
            msg = f"cue end {self.end} is not after start {self.start}"
            raise ValueError(msg)
        return self


class Narration(BaseModel, frozen=True):
    """Length of one filmed segment and the subtitle texts shown in it."""

    seconds: float
    texts: tuple[str, ...]


def _spoken_seconds(text: str) -> float:
    return max(len(text.split()) / WORDS_PER_SECOND, len(text) / SPOKEN_CHARS_PER_SECOND)


def cue_seconds(text: str) -> float:
    """Calculate how long a subtitle stays on screen.

    Args:
        text: Subtitle text. Spaces count as characters.

    Returns:
        Spoken time plus the step pause, at least `MIN_CUE_SECONDS`.

    Raises:
        SubtitleError: The duration is above `MAX_CUE_SECONDS`.
    """
    seconds = max(_spoken_seconds(text) + STEP_PAUSE_SECONDS, MIN_CUE_SECONDS)
    if seconds > MAX_CUE_SECONDS:
        msg = f"subtitle needs {seconds:.1f} s, maximum is {MAX_CUE_SECONDS} s: {text!r}"
        raise SubtitleError(msg)
    return seconds


def wrap_cue(text: str) -> str:
    """Break a subtitle into lines.

    Args:
        text: Subtitle text.

    Returns:
        At most `MAX_LINES` lines of at most `MAX_LINE_CHARS` characters, joined with newlines.

    Raises:
        SubtitleError: The text is empty, holds a word longer than a line or needs more lines.
    """
    lines = textwrap.wrap(text, MAX_LINE_CHARS, break_long_words=False, break_on_hyphens=False)
    if not 1 <= len(lines) <= MAX_LINES or any(len(line) > MAX_LINE_CHARS for line in lines):
        msg = f"subtitle does not fit {MAX_LINES} lines of {MAX_LINE_CHARS} characters: {text!r}"
        raise SubtitleError(msg)
    return "\n".join(lines)


def hold_seconds(texts: Sequence[str]) -> float:
    """Calculate how long a segment must last to show its subtitles.

    Args:
        texts: Subtitle texts of the segment.

    Returns:
        Sum of the subtitle durations.

    Raises:
        SubtitleError: A subtitle lasts too long.
    """
    return sum(cue_seconds(text) for text in texts)


def place_cues(segments: Sequence[Narration]) -> list[Cue]:
    """Place the subtitles of consecutive segments on the video timeline.

    Args:
        segments: Filmed segments in video order.

    Returns:
        Cues back to back from the start of their segment.

    Raises:
        SubtitleError: A subtitle breaks a limit or a segment is shorter than its subtitles.
    """
    cues: list[Cue] = []
    segment_start = 0.0
    for segment in segments:
        needed = hold_seconds(segment.texts)
        if needed > segment.seconds:
            msg = f"segment of {segment.seconds} s is shorter than its subtitles of {needed:.1f} s: {segment.texts}"
            raise SubtitleError(msg)
        start = segment_start
        for text in segment.texts:
            wrap_cue(text)
            end = start + cue_seconds(text)
            cues.append(Cue(text=text, start=start, end=end))
            start = end
        segment_start += segment.seconds
    return cues


def _timestamp(seconds: float) -> str:
    total_seconds, millis = divmod(round(seconds * 1000), 1000)
    total_minutes, secs = divmod(total_seconds, 60)
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def render_srt(cues: Sequence[Cue]) -> str:
    """Render the cues as the content of a SubRip file.

    Args:
        cues: Cues in video order.

    Returns:
        Numbered SubRip blocks, separated by a blank line.

    Raises:
        SubtitleError: A cue text does not fit the lines.
    """
    return "\n".join(
        f"{number}\n{_timestamp(cue.start)} --> {_timestamp(cue.end)}\n{wrap_cue(cue.text)}\n"
        for number, cue in enumerate(cues, start=1)
    )


def _fits_lines(text: str) -> bool:
    try:
        wrap_cue(text)
    except SubtitleError:
        return False
    return True


def _table_row(number: int, cue: Cue) -> str:
    duration = cue.end - cue.start
    spoken = _spoken_seconds(cue.text)
    chars_per_second = len(cue.text) / duration
    fits = (
        _fits_lines(cue.text)
        and chars_per_second <= MAX_CHARS_PER_SECOND
        and MIN_CUE_SECONDS - TIME_TOLERANCE_SECONDS <= duration <= MAX_CUE_SECONDS + TIME_TOLERANCE_SECONDS
        and duration >= spoken + STEP_PAUSE_SECONDS - TIME_TOLERANCE_SECONDS
    )
    numbers = [f"{value:.1f}".replace(".", ",") for value in (duration, spoken, chars_per_second)]
    verdict = "ja" if fits else "nee"
    return f"| {number} | {numbers[0]} | {len(cue.text.split())} | {numbers[1]} | {numbers[2]} | {verdict} |\n"


def cue_table(cues: Sequence[Cue]) -> str:
    """Build a Dutch Markdown table that checks each cue against the limits.

    Args:
        cues: Cues in video order.

    Returns:
        One row per cue with number, duration, words, minimum spoken time, characters per second
        and `ja` when all limits hold, else `nee`.
    """
    header = (
        "| Nr | Duur (s) | Woorden | Minimale spreektijd (s) | Tekens per seconde | Binnen de grenzen |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
    )
    return header + "".join(_table_row(number, cue) for number, cue in enumerate(cues, start=1))
