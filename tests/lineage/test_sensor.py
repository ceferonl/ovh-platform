# SPDX-License-Identifier: MPL-2.0
from collections.abc import Iterator
from dataclasses import dataclass

import dagster as dg
import pytest

from srdp.lineage.sensor import LINEAGE_SENSOR_NAME, LineageSettings, make_lineage_sensor

URL = "http://marquez.invalid:5000"


@dataclass
class SuccessContext:
    """A run-status sensor context of one successful synthetic run."""

    run_id: str
    context: dg.RunStatusSensorContext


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


def test_sensor_emits_to_marquez_url(monkeypatch, success_context):
    """On a successful run the sensor passes the run and MARQUEZ_URL to the bridge."""
    calls = []
    monkeypatch.setattr(
        "srdp.lineage.sensor.emit_openlineage_events",
        lambda **kwargs: calls.append((kwargs["dagster_run"].run_id, kwargs["marquez_url"])),
    )
    make_lineage_sensor(LineageSettings(url=URL))(success_context.context)
    assert calls == [(success_context.run_id, URL)]


def test_bridge_error_fails_the_tick(monkeypatch, success_context):
    """A Marquez error leaves the sensor, so the tick fails visibly."""

    def fail(**_: object) -> None:
        message = "marquez down"
        raise ConnectionError(message)

    monkeypatch.setattr("srdp.lineage.sensor.emit_openlineage_events", fail)
    with pytest.raises(ConnectionError, match="marquez down"):
        make_lineage_sensor(LineageSettings(url=URL))(success_context.context)
