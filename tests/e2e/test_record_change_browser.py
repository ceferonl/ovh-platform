"""Tests of the GitHub pages of video 3 on local copies, skipped when Chromium is not installed."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from change_plan import Comment, PullRequest
from platform_plan import PlatformCheckError
from playwright.sync_api import Browser, BrowserContext, Route
from playwright.sync_api import Error as PlaywrightError
from record_change import ADDED_LINE, DIFF_FILE, MERGED_HEADER, MERGED_LABEL, WebPart, comment_part, show_part
from record_platform import browser_context
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import Studio, film_browser, open_stage

URL = "https://example.test/pull/7"
LOCAL_TIMEOUT_MS = 3000
# A part of the anonymous page of GitHub, with an address outside the parts that the video shows.
PAGE = """<!doctype html><body>
<div role="dialog">Accept cookies</div><p>somebody@example.test</p>
<div data-component="PageHeader"><h1>feat: interval</h1>
  <span data-component="StateLabel" data-status="pullMerged">Merged</span></div>
<div data-component="PageHeader"><span data-component="StateLabel" data-status="pullMerged">Merged</span></div>
<div class="file" data-tagsearch-path="other.tf"><table>
  <tr><td class="blob-code blob-code-addition">interval: 10m</td></tr></table></div>
<div class="file" data-tagsearch-path="envs/dev/main.tf"><div class="sticky-file-header">envs/dev/main.tf</div><table>
  <tr><td class="blob-code blob-code-context">git_url        = var.git_url</td></tr>
  <tr><td class="blob-code blob-code-deletion">sync_interval  = "5m"</td></tr>
  <tr><td class="blob-code blob-code-addition"><span>sync_interval</span>  = <span>"1m"</span></td></tr>
</table></div>
<div id="issuecomment-1"><div class="timeline-comment"><h3>somebody</h3>
  <div class="comment-body"><p>atlantis apply -d envs/dev</p></div></div></div>
</body>"""
MAIN_FILE = DIFF_FILE.format(path="envs/dev/main.tf")


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Studio]:
    """Give a browser, with short waits."""
    monkeypatch.setattr("record_platform.SETTLE_MS", 100)
    monkeypatch.setattr("record_platform.SCREEN_TIMEOUT_MS", LOCAL_TIMEOUT_MS)
    monkeypatch.setattr("film_screen.hold_seconds", lambda _texts: 0)
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))
    try:
        with film_browser() as browser:
            yield Studio(browser, SecretGuard({}), tmp_path, meta, datetime.now(tz=UTC))
    except PlaywrightError:
        pytest.skip("Chromium is not installed")


def _serve(route: Route) -> None:
    if route.request.url == URL:
        route.fulfill(status=200, content_type="text/html", body=PAGE)
    else:
        route.abort()


def _context(browser: Browser) -> BrowserContext:
    context = browser_context(browser)
    context.route("**/*", _serve)
    return context


def test_only_the_named_file_shows(studio: Studio) -> None:
    """The other files, the banner and the address are gone, so the scan of the whole page passes."""
    page, camera = stage = open_stage(studio, _context(studio.browser))
    line = ADDED_LINE.format(text='sync_interval = "1m"')

    show_part(stage, WebPart(URL, MAIN_FILE, line))
    segment = camera.film("diff-1", ("Dit is een voorstel.",), "diff")

    shown = page.locator("body").inner_text()
    assert shown.split() == [
        "envs/dev/main.tf",
        *("git_url", "=", "var.git_url"),
        *("sync_interval", "=", '"5m"'),
        *("sync_interval", "=", '"1m"'),
    ]
    assert page.locator(line).evaluate("(row) => row.style.outlineStyle") == "solid"
    assert segment.path.stat().st_size > 0


def test_only_the_named_comment_shows(studio: Studio) -> None:
    """The comment shows with its author, and the ring is around the text that the subtitle names."""
    stage = open_stage(studio, _context(studio.browser))
    moment = datetime(2027, 1, 15, 8, tzinfo=UTC)
    pull = PullRequest(html_url=URL, created_at=moment, merged_at=None, merge_commit_sha=None)
    comment = Comment.model_validate({"id": 1, "user": {"login": "somebody"}, "created_at": moment, "body": ""})

    show_part(stage, comment_part(pull, comment, "atlantis apply"))

    assert stage.page.locator("body").inner_text().split() == ["somebody", "atlantis", "apply", "-d", "envs/dev"]
    assert stage.page.locator("p").evaluate("(line) => line.style.outlineStyle") == "solid"


def test_merged_label_shows_once(studio: Studio) -> None:
    """The second header, which GitHub shows after scrolling, does not count."""
    stage = open_stage(studio, _context(studio.browser))

    show_part(stage, WebPart(URL, MERGED_HEADER, MERGED_LABEL))

    assert stage.page.locator("body").inner_text().split() == ["feat:", "interval", "Merged"]


def test_other_number_of_lines_is_refused(studio: Studio) -> None:
    """The subtitle names two lines and the file has one."""
    stage = open_stage(studio, _context(studio.browser))
    part = WebPart(URL, MAIN_FILE, ADDED_LINE.format(text="sync_interval"), count=2)

    with pytest.raises(PlatformCheckError, match="shows 1 lines for this scene, expected 2"):
        show_part(stage, part)


def test_line_of_another_file_does_not_count(studio: Studio) -> None:
    """An added line counts only in the file that the scene shows."""
    stage = open_stage(studio, _context(studio.browser))

    with pytest.raises(PlaywrightError, match="Timeout"):
        show_part(stage, WebPart(URL, MAIN_FILE, ADDED_LINE.format(text="interval: 10m")))
