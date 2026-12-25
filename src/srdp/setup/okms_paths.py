"""List the Secret Manager paths of one pad C environment with their current version, without data.

Each output line is the path, a tab and the version, or the word ``absent`` when the path does not exist.
Reads ``OVH_CLIENT_ID``, ``OVH_CLIENT_SECRET``, ``OKMS_REST_ENDPOINT`` and ``OKMS_ID`` from the environment.

Run through ``just padc-secret-paths <env>``.
"""

import os
import sys
from typing import Protocol

from srdp.setup.local_secrets import LocalSecret, load_secrets
from srdp.setup.okms_secrets import (
    DHI_PATH,
    DNS_PATH,
    ENTRA_PATH,
    OPTIONAL_TOFU_PATHS,
    REQUIRED_TOFU_PATHS,
    OkmsClient,
    fetch_token,
    platform_secrets,
)

MESH_AUTH_KEY_PATH = "mesh/router-auth-key"
INTEGRATION_API_PATH = "integration/api-address"
GATEWAY_ENTRY_PATH = "integration/gateway-entry"


class VersionStore(Protocol):
    """A secret store that reports the current version of a path."""

    def current_version(self, path: str) -> int | None:
        """Return the current version, or None when the path does not exist."""
        ...


def expected_paths(specs: tuple[LocalSecret, ...]) -> tuple[str, ...]:
    """Return every Secret Manager path that the platform can own, sorted and unique.

    Args:
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The sorted paths.
    """
    platform = {f"srdp/{s.secret}" for s in platform_secrets(specs)}
    others = {DNS_PATH, ENTRA_PATH, DHI_PATH, MESH_AUTH_KEY_PATH, INTEGRATION_API_PATH, GATEWAY_ENTRY_PATH}
    return tuple(sorted(platform | others | REQUIRED_TOFU_PATHS | OPTIONAL_TOFU_PATHS))


def inventory(store: VersionStore, paths: tuple[str, ...]) -> list[str]:
    """Return one line per path with its version or ``absent``.

    Args:
        store: The version store.
        paths: The paths to list, in output order.

    Returns:
        The lines, each with the path, a tab and the version or ``absent``.
    """
    lines = []
    for path in paths:
        version = store.current_version(path)
        lines.append(f"{path}\t{'absent' if version is None else version}")
    return lines


def main(argv: list[str]) -> None:
    """Write the inventory of every expected path to stdout. Takes no arguments."""
    if argv:
        msg = f"unexpected arguments {argv}"
        raise SystemExit(msg)
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    store = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    for line in inventory(store, expected_paths(load_secrets())):
        sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
