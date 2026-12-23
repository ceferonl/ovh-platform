"""Log in as the HR demo user through the Zitadel Microsoft button and check the token.

The checks run in `entra_session`. This module is the only one that imports Playwright.
"""

import logging
import os
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from urllib.parse import urlsplit

import httpx
from entra_session import (
    COMPLETE_DATA_TEXT,
    EXIT_SETTINGS,
    FIRST_LOGIN_REASON,
    STEP_CATALOG,
    STEP_ROLE,
    Check,
    EntraCheckSettings,
    EntraUser,
    StepFailedError,
    TokenPage,
    browser_env,
    check_role,
    exit_code,
    load_entra_user,
    parse_token_page,
    report_lines,
    run_steps,
    settings_failure_results,
    settings_reason,
    stuck_reason,
)
from playwright.sync_api import BrowserContext, Page, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from pydantic import ValidationError
from record import trusted_ca_home
from secret_guard import UnsafeEnvironmentError, check_debug_env

from oeapi import HTTP_OK, demo_http_client

logger = logging.getLogger(__name__)

MICROSOFT_BUTTON_NAME = "Microsoft"
MS_USER_FIELD = "input[name=loginfmt]"
MS_PASSWORD_FIELD = "input[name=passwd]"  # noqa: S105  # CSS selector, not a password
MS_PRIMARY_BUTTON = "#idSIButton9"
MS_STAY_SIGNED_IN_NO = "#idBtn_Back"
MS_STAY_SIGNED_IN_MARKER = "input[name=DontShowAgain]"
PAGE_TIMEOUT_MS = 20_000
LOGIN_TIMEOUT_SECONDS = 120
POLL_INTERVAL_MS = 500
TOKEN_PATH = "/token"  # noqa: S105  # URL path, not a password
MICROSOFT_HOST_SUFFIX = ".microsoftonline.com"
UNKNOWN_DOMAIN = "unknown"
CA_FAILED_REASON = "certutil cannot import the CA file from SSL_CERT_FILE"


def _is_token_page(url: str, api_host: str) -> bool:
    """Tell whether the URL is the `/token` page of the API host."""
    parts = urlsplit(url)
    return parts.hostname == api_host and parts.path == TOKEN_PATH


def _on_microsoft_host(url: str) -> bool:
    """Tell whether the URL is on a Microsoft login host."""
    host = urlsplit(url).hostname or ""
    return host.endswith(MICROSOFT_HOST_SUFFIX) or host == MICROSOFT_HOST_SUFFIX[1:]


def _page_title(page: Page) -> str:
    """Read the page title, or an empty string when the browser is gone."""
    try:
        return page.title()
    except PlaywrightError:
        return ""


def _stuck(page: Page | None) -> str:
    """Name the page the login got stuck on. A missing page counts as `about:blank`."""
    if page is None:
        return stuck_reason("about:blank", "")
    return stuck_reason(page.url, _page_title(page))


def _poll_until_token_page(page: Page, api_host: str) -> TokenPage:
    """Click through the Microsoft prompts until the `/token` page shows.

    Args:
        page: The browser page.
        api_host: Host name of the API.

    Returns:
        The parsed token page.

    Raises:
        StepFailedError: The page shows `Complete your data` or the deadline passes.
    """
    deadline = time.monotonic() + LOGIN_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _is_token_page(page.url, api_host):
            page.wait_for_load_state()
            return parse_token_page(page.inner_text("body"))
        if COMPLETE_DATA_TEXT in page.inner_text("body"):
            raise StepFailedError(FIRST_LOGIN_REASON)
        if page.is_visible(MS_STAY_SIGNED_IN_MARKER) and page.is_visible(MS_STAY_SIGNED_IN_NO):
            page.click(MS_STAY_SIGNED_IN_NO)
        elif _on_microsoft_host(page.url) and page.is_visible(MS_PRIMARY_BUTTON):
            page.click(MS_PRIMARY_BUTTON)
        page.wait_for_timeout(POLL_INTERVAL_MS)
    raise StepFailedError(_stuck(page))


def login_with_entra(context: BrowserContext, settings: EntraCheckSettings, user: EntraUser) -> TokenPage:
    """Sign out, log in through the Microsoft button and read the `/token` page.

    Args:
        context: The browser context.
        settings: The check settings.
        user: The Entra account.

    Returns:
        The parsed token page.

    Raises:
        StepFailedError: A page did not show or the first login is not done. The reason names host and title only.
    """
    api_host = f"api.{settings.domain}"
    page = None
    try:
        page = context.new_page()
        page.set_default_timeout(PAGE_TIMEOUT_MS)
        page.goto(f"{settings.api_url}/oauth2/sign_out")
        page.goto(f"{settings.api_url}{TOKEN_PATH}")
        page.get_by_role("button", name=MICROSOFT_BUTTON_NAME).click()
        page.fill(MS_USER_FIELD, user.user)
        page.click(MS_PRIMARY_BUTTON)
        page.fill(MS_PASSWORD_FIELD, user.password.get_secret_value())
        page.click(MS_PRIMARY_BUTTON)
        page.wait_for_selector(MS_PASSWORD_FIELD, state="hidden")
        return _poll_until_token_page(page, api_host)
    except (PlaywrightError, PlaywrightTimeoutError):
        # The cause is dropped on purpose: a Playwright error can quote the typed password.
        raise StepFailedError(_stuck(page)) from None


def catalog_check(http: httpx.Client, api_url: str) -> Callable[[str], str]:
    """Build the step that calls `GET /catalog/tables` with the token.

    Args:
        http: The HTTP client.
        api_url: Base URL of the API.

    Returns:
        An action that takes the token and gives the reason for the report.
    """

    def action(token: str) -> str:
        try:
            response = http.get(f"{api_url}/catalog/tables", headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as err:
            raise StepFailedError(type(err).__name__) from None
        if response.status_code != HTTP_OK:
            msg = f"status {response.status_code}"
            raise StepFailedError(msg)
        return f"status {HTTP_OK}"

    return action


def _report_settings_failure(reason: str) -> int:
    """Log the report of a settings failure and give the exit code."""
    domain = os.environ.get("SRDP_DOMAIN") or UNKNOWN_DOMAIN
    for line in report_lines(settings_failure_results(reason), domain, EXIT_SETTINGS):
        logger.info("%s", line)
    return EXIT_SETTINGS


def main() -> int:
    """Run the check and log the report.

    Returns:
        The exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        check_debug_env(os.environ)
        settings = EntraCheckSettings()
        user = load_entra_user(settings.entra_user_file)
    except (UnsafeEnvironmentError, ValidationError, FileNotFoundError, PermissionError, KeyError, ValueError) as err:
        return _report_settings_failure(settings_reason(err))
    with ExitStack() as stack:
        try:
            home = stack.enter_context(trusted_ca_home(settings.ca_file)) if settings.ca_file is not None else None
        except RuntimeError:
            return _report_settings_failure(CA_FAILED_REASON)
        playwright = stack.enter_context(sync_playwright())
        http = stack.enter_context(demo_http_client())
        browser = playwright.chromium.launch(headless=True, env=browser_env(home, os.environ))
        try:
            context = browser.new_context()
            checks = [
                Check(STEP_ROLE, lambda token: check_role(token, settings.project_id)),
                Check(STEP_CATALOG, catalog_check(http, settings.api_url)),
            ]
            results = run_steps(lambda: login_with_entra(context, settings, user), user.user, checks)
        finally:
            browser.close()
    code = exit_code(results)
    for line in report_lines(results, settings.domain, code):
        logger.info("%s", line)
    return code


if __name__ == "__main__":
    sys.exit(main())
