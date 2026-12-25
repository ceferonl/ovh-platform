"""Read the components of a hub environment, and match its links with routes."""

import os
import re

import pytest

from srdp.hub.catalog import Component
from srdp.hub.config import HubSettings


def hub_active(environment: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> frozenset[Component]:
    """Return the active components that the hub reads from these environment variables."""
    for name in [name for name in os.environ if name.upper().startswith("HUB_")]:
        monkeypatch.delenv(name)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    return HubSettings().active()


def serves(rule: str, host: str, path: str, domain: str) -> bool:
    """Tell whether a Traefik router rule matches the address of a link on this domain."""
    rule = re.sub(r"!PathPrefix\(`[^`]*`\)", "", rule)
    if f"Host(`{host}`)" not in rule:
        return False
    prefixes = re.findall(r"Path(?:Prefix)?\(`([^`]*)`\)", rule)
    # A link to a path of the bare domain needs its own router, because the hub answers the rest of that domain.
    if host == domain and path:
        return path in prefixes
    return not prefixes or any((path or "/").startswith(prefix) for prefix in prefixes)
