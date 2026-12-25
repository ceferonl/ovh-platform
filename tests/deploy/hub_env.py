"""Read the components that the environment of a hub service turns on."""

import os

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
