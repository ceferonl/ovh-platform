# SPDX-License-Identifier: MPL-2.0
import importlib

import dagster as dg

from srdp.lineage.sensor import LINEAGE_SENSOR_NAME
from srdp.openmetadata.sensor import OPENMETADATA_SENSOR_NAME

URL = "http://openmetadata.invalid:8585"


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def test_defs_lack_sensor_when_off(minimal_env):
    """AC1: the definitions hold no OpenMetadata sensor by default."""
    names = {s.name for s in _load_defs().sensors}
    assert OPENMETADATA_SENSOR_NAME not in names
    assert LINEAGE_SENSOR_NAME in names


def test_defs_hold_sensor_when_on(minimal_env, monkeypatch):
    """With OPENMETADATA_ENABLED=true both lineage sensors are in the definitions."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", URL)
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    names = {s.name for s in _load_defs().sensors}
    assert {OPENMETADATA_SENSOR_NAME, LINEAGE_SENSOR_NAME} <= names
