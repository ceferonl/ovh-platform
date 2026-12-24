# SPDX-License-Identifier: MPL-2.0
import importlib
import json
from collections.abc import Iterator
from datetime import datetime

import dagster as dg
import pytest
from pydantic import ValidationError
from tests.events.fakes import FakeProducer, ProducerFactory, success_context
from tests.lake_connection import connect_lake

from etl.location import EVENT_SOURCE
from srdp.events.model import GoldEventSettings
from srdp.events.sensor import GOLD_EVENT_SENSOR_NAME, make_gold_event_sensor


def _load_defs() -> dg.Definitions:
    return importlib.reload(importlib.import_module("etl.definitions")).defs


@pytest.fixture
def instance() -> Iterator[dg.DagsterInstance]:
    """An ephemeral Dagster instance."""
    with dg.instance_for_test() as test_instance:
        yield test_instance


@pytest.fixture
def settings() -> GoldEventSettings:
    """Kafka settings from the synthetic ``GOLD_EVENTS_*`` variables."""
    return GoldEventSettings()


@pytest.fixture
def factory(monkeypatch) -> ProducerFactory:
    """A fake producer factory in place of ``kafka_producer``."""
    fake = ProducerFactory(FakeProducer())
    monkeypatch.setattr("srdp.events.sensor.kafka_producer", fake)
    return fake


def test_gold_event_sensor_runs_by_default(minimal_env):
    """The daemon ticks the gold event sensor on SUCCESS without a UI step."""
    sensor = _load_defs().resolve_sensor_def(GOLD_EVENT_SENSOR_NAME)
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
    # Dagster exposes no public run_status; only the daemon evaluation applies the filter.
    assert sensor._run_status == dg.DagsterRunStatus.SUCCESS


def test_definitions_need_gold_events(minimal_env, monkeypatch):
    """Without GOLD_EVENTS_PASSWORD the code location does not load and the error names it."""
    monkeypatch.delenv("GOLD_EVENTS_PASSWORD")
    with pytest.raises(ValidationError, match="password"):
        _load_defs()


def test_no_event_sensor_without_broker(minimal_env, monkeypatch):
    """Without GOLD_EVENTS_* variables, as in the chart, the definitions load without the gold event sensor."""
    for name in ("BOOTSTRAP_SERVERS", "USERNAME", "PASSWORD"):
        monkeypatch.delenv(f"GOLD_EVENTS_{name}")
    assert GOLD_EVENT_SENSOR_NAME not in {sensor.name for sensor in _load_defs().sensors}


def test_chain_event_matches_gold_watermark(settings, factory, instance, chain_defs, ducklake_settings):
    """A chain run gives three gold events; hr_employee carries the table's max modified_at."""
    context = success_context(instance, list(chain_defs.assets), chain_defs.resources)

    make_gold_event_sensor(settings, EVENT_SOURCE)(context)

    values = {call.key: json.loads(call.value) for call in factory.producer.calls}
    assert {call.headers["ce_source"] for call in factory.producer.calls} == {"/srdp/hr"}
    assert sorted(values) == [b"gold/hr_contract", b"gold/hr_employee", b"gold/hr_organisation"]
    with connect_lake(ducklake_settings) as conn:
        latest = conn.execute("SELECT max(modified_at) FROM ducklake.gold.hr_employee").fetchall()[0][0]
    published = values[b"gold/hr_employee"]["max_modified_at"]
    assert datetime.fromisoformat(published) == latest
