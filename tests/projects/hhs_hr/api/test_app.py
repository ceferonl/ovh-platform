# SPDX-License-Identifier: MPL-2.0
"""Tests of the hhs-hr API entry point."""

import importlib
import sys

import pytest
from pydantic import ValidationError

SETTINGS_ENV = ("HHS_OEAPI_ISSUER", "HHS_OEAPI_PROJECT_ID", "HHS_OEAPI_JWKS_URL")
CLOSED_PORT = "1"


@pytest.fixture
def fresh_import(monkeypatch):
    """Import `api.app` anew, with no OEAPI settings in the environment."""
    for name in SETTINGS_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ODS_PG_USER", "ods_reader")
    monkeypatch.setenv("ODS_PG_PASSWORD", "synthetic")
    monkeypatch.delitem(sys.modules, "api.app", raising=False)
    return lambda: importlib.import_module("api.app")


def test_missing_setting_stops_the_app(fresh_import, monkeypatch):
    """Without HHS_OEAPI_JWKS_URL the app module does not load."""
    monkeypatch.setenv("HHS_OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("HHS_OEAPI_PROJECT_ID", "project-1")
    with pytest.raises(ValidationError):
        fresh_import()


def test_app_mounts_the_oeapi_routes(fresh_import, monkeypatch):
    """With every setting the OpenAPI document lists the OEAPI and core routes."""
    monkeypatch.setenv("HHS_OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("HHS_OEAPI_PROJECT_ID", "project-1")
    monkeypatch.setenv("HHS_OEAPI_JWKS_URL", "https://auth.example.test/oauth/v2/keys")
    paths = set(fresh_import().app.openapi()["paths"])
    assert {"/persons", "/persons/{person_id}", "/organisations", "/organisations/{organisation_id}"} <= paths
    assert "/catalog/tables" in paths


def test_app_starts_without_ods(fresh_import, monkeypatch):
    """With the ODS port closed the app module still loads, because the pool is built on the first request."""
    monkeypatch.setenv("HHS_OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("HHS_OEAPI_PROJECT_ID", "project-1")
    monkeypatch.setenv("HHS_OEAPI_JWKS_URL", "https://auth.example.test/oauth/v2/keys")
    monkeypatch.setenv("ODS_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("ODS_PG_PORT", CLOSED_PORT)
    assert fresh_import().app is not None
