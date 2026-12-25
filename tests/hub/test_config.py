import os

import pytest
from pydantic import ValidationError

from srdp.hub.catalog import Component
from srdp.hub.config import HubSettings


@pytest.fixture(autouse=True)
def hub_environment(monkeypatch):
    """Only HUB_DOMAIN is set."""
    for key in list(os.environ):
        if key.upper().startswith("HUB_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HUB_DOMAIN", "example.test")


def test_components_come_from_environment(monkeypatch):
    monkeypatch.setenv("HUB_COMPONENTS__DAGSTER", "true")
    monkeypatch.setenv("HUB_COMPONENTS__MARIMO", "false")

    assert HubSettings().active() == {Component.DAGSTER}


@pytest.mark.parametrize(
    ("profiles", "expected"),
    [
        ("iceberg,s3,monitoring", {Component.GRAFANA}),
        ("openmetadata", {Component.OPENMETADATA}),
        ("iceberg, monitoring", {Component.GRAFANA}),
        ("unknown", set()),
        ("", set()),
    ],
)
def test_profiles_turn_components_on(monkeypatch, profiles, expected):
    monkeypatch.setenv("HUB_PROFILES", profiles)

    assert HubSettings().active() == expected


def test_name_has_a_default():
    assert HubSettings().name == "Dataplatform"


@pytest.mark.parametrize("name", ["", "x" * 61])
def test_bad_name_is_refused(monkeypatch, name):
    monkeypatch.setenv("HUB_NAME", name)

    with pytest.raises(ValidationError, match="name"):
        HubSettings()


def test_unknown_component_is_refused(monkeypatch):
    """A typo in a component key stops the start and names the key."""
    monkeypatch.setenv("HUB_COMPONENTS__DAGSTR", "true")

    with pytest.raises(ValidationError, match="dagstr"):
        HubSettings()


@pytest.mark.parametrize("domain", ["", "a b", "x.nl/pad", 'x.nl"><script>', "https://x.nl", "x.nl\n"])
def test_bad_domain_is_refused(monkeypatch, domain):
    monkeypatch.setenv("HUB_DOMAIN", domain)

    with pytest.raises(ValidationError, match="domain"):
        HubSettings()
