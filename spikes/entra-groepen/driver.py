# SPDX-License-Identifier: MPL-2.0
"""Browser driver of spike #167: log in through Login V2 and call the HR API with the token."""

import base64
import hashlib
import json
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import NamedTuple
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from playwright.sync_api import Browser, BrowserContext, Page
from playwright.sync_api import Error as PlaywrightError
from run import REDIRECT, STATE, ZITADEL, admin, call, trust

API = "http://127.0.0.1:8169"
FAILED = re.compile("login error|could not register|can.t be reached", re.IGNORECASE)
STUB_STATE = STATE.parent / "stub-state.json"
SHOTS = STATE.parent / "shots"


class LoginError(Exception):
    """The login stopped before the redirect to the client."""


class Login(NamedTuple):
    """Tokens of one login."""

    access_token: str
    claims: dict
    screens: list[str]


def stub(login: str, groups: dict[str, list[str]], disabled: tuple[str, ...] = ()) -> None:
    """Set the user, the groups and the disabled users of the stub IdP."""
    STUB_STATE.write_text(json.dumps({"login": login, "groups": groups, "disabled": list(disabled)}))


def decode(token: str) -> dict:
    """Read the payload of a JWT."""
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def new_context(browser: Browser) -> BrowserContext:
    """Return a browser profile without sessions."""
    return browser.new_context(ignore_https_errors=False, locale="en-US")


def fill_username(page: Page, username: str) -> None:
    """Fill in an empty user name field at Microsoft, and leave the password to the person."""
    field = page.locator("input[name=loginfmt]")
    with suppress(PlaywrightError):
        if field.count() == 1 and field.is_visible() and not field.input_value(timeout=500):
            field.fill(username, timeout=1000)
            page.get_by_role("button", name="Next").click(timeout=1000)


def login(
    context: BrowserContext, idp: str, prompt: str | None = None, timeout: float = 12, username: str | None = None
) -> Login:
    """Run an authorization code flow with PKCE and choose the IdP on the login screen when it shows."""
    ids = json.loads(STATE.read_text())
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    scope = f"openid profile urn:zitadel:iam:org:project:id:{ids['project']}:aud urn:zitadel:iam:org:projects:roles"
    query = {
        "client_id": ids["client"], "redirect_uri": REDIRECT, "response_type": "code", "scope": scope,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "x",
    }  # fmt: skip
    if prompt:
        query["prompt"] = prompt
    page = context.new_page()
    hit: list[str] = []
    page.on("request", lambda r: hit.append(r.url) if r.url.startswith(REDIRECT) else None)
    screens: list[str] = []
    trail: list[str] = []
    page.on("request", lambda r: trail.append(r.url.split("?")[0]) if r.is_navigation_request() else None)
    # Nothing listens on the redirect URI, so the last navigation of a silent login fails.
    with suppress(PlaywrightError):
        page.goto(f"{ZITADEL}/oauth/v2/authorize?{urlencode(query)}")
    deadline = time.monotonic() + timeout
    while not hit and time.monotonic() < deadline:
        if not (
            username and page.url.split("?")[0].endswith("/complete-registration")
        ):  # The person types a name there.
            step(page, idp, screens)
        if username and page.url.startswith("https://login.microsoftonline.com/"):
            fill_username(page, username)
        page.wait_for_timeout(250)
        if not hit and page.get_by_text(FAILED).count():
            break
    if not hit:
        if page.url.startswith(ZITADEL):  # A screen of Microsoft can show a password or an MFA code.
            SHOTS.mkdir(exist_ok=True)
            page.screenshot(path=str(SHOTS / "stuck.png"))
        text = " | ".join(page.locator("body").inner_text().split("\n"))[:400]
        page.close()
        msg = f"{trail[-3:]}: {text}"
        raise LoginError(msg)
    page.close()
    answer = parse_qs(urlparse(hit[0]).query)
    if "code" not in answer:
        raise LoginError(str(answer))
    code = answer["code"][0]
    form = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": ids["client"], "code_verifier": verifier,
    }  # fmt: skip
    response = httpx.post(f"{ZITADEL}/oauth/v2/token", data=form, verify=trust())
    response.raise_for_status()
    token = response.json()["access_token"]
    return Login(token, decode(token), screens)


def step(page: Page, idp: str, screens: list[str]) -> None:
    """Press the one button that moves a Zitadel screen forward, and leave the screens of the IdP alone."""
    if not page.url.startswith(ZITADEL):
        return
    path = urlparse(page.url).path
    if not screens or screens[-1] != path:
        screens.append(path)
    for name in (idp, "Continue"):
        button = page.get_by_role("button", name=name, exact=False)
        if button.count() == 1 and button.is_visible() and button.is_enabled():
            button.click()
            page.wait_for_timeout(500)
            return


def roles(claims: dict) -> list[str]:
    """Role keys of the project claim."""
    project = json.loads(STATE.read_text())["project"]
    return sorted(claims.get(f"urn:zitadel:iam:org:project:{project}:roles") or {})


def persons(token: str) -> int:
    """Status of GET /persons with the token."""
    return httpx.get(f"{API}/persons", headers={"Authorization": f"Bearer {token}"}, timeout=20).status_code


@contextmanager
def token_lifetime(seconds: int) -> Iterator[None]:
    """Shorten the lifetime of new access tokens in the spike Zitadel."""
    path = "/admin/v1/settings/oidc"
    with admin() as client:
        before = call(client, "GET", path)["settings"]
        names = ("accessTokenLifetime", "idTokenLifetime", "refreshTokenIdleExpiration", "refreshTokenExpiration")
        old = {name: before[name] for name in names}
        call(client, "PUT", path, {**old, "accessTokenLifetime": f"{seconds}s"})
        try:
            yield
        finally:
            call(client, "PUT", path, old)
