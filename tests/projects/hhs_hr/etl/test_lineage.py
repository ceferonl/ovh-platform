# SPDX-License-Identifier: MPL-2.0
import importlib
from collections.abc import Iterator
from dataclasses import dataclass

import dagster as dg
import pytest
from pydantic import ValidationError

from etl.lineage import LINEAGE_SENSOR_NAME, LineageSettings, make_lineage_sensor

URL = "http://marquez.invalid:5000"


@dataclass
class SuccessContext:
    """A run-status sensor context of one successful synthetic run."""

    run_id: str
    context: dg.RunStatusSensorContext


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


@pytest.fixture
def success_context() -> Iterator[SuccessContext]:
    """Sensor context of a successful run of one synthetic asset."""

    @dg.asset
    def synthetic_asset() -> int:
        return 1

    with dg.instance_for_test() as instance:
        result = dg.materialize([synthetic_asset], instance=instance)
        record = instance.get_records_for_run(result.run_id, of_type=dg.DagsterEventType.RUN_SUCCESS).records[0]
        context = dg.build_run_status_sensor_context(
            sensor_name=LINEAGE_SENSOR_NAME,
            dagster_instance=instance,
            dagster_run=result.dagster_run,
            dagster_event=record.event_log_entry.dagster_event,
        )
        yield SuccessContext(result.run_id, context)


def test_lineage_sensor_runs_by_default(minimal_env):
    """The daemon ticks the lineage sensor on SUCCESS without a UI step."""
    sensor = _load_defs().resolve_sensor_def(LINEAGE_SENSOR_NAME)
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
    # Dagster exposes no public run_status; only the daemon evaluation applies the filter.
    assert sensor._run_status == dg.DagsterRunStatus.SUCCESS


def test_sensor_emits_to_marquez_url(monkeypatch, success_context):
    """On a successful run the sensor passes the run and MARQUEZ_URL to the bridge."""
    calls = []
    monkeypatch.setattr(
        "etl.lineage.emit_openlineage_events",
        lambda **kwargs: calls.append((kwargs["dagster_run"].run_id, kwargs["marquez_url"])),
    )
    make_lineage_sensor(LineageSettings(url=URL))(success_context.context)
    assert calls == [(success_context.run_id, URL)]


def test_bridge_error_fails_the_tick(monkeypatch, success_context):
    """A Marquez error leaves the sensor, so the tick fails visibly."""

    def fail(**_: object) -> None:
        message = "marquez down"
        raise ConnectionError(message)

    monkeypatch.setattr("etl.lineage.emit_openlineage_events", fail)
    with pytest.raises(ConnectionError, match="marquez down"):
        make_lineage_sensor(LineageSettings(url=URL))(success_context.context)


def test_definitions_need_marquez_url(minimal_env, monkeypatch):
    """Without MARQUEZ_URL the code location does not load and the error names it."""
    monkeypatch.delenv("MARQUEZ_URL")
    with pytest.raises(ValidationError, match="url"):
        _load_defs()
