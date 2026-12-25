# SPDX-License-Identifier: MPL-2.0
import importlib

import dagster as dg
import pytest
from pydantic import ValidationError

from srdp.lineage.sensor import LINEAGE_SENSOR_NAME


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


def test_lineage_sensor_runs_by_default(minimal_env):
    """The daemon ticks the lineage sensor on SUCCESS without a UI step."""
    sensor = _load_defs().resolve_sensor_def(LINEAGE_SENSOR_NAME)
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
    # Dagster exposes no public run_status; only the daemon evaluation applies the filter.
    assert sensor._run_status == dg.DagsterRunStatus.SUCCESS


def test_definitions_need_marquez_url(minimal_env, monkeypatch):
    """Without MARQUEZ_URL the code location does not load and the error names it."""
    monkeypatch.delenv("MARQUEZ_URL")
    with pytest.raises(ValidationError, match="url"):
        _load_defs()
