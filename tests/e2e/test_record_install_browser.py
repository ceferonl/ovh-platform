"""Tests of the stages with a login on local copies of the pages, skipped when Chromium is not installed."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Route
from playwright.sync_api import Error as PlaywrightError
from record_install import InstallFilm, InstallSettings
from record_platform import browser_context
from record_session import LoginError
from recording_plan import RecordingMeta
from secret_guard import SecretGuard, SecretLeakError
from stage_recorder import Studio, film_browser

from srdp.hub.catalog import Component
from srdp.hub.page import render_page

DOMAIN = "10.0.0.1.nip.io"
RUN_ID = "11111111-2222-3333-4444-555555555555"
LOCAL_TIMEOUT_MS = 3000
LOGIN_PAGE = f"""<h1>Welkom</h1><input name="loginName" placeholder="Loginnaam">
<script>
const field = document.querySelector("input");
field.addEventListener("keydown", (event) => {{
  if (event.key !== "Enter") return;
  if (field.name === "password") {{
    document.cookie = "session=synthetic-session; domain=.{DOMAIN}; path=/";
    location.reload();
  }}
  field.name = "password";
  field.value = "";
}});
</script>"""
RUNS_PAGE = f"""<h1>chain_job</h1><table><tr class="RunsFeedRow_rowGrid__a1b2">
<td><a href="/runs/{RUN_ID}">11111111</a></td><td>Success</td></tr></table>"""


def _serve(route: Route) -> None:
    """Answer like the platform: a login page until the session cookie is there."""
    url = route.request.url
    if not url.startswith((f"https://{DOMAIN}/", f"https://dagster.{DOMAIN}/")):
        route.abort()
        return
    hub = render_page("Dataplatform", DOMAIN, frozenset(Component))
    page = RUNS_PAGE if "dagster" in url else hub
    signed_in = "session=" in route.request.all_headers().get("cookie", "")
    route.fulfill(status=200, content_type="text/html", body=page if signed_in else LOGIN_PAGE)


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Studio]:
    """Give a browser that gets the local copies, with short waits."""

    def local_context(browser: Browser) -> BrowserContext:
        context = browser_context(browser)
        context.route("**/*", _serve)
        context.set_default_timeout(LOCAL_TIMEOUT_MS)
        return context

    monkeypatch.setattr("record_install.browser_context", local_context)
    monkeypatch.setattr("record_install.newest_run", lambda _page, _dagster: RUN_ID)
    monkeypatch.setattr("film_screen.hold_seconds", lambda _texts: 0)
    monkeypatch.setattr("record_platform.SETTLE_MS", 100)
    meta = RecordingMeta(environment="OVHcloud", commit="abc1234", recorded_on=date(2027, 1, 14))
    try:
        with film_browser() as browser:
            yield Studio(browser, SecretGuard({"domain": DOMAIN}), tmp_path, meta, datetime.now(tz=UTC))
    except PlaywrightError:
        pytest.skip("Chromium is not installed")


@pytest.fixture
def film(tmp_path: Path) -> InstallFilm:
    viewer = tmp_path / "demo-viewer.secrets"
    viewer.write_text("VIEWER_LOGIN_NAME=demo-viewer\nVIEWER_PASSWORD=synthetic\n")
    viewer.chmod(0o600)
    return InstallFilm(InstallSettings(domain=DOMAIN, viewer_file=viewer), lambda _argv: "")


def test_login_films_field_cut_and_hub(film: InstallFilm, studio: Studio) -> None:
    """The guest sees the login page, and the signed-in user sees the hub."""
    segments = film.login(studio)

    assert [segment.path.name for segment in segments] == ["login-1.webm", "cut-1.webm", "hub-1.webm"]
    assert all(segment.path.stat().st_size > 0 for segment in segments)


def test_chain_films_the_run_row(film: InstallFilm, studio: Studio) -> None:
    """The row of the newest run shows its status."""
    [segment] = film.chain(studio)

    assert segment.path.stat().st_size > 0
    assert segment.check == "run: the newest chain_job ended with success"


def test_domain_on_a_page_stops_the_stage(film: InstallFilm, studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    """A login page that shows the address of the platform is not kept."""
    monkeypatch.setattr(f"{__name__}.LOGIN_PAGE", LOGIN_PAGE.replace("Welkom", f"auth.{DOMAIN}"))

    with pytest.raises(SecretLeakError, match="domain in login-1 text"):
        film.login(studio)

    assert list(studio.folder.glob("*.webm")) == []


def test_failed_login_names_the_folder(
    film: InstallFilm, studio: Studio, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The error names the folder of the login file of this platform, and not its address."""
    monkeypatch.setattr(f"{__name__}.LOGIN_PAGE", "<h1>Onderhoud</h1>")

    with pytest.raises(LoginError, match=f"in {tmp_path}$") as caught:
        film.login(studio)

    assert DOMAIN not in str(caught.value)
