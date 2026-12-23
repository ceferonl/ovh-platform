# SPDX-License-Identifier: MPL-2.0
"""Spike #167: the role hr-reader follows a group of the upstream IdP.

The login tests need the running spike stack, see spikes/entra-groepen/README.md.
"""

import hashlib
import hmac
import importlib
import os
import secrets
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from pydantic import SecretStr

SPIKE = Path(__file__).resolve().parents[2] / "spikes" / "entra-groepen"
KEY = "test-signing-key"
GROUP = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
SHORT_LIFETIME_SECONDS = 20
live = pytest.mark.skipif(os.environ.get("SRDP_SPIKE_ENTRA") != "1", reason="needs the running spike stack")


def load(name: str) -> ModuleType:
    """Import a script of the spike."""
    sys.path.insert(0, str(SPIKE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(SPIKE))


@pytest.fixture(scope="module")
def webhook() -> ModuleType:
    """The webhook module."""
    return load("webhook")


def sign(body: bytes, stamp: int, key: str = KEY) -> str:
    """Sign a body as Zitadel does."""
    return f"t={stamp},v1={hmac.new(key.encode(), f'{stamp}.'.encode() + body, hashlib.sha256).hexdigest()}"


def test_signature_accepts_zitadel_format(webhook) -> None:
    """A fresh signature with the right key passes."""
    assert webhook.verify_signature(b"{}", sign(b"{}", 1000), KEY, 1000.0)


@pytest.mark.parametrize(
    "header",
    ["", "t=1000", sign(b"{}", 1000, "other"), sign(b"{} ", 1000), sign(b"{}", 600), "t=x,v1=00"],
    ids=["missing", "unsigned", "wrong-key", "other-body", "too-old", "bad-time"],
)
def test_signature_refuses(webhook, header: str) -> None:
    """A missing, wrong or old signature is refused."""
    assert not webhook.verify_signature(b"{}", header, KEY, 1000.0)


def test_roles_follow_groups_of_environment(webhook) -> None:
    """The same user gets another result under the mapping of another environment."""
    groups = frozenset({GROUP})
    assert webhook.target_roles(frozenset(), groups, {GROUP: "hr-reader"}) == {"hr-reader"}
    assert webhook.target_roles(frozenset(), groups, {OTHER: "hr-reader"}) == frozenset()


def test_unmapped_role_stays(webhook) -> None:
    """A role outside the mapping stays, a mapped role without its group goes."""
    current = frozenset({"hr-reader", "steward"})
    assert webhook.target_roles(current, frozenset(), {GROUP: "hr-reader"}) == {"steward"}


@pytest.mark.parametrize("claims", [{"_claim_names": {"groups": "src1"}}, {"hasgroups": True}])
def test_overage_is_not_an_empty_list(webhook, claims) -> None:
    """The overage claims of Entra ID raise instead of reading as no groups."""
    with pytest.raises(webhook.OverageError):
        webhook.groups_of(claims)


@pytest.mark.parametrize(
    "intent",
    [{"userId": "someone-else"}, {}],
    ids=["linked-to-other-user", "no-link"],
)
def test_intent_of_other_user_is_refused(webhook, intent) -> None:
    """An intent that does not belong to the user of the session gives no id_token."""
    info = {"idpId": "idp", "userId": "external", "oauth": {"idToken": "x"}}

    def answer(request: httpx.Request) -> httpx.Response:
        body = {"result": []} if "links" in request.url.path else {**intent, "idpInformation": info}
        return httpx.Response(200, json=body)

    settings = webhook.WebhookSettings(
        zitadel_url="https://z", ca_bundle="", token=SecretStr("t"), signing_key=SecretStr(KEY),
        project_id="p", group_roles={},
    )  # fmt: skip
    sync = webhook.RoleSync(settings, httpx.Client(transport=httpx.MockTransport(answer), base_url="https://z"))
    with pytest.raises(PermissionError):
        sync.id_token("intent", "token", "user")


@pytest.fixture(scope="module")
def driver() -> ModuleType:
    """The browser driver."""
    return load("driver")


@pytest.fixture(scope="module")
def browser() -> Iterator:
    """Headless Chrome."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome", headless=True)
        yield chrome
        chrome.close()


@pytest.fixture
def user() -> str:
    """A new stub user."""
    return f"u-{secrets.token_hex(3)}"


@pytest.fixture
def context(driver, browser) -> Iterator:
    """A browser profile without sessions."""
    profile = driver.new_context(browser)
    yield profile
    profile.close()


@live
def test_member_gets_role_on_first_login(driver, context, user: str) -> None:
    """A group member gets hr-reader and 200, on the first and on the second login."""
    driver.stub(user, {user: [OTHER, GROUP]})
    for _ in range(2):
        result = driver.login(context, "Stub", prompt="login")
        assert driver.roles(result.claims) == ["hr-reader"]
        assert driver.persons(result.access_token) == httpx.codes.OK


@live
def test_non_member_gets_403(driver, context, user: str) -> None:
    """A user outside the group gets no role and 403."""
    driver.stub(user, {user: [OTHER]})
    result = driver.login(context, "Stub")
    assert driver.roles(result.claims) == []
    assert driver.persons(result.access_token) == httpx.codes.FORBIDDEN


@live
def test_role_goes_after_new_upstream_login(driver, context, user: str) -> None:
    """After leaving the group the role stays in a silent login, and goes at the next upstream login."""
    driver.stub(user, {user: [GROUP]})
    old = driver.login(context, "Stub")
    driver.stub(user, {user: []})
    silent = driver.login(context, "Stub", prompt="none")
    assert driver.roles(silent.claims) == ["hr-reader"]
    fresh = driver.login(context, "Stub", prompt="login")
    assert driver.roles(fresh.claims) == []
    assert driver.persons(fresh.access_token) == httpx.codes.FORBIDDEN
    assert driver.persons(old.access_token) == httpx.codes.OK


@live
def test_disabled_account_keeps_session(driver, context, user: str) -> None:
    """A disabled upstream account keeps its Zitadel session, and cannot log in upstream again."""
    driver.stub(user, {user: [GROUP]})
    driver.login(context, "Stub")
    driver.stub(user, {user: [GROUP]}, disabled=(user,))
    assert driver.roles(driver.login(context, "Stub", prompt="none").claims) == ["hr-reader"]
    with pytest.raises(driver.LoginError):
        driver.login(context, "Stub", prompt="login", timeout=6)


@live
def test_overage_gives_no_role(driver, context, user: str) -> None:
    """A member of 201 groups gets no role, because the token does not list the groups."""
    driver.stub(user, {user: [GROUP, *(f"group-{n}" for n in range(200))]})
    result = driver.login(context, "Stub")
    assert driver.roles(result.claims) == []


@live
def test_old_token_works_until_exp(driver, context, user: str) -> None:
    """A token gives 200 until exp and 401 after it."""
    driver.stub(user, {user: [GROUP]})
    with driver.token_lifetime(SHORT_LIFETIME_SECONDS):
        result = driver.login(context, "Stub")
    driver.stub(user, {user: []})
    driver.login(context, "Stub", prompt="login")
    assert result.claims["exp"] - result.claims["iat"] == SHORT_LIFETIME_SECONDS
    assert driver.persons(result.access_token) == httpx.codes.OK
    time.sleep(max(0, result.claims["exp"] - time.time()) + 1)
    assert driver.persons(result.access_token) == httpx.codes.UNAUTHORIZED
