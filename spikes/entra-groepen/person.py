# SPDX-License-Identifier: MPL-2.0
"""Measure one login of spike #167 with Entra ID, where a person signs in at Microsoft.

Usage: person.py <profile> [login|none], where ``none`` asks for a silent login.
``ENTRA_SPIKE_USERNAME`` fills in the user name at Microsoft. The person types the password.
"""

import json
import os
import sys
import time

from driver import LoginError, login, persons, roles
from playwright.sync_api import Frame, sync_playwright
from run import DATA

PERSON_SECONDS = 1800


def report(frame: Frame) -> None:
    """Print the address of the current screen without its query."""
    if frame.parent_frame is None:
        sys.stdout.write(f"screen {frame.url.split('?')[0].split('#')[0]}\n")
        sys.stdout.flush()


def main(profile: str, prompt: str | None) -> None:
    """Log in with the browser profile of one person, and report the roles and the answer of the HR API."""
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            DATA / "profiles" / profile, channel="chrome", headless=prompt == "none", locale="en-US"
        )
        context.on("page", lambda page: page.on("framenavigated", report))
        try:
            timeout = 12 if prompt == "none" else PERSON_SECONDS
            result = login(context, "Microsoft", prompt, timeout, os.environ.get("ENTRA_SPIKE_USERNAME"))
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
