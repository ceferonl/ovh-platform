# SPDX-License-Identifier: MPL-2.0
"""Create the test user of the recovery test and log in with it in a browser."""

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

VIEWER_FILE = "viewer.secrets"


class LoginSettings(BaseSettings):
    """Settings of the test user and the login.

    Attributes:
        domain: The base domain of the run, so Zitadel is `auth.<domain>`.
        state_dir: The directory that holds the login of the test user.
        admin_pat: The admin token of Zitadel, only for `ensure`.
    """

    model_config = SettingsConfigDict(env_prefix="RESTORE_TEST_", hide_input_in_errors=True)

    domain: str
    state_dir: Path
    admin_pat: SecretStr = SecretStr("")


def ensure(settings: LoginSettings) -> None:
    """Create the test user, or keep it when its login is known."""
    # The caller puts e2e on PYTHONPATH, which ty does not know.
    from record_viewer import ensure_viewer  # noqa: PLC0415  # ty: ignore[import-not-found]

    with httpx.Client() as client:
        auth_url = f"https://auth.{settings.domain}"
        ensure_viewer(client, auth_url, settings.admin_pat, settings.state_dir / VIEWER_FILE)


def login(settings: LoginSettings) -> None:
    """Log in on Dagster with the test user in a new browser.

    Raises:
        LoginError: The login failed. The message holds no input.
    """
    # The caller puts e2e on PYTHONPATH and adds the recording group, which ty does not know.
    import record  # noqa: PLC0415  # ty: ignore[import-not-found]
    from playwright.sync_api import sync_playwright  # noqa: PLC0415  # ty: ignore[import-not-found]
    from record_session import load_viewer  # noqa: PLC0415  # ty: ignore[import-not-found]
    from secret_guard import check_debug_env  # noqa: PLC0415  # ty: ignore[import-not-found]

    check_debug_env(os.environ)
    viewer = load_viewer(settings.state_dir / VIEWER_FILE)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            record.login(browser.new_context(), viewer, record.Screens(settings.domain), settings.domain)
        finally:
            browser.close()


def main(argv: Sequence[str]) -> int:
    """Run one command and return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("ensure", "login"))
    command = parser.parse_args(argv).command
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # httpx logs every request URL at INFO level.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = LoginSettings()
    if command == "ensure":
        ensure(settings)
    else:
        login(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
