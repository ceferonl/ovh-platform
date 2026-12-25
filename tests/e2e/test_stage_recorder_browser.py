"""Tests of a recording in stages with a real Chromium and ffmpeg, skipped when one of them is not installed."""

from pathlib import Path

import pytest
from film import FilmSegment
from platform_plan import PlatformScene
from playwright.sync_api import Error as PlaywrightError
from record import check_tools
from record_platform import browser_context
from recording_plan import local_page
from secret_guard import SecretLeakError
from stage_recorder import StagedVideo, StageFilm, Studio, film_browser, film_page, film_stage, finish_video, open_stage

COOKIE = "synthetic-cookie-value"


@pytest.fixture(autouse=True)
def tools() -> None:
    """Skip when the browser or a program is missing."""
    try:
        check_tools()
        with film_browser():
            pass
    except (FileNotFoundError, PlaywrightError):
        pytest.skip("Chromium, ffmpeg, certutil or git is not installed")


def _page_stage(key: str, text: str) -> StageFilm:
    """Give a stage that films one local page, signed in with a cookie."""

    def film(studio: Studio) -> list[FilmSegment]:
        context = browser_context(studio.browser)
        context.add_cookies([{"name": "session", "value": COOKIE, "url": "https://example.test"}])
        scene = PlatformScene(key=key, texts=(f"Dit is {key}.",))
        return film_page(open_stage(studio, context), scene, local_page(f"<h1>{text}</h1>"))

    return film


def _video(root: Path, second: str) -> StagedVideo:
    stages = {"first": _page_stage("een", "Eerste"), "second": _page_stage("twee", second)}
    return StagedVideo(
        name="video-test", environment="Test", limit_seconds=60, output_root=root, known={}, stages=stages
    )


def test_two_stages_become_one_video(tmp_path: Path) -> None:
    """The stages give one video with the subtitles of both and a report of each segment."""
    video = _video(tmp_path, "Tweede")
    film_stage(video, "first", retake=False)
    film_stage(video, "second", retake=False)

    path = finish_video(video)

    assert path.stat().st_size > 0
    subtitles = path.with_suffix(".srt").read_text(encoding="utf-8")
    assert subtitles.index("Dit is een.") < subtitles.index("Dit is twee.")
    assert "segment 2: twee: local page" in (path.parent / "rapport.txt").read_text(encoding="utf-8")


def test_cookie_on_the_page_stops_the_stage(tmp_path: Path) -> None:
    """A page may not show a cookie of its own browser context."""
    video = _video(tmp_path, COOKIE)
    film_stage(video, "first", retake=False)

    with pytest.raises(SecretLeakError, match="cookie:session"):
        film_stage(video, "second", retake=False)
