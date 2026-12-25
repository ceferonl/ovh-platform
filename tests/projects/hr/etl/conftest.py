import importlib
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import NamedTuple

import dagster as dg
import polars as pl
import pytest
from tests.fakes import FakeConsumer
from tests.projects.hr.etl.cdc_events import SNAPSHOT_TS_MS, EventLog

from seed.generate import generate
from srdp.cdc import CdcSettings

TIED_LOAD_ID = "9000.1"


@pytest.fixture
def minimal_env(monkeypatch):
    """Environment that makes the code location loadable without any database."""
    monkeypatch.setenv("HR_SOURCE_DSN", "postgresql://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("ODS_PG_USER", "ods_writer")
    monkeypatch.setenv("ODS_PG_PASSWORD", "pw")


@pytest.fixture
def iceberg_env(minimal_env, monkeypatch):
    """Environment of a deploy on Iceberg; no catalog is reached."""
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    monkeypatch.setenv("ICEBERG_CATALOG_URL", "http://127.0.0.1:1/catalog")
    monkeypatch.setenv("ICEBERG_WAREHOUSE", "lake")
    monkeypatch.setenv("ICEBERG_AUTHORIZATION", "false")
    monkeypatch.setenv("ICEBERG_S3_BUCKET", "iceberg")
    monkeypatch.setenv("ICEBERG_S3_ENDPOINT", "127.0.0.1:1")
    monkeypatch.setenv("ICEBERG_S3_URL_STYLE", "path")
    monkeypatch.setenv("ICEBERG_S3_REGION", "garage")
    monkeypatch.setenv("ICEBERG_S3_KEY_ID", "key")
    monkeypatch.setenv("ICEBERG_S3_SECRET", "synthetic")


@pytest.fixture
def cdc_env(minimal_env, monkeypatch):
    """Environment of the pad D overlay, which adds the CDC assets; no broker is reached."""
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")


def with_version(
    frame: pl.DataFrame, key_column: str, key: str, changes: Mapping[str, str | Decimal | None], mutated_at: datetime
) -> pl.DataFrame:
    """Append a new bronze version of the row with `key`, with `changes` applied."""
    copy = frame.filter(pl.col(key_column) == key).tail(1)
    copy = copy.with_columns(
        *(pl.lit(value).cast(frame.schema[column]).alias(column) for column, value in changes.items()),
        pl.lit(mutated_at).cast(frame.schema["mutatiedatum"]).alias("mutatiedatum"),
        pl.lit(f"version-{uuid.uuid4().hex}").alias("_dlt_id"),
    )
    return pl.concat([frame, copy])


def with_unit_value(units: pl.DataFrame, code: str, column: str, value: str | None) -> pl.DataFrame:
    """Return the units with `column` set to `value` for the unit with `org_unit_id == code`."""
    return units.with_columns(
        pl.when(pl.col("org_unit_id") == code)
        .then(pl.lit(value, dtype=units.schema[column]))
        .otherwise(pl.col(column))
        .alias(column)
    )


def tied_version(
    frame: pl.DataFrame, key_column: str, key: str, changes: Mapping[str, str | Decimal | None]
) -> pl.DataFrame:
    """Append a bronze version of the row with `key` from a later load, with the same mutatiedatum."""
    copy = frame.filter(pl.col(key_column) == key).tail(1)
    copy = copy.with_columns(
        *(pl.lit(value).cast(frame.schema[column]).alias(column) for column, value in changes.items()),
        pl.lit(TIED_LOAD_ID).alias("_dlt_load_id"),
        pl.lit(f"tied-{uuid.uuid4().hex}").alias("_dlt_id"),
    )
    return pl.concat([frame, copy])


@pytest.fixture
def uc3_env(minimal_env, monkeypatch):
    """Environment of the pad D overlay, which adds the UC3 assets and sensors; no broker is reached."""
    monkeypatch.setenv("UC3_SFTP_LINEAGE_NAMESPACE", "sftp://uc3-sftp-receiver:2222")
    monkeypatch.setenv("UC3_OEAPI_LINEAGE_NAMESPACE", "https://api.srdp.localhost")
    monkeypatch.setenv("UC3_EVENTS_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("UC3_EVENTS_USERNAME", "lineage")
    monkeypatch.setenv("UC3_EVENTS_PASSWORD", "synthetic")


class PadD(NamedTuple):
    """The event log of the fake CDC topics and a run of every asset of pad D over it.

    ``new_generation`` returns an empty log that the runs read from then on, with offsets from 0.
    """

    log: EventLog
    run: Callable[[], dg.ExecuteInProcessResult]
    new_generation: Callable[[], EventLog]


def _materialize_definitions() -> Callable[[], dg.ExecuteInProcessResult]:
    """Reload `etl.definitions` in the current environment and return a run of all its assets."""
    defs = importlib.reload(importlib.import_module("etl.definitions")).defs
    return lambda: dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _set_cdc_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the variables of the pad D overlay; no broker is reached."""
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")


def _read_topics_from(monkeypatch: pytest.MonkeyPatch, current_log: Callable[[], EventLog]) -> None:
    """Replace the Kafka consumer of the CDC reader by one over the current event log."""

    def open_consumer(_settings: CdcSettings, group_id: str) -> FakeConsumer:
        assert group_id == "hr-cdc-bronze"
        return current_log().consumer()

    monkeypatch.setattr("srdp.cdc.kafka_consumer", open_consumer)


@pytest.fixture
def pad_d(ducklake_settings, monkeypatch):
    """The pad D definitions against a fresh DuckLake and ODS, reading the CDC topics from an event log."""
    _set_cdc_env(monkeypatch)
    logs = [EventLog()]
    _read_topics_from(monkeypatch, lambda: logs[-1])

    def new_generation() -> EventLog:
        logs.append(EventLog())
        return logs[-1]

    return PadD(log=logs[0], run=_materialize_definitions(), new_generation=new_generation)


class ModeSwitch(NamedTuple):
    """A run of pad A and a run of pad D against the same DuckLake and source."""

    run_pad_a: Callable[[], dg.ExecuteInProcessResult]
    run_pad_d: Callable[[], dg.ExecuteInProcessResult]


@pytest.fixture
def mode_switch(source_dsn, ducklake_settings, monkeypatch):
    """Switch the definitions between the seeded source and CDC topics with a snapshot of the same seed."""
    monkeypatch.setenv("HR_SOURCE_DSN", source_dsn)
    log = EventLog()
    log.snapshot(generate(), SNAPSHOT_TS_MS)
    _read_topics_from(monkeypatch, lambda: log)

    def run_pad_a() -> dg.ExecuteInProcessResult:
        monkeypatch.delenv("HR_CDC_BOOTSTRAP_SERVERS", raising=False)
        return _materialize_definitions()()

    def run_pad_d() -> dg.ExecuteInProcessResult:
        _set_cdc_env(monkeypatch)
        return _materialize_definitions()()

    return ModeSwitch(run_pad_a=run_pad_a, run_pad_d=run_pad_d)
