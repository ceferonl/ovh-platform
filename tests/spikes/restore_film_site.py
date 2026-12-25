"""A fake login page, API and Dagster, and a state directory, for the browser tests of the recovery test video."""

import base64
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from playwright.sync_api import Browser, BrowserContext, Route, sync_playwright
from record_platform import browser_context, launch
from rt_report import STEPS
from rt_stand import Stand
from rt_state import Phase, RunState, StateStore, write_private

DOMAIN = "rt.example.test"
RESTORE_TIME = timedelta(minutes=16)
LOSS_TIME = timedelta(minutes=4)
# Token per client ID. The first account has the role.
TOKENS = {"client-with-role": "synthetic-token-with-role", "client-without-role": "synthetic-token-without-role"}
PERSONS_PARAMS = {"affiliations": "employee", "pageSize": "10"}
PERSONS = [
    {"primaryCode": {"code": "100001"}, "displayName": "Test Persoon", "ext": {"x-ceda-hr": {"fte": 0.8}}},
    {"primaryCode": {"code": "100002"}, "displayName": "Proef Persoon", "ext": {"x-ceda-hr": {"fte": 1.0}}},
]
VIEWER_SECRETS = "VIEWER_LOGIN_NAME=synthetic-viewer\nVIEWER_PASSWORD=synthetic-viewer-login\n"
ACCOUNT_SECRETS = (
    "CLIENT_ID_WITH_ROLE=client-with-role\n"
    "CLIENT_SECRET_WITH_ROLE=synthetic-client-one\n"
    "CLIENT_ID_NO_ROLE=client-without-role\n"
    "CLIENT_SECRET_NO_ROLE=synthetic-client-two\n"
)
HTML = "text/html; charset=utf-8"
LOGIN_PAGE = """<!doctype html><title>login</title><h1>Inloggen</h1><input name="loginName"><script>
const name = document.querySelector("input");
const password = Object.assign(document.createElement("input"), { name: "password", type: "password" });
const onEnter = (field, action) => field.addEventListener("keydown", (e) => { if (e.key === "Enter") action(); });
onEnter(name, () => name.replaceWith(password));
onEnter(password, () => { location = "https://dagster.%s/?signed-in=1"; });
</script>"""
GUEST_PAGE = '<!doctype html><title>dagster</title><script>location = "https://auth.%s/ui/login"</script>'
RUNS_PAGE = """<!doctype html><title>dagster</title><h1>Runs</h1>
<div class="RunsFeedRow_rowGrid__x"><a href="/runs/run-1">run-1</a> Success</div>"""


class Site:
    """The login page, the API and Dagster of a platform that does not exist."""

    def __init__(
        self,
        ended_at: datetime,
        dagster_url: str | None = None,
        api_statuses: tuple[int, int] = (HTTPStatus.OK, HTTPStatus.FORBIDDEN),
    ) -> None:
        """Store what the site answers.

        Args:
            ended_at: End of the only run of the chain.
            dagster_url: A real Dagster that answers after the login, or None for the fake one.
            api_statuses: Status of the API for the account with the role and the account without it.
        """
        self.domain = DOMAIN
        self.ended_at = ended_at
        self.dagster_url = dagster_url
        self._status_of = dict(zip(TOKENS.values(), api_statuses, strict=True))
        self.http = httpx.Client(transport=httpx.MockTransport(self._answer))

    def open_context(self, browser: Browser) -> BrowserContext:
        """Open a browser context in the size of the video, without a login."""
        context = browser_context(browser)
        context.route(
            f"https://auth.{self.domain}/**",
            lambda route: route.fulfill(content_type=HTML, body=LOGIN_PAGE % self.domain),
        )
        context.route(f"https://dagster.{self.domain}/**", self._dagster())
        return context

    def _dagster(self) -> Callable[[Route], None]:
        """Return the route of Dagster for one context, which remembers the login."""
        signed_in = False

        def answer(route: Route) -> None:
            nonlocal signed_in
            url = urlsplit(route.request.url)
            signed_in = signed_in or url.query == "signed-in=1"
            if not signed_in:
                route.fulfill(content_type=HTML, body=GUEST_PAGE % self.domain)
            elif self.dagster_url is not None:
                path = url._replace(scheme="", netloc="").geturl()
                route.fulfill(response=route.fetch(url=f"{self.dagster_url}{path}"))
            elif url.path == "/graphql":
                route.fulfill(json=self._runs())
            else:
                route.fulfill(content_type=HTML, body=RUNS_PAGE)

        return answer

    def _runs(self) -> dict[str, object]:
        origin = {"repositoryLocationName": "hr"}
        run = {"runId": "run-1", "endTime": self.ended_at.timestamp(), "repositoryOrigin": origin}
        return {"data": {"runsOrError": {"results": [run]}}}

    def _answer(self, request: httpx.Request) -> httpx.Response:
        scheme, _, value = request.headers["Authorization"].partition(" ")
        match request.url.host, request.url.path, scheme:
            case "auth.rt.example.test", "/oauth/v2/token", "Basic":
                client_id = base64.b64decode(value).decode().partition(":")[0]
                return httpx.Response(HTTPStatus.OK, json={"access_token": TOKENS[client_id]})
            case "api.rt.example.test", "/persons", "Bearer" if dict(request.url.params) == PERSONS_PARAMS:
                status = self._status_of[value]
                return httpx.Response(status, json={"items": PERSONS} if status == HTTPStatus.OK else {})
        return httpx.Response(HTTPStatus.NOT_FOUND)


@contextmanager
def film_browser(home: Path) -> Iterator[Browser]:
    """Start the full Chromium with a home folder that it can write to; skip the test without the tools of the film."""
    with sync_playwright() as playwright:
        found = Path(playwright.chromium.executable_path).exists()
        if not (found and shutil.which("ffmpeg") and shutil.which("ffprobe")):
            pytest.skip("needs the Chromium of Playwright, ffmpeg and ffprobe")
        browser = launch(playwright.chromium, {**os.environ, "HOME": str(home)})
        try:
            yield browser
        finally:
            browser.close()


def write_state(state_dir: Path, t1: Stand, restored: Stand | None = None) -> None:
    """Write the state directory of a run whose restore ended now.

    Args:
        state_dir: The directory.
        t1: The stand at the time of the backup.
        restored: The stand after the restore, or None to write no such file.
    """
    now = datetime.now(tz=UTC)
    started = now - RESTORE_TIME
    stamps = {name: started for _, first, last in STEPS for name in (first, last)}
    stamps |= {"restore_ended": now, "cleanup_started": started - LOSS_TIME, "cleanup_ended": started}
    phase = Phase.BACKED_UP if restored is None else Phase.CHECKED
    StateStore(state_dir / "state.json").save(RunState(phase=phase, run_id="12251200", version="1.2.3", stamps=stamps))
    write_private(state_dir / "stand-t1.json", t1.model_dump_json())
    if restored is not None:
        write_private(state_dir / "stand-restored.json", restored.model_dump_json())
    write_private(state_dir / "viewer.secrets", VIEWER_SECRETS)
    write_private(state_dir / "zitadel-service-accounts-kind.secrets", ACCOUNT_SECRETS)
