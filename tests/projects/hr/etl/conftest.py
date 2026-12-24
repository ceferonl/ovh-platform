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
from tests.projects.hr.etl.cdc_events import EventLog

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
    """The event log of the fake CDC topics and a run of every asset of pad D over it."""

    log: EventLog
    run: Callable[[], dg.ExecuteInProcessResult]


@pytest.fixture
def pad_d(ducklake_settings, monkeypatch):
    """The pad D definitions against a fresh DuckLake and ODS, reading the CDC topics from an event log."""
    monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("HR_CDC_USERNAME", "cdc-reader")
    monkeypatch.setenv("HR_CDC_PASSWORD", "synthetic")
    log = EventLog()

    def open_consumer(_settings: CdcSettings, group_id: str) -> FakeConsumer:
        assert group_id == "hr-cdc-bronze"
        return log.consumer()

    monkeypatch.setattr("srdp.cdc.kafka_consumer", open_consumer)
    defs = importlib.reload(importlib.import_module("etl.definitions")).defs

    def run() -> dg.ExecuteInProcessResult:
        return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)

    return PadD(log=log, run=run)
