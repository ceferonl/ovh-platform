# SPDX-License-Identifier: MPL-2.0
"""Measure one login of spike #167 with Entra ID, where a person signs in at Microsoft.

Usage: person.py <profile> [login|none], where ``none`` asks for a silent login.
"""

import json
import os
import sys
import time

from driver import LoginError, login, persons, roles
from playwright.sync_api import sync_playwright
from run import DATA

PERSON_SECONDS = 420


def main(profile: str, prompt: str | None) -> None:
    """Log in with the browser profile of one person, and report the roles and the answer of the HR API."""
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            DATA / "profiles" / profile, channel="chrome", headless=prompt == "none", locale="en-US"
        )
        try:
            result = login(context, "Microsoft", prompt=prompt, timeout=12 if prompt == "none" else PERSON_SECONDS)
        except LoginError as error:
            sys.exit(f"{profile} prompt={prompt}: no login, {error}")
        finally:
            context.close()
    token = DATA / f"token-{profile}-{int(time.time())}.json"
    with os.fdopen(os.open(token, os.O_WRONLY | os.O_CREAT, 0o600), "w") as file:
        json.dump({"access_token": result.access_token, "exp": result.claims["exp"]}, file)
    lifetime = result.claims["exp"] - result.claims["iat"]
    summary = f"roles={roles(result.claims)} persons={persons(result.access_token)} lifetime={lifetime}s"
    sys.stdout.write(f"{profile} prompt={prompt}: {summary}\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)  # noqa: PLR2004
