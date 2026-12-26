# SPDX-License-Identifier: MPL-2.0
"""Tests for the fixed names and settings of UC3."""

import dagster as dg
import pytest
from pydantic import ValidationError

from etl.gold_ods import ODS_ASSET_KEY
from etl.uc3 import UC3_ROUTE, uc3_event_settings, uc3_lineage_settings
from srdp.delivery.delivery_sensor import make_delivery_sensor
from srdp.delivery.lineage_sensor import make_delivery_lineage_sensor
from srdp.delivery.model import DeliveryEvent, DeliveryLineageSettings, delivery_metadata, make_delivery_assets

EXAMPLE = """{
  "asset_key": ["uc3", "hr_csv_delivery"],
  "source_ce_id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "file_name": "hr-medewerkers-3417c8a5-1430-48af-badb-9518dc7ccccb.csv",
  "changed_since": "2026-12-22T08:00:12.000000Z",
  "max_modified_at": "2026-12-22T08:09:41.123456Z",
  "replay": false,
  "row_count": 1
}"""
SETTINGS = DeliveryLineageSettings(
    sftp_lineage_namespace="sftp://uc3-sftp-receiver:2222",
    oeapi_lineage_namespace="https://api.example.test",
)


def test_uc3_route_is_fixed():
    """The names that a running stack depends on never change."""
    assert UC3_ROUTE.model_dump() == {
        "topic": "srdp.uc3.delivered",
        "subject": "uc3/hr_csv_delivery",
        "consumer_group": "uc3-delivery-sensor",
        "metadata_prefix": "uc3",
        "upstream_asset_key": ODS_ASSET_KEY,
        "api_asset_key": dg.AssetKey(["oeapi", "oeapi_persons"]),
        "delivery_asset_key": dg.AssetKey(["uc3", "hr_csv_delivery"]),
        "api_dataset_name": "/persons",
        "delivery_dataset_name": "/upload/hr",
        "delivery_sensor_name": "uc3_delivery_sensor",
        "lineage_sensor_name": "uc3_lineage_sensor",
    }


def test_uc3_sensors_keep_their_names():
    """The two sensors of the route carry the names that Dagster stored their cursors under."""
    delivery = make_delivery_sensor(UC3_ROUTE, lambda: pytest.fail("no tick"))
    lineage = make_delivery_lineage_sensor(UC3_ROUTE, lambda _event: None, "ducklake")

    assert (delivery.name, lineage.name) == ("uc3_delivery_sensor", "uc3_lineage_sensor")


def test_event_parses_spec_example():
    """The example JSON of #98 parses into DeliveryEvent."""
    event = DeliveryEvent.model_validate_json(EXAMPLE)
    assert (event.row_count, event.replay) == (1, False)


def test_metadata_keeps_gold_ce_id():
    """delivery_metadata gives the seven keys, with the ce_id of the gold event."""
    meta = delivery_metadata(DeliveryEvent.model_validate_json(EXAMPLE), UC3_ROUTE.metadata_prefix)
    assert set(meta) == {
        "uc3/ce_id",
        "uc3/run_id",
        "uc3/file_name",
        "uc3/changed_since",
        "uc3/max_modified_at",
        "uc3/replay",
        "dagster/row_count",
    }
    assert meta["uc3/ce_id"] == dg.MetadataValue.text("3417c8a5-1430-48af-badb-9518dc7ccccb:gold/hr_employee")
    assert meta["uc3/max_modified_at"] == dg.MetadataValue.text("2026-12-22T08:09:41.123456Z")
    assert meta["uc3/replay"] == dg.MetadataValue.bool(False)
    assert meta["dagster/row_count"] == dg.MetadataValue.int(1)


def test_assets_chain_ods_api_delivery():
    """The API asset depends on gold_ods and the delivery on the API asset."""
    api, delivery = make_delivery_assets(UC3_ROUTE, SETTINGS)
    assert [d.asset_key for d in api.deps] == [ODS_ASSET_KEY]
    assert [d.asset_key for d in delivery.deps] == [UC3_ROUTE.api_asset_key]
    assert api.metadata == {"openlineage/namespace": "https://api.example.test", "openlineage/name": "/persons"}
    assert delivery.metadata == {
        "openlineage/namespace": "sftp://uc3-sftp-receiver:2222",
        "openlineage/name": "/upload/hr",
    }


def test_uc3_settings_read_their_prefix(monkeypatch):
    """The lineage settings read UC3_* and the event settings read UC3_EVENTS_*."""
    monkeypatch.setenv("UC3_SFTP_LINEAGE_NAMESPACE", "sftp://a")
    monkeypatch.setenv("UC3_OEAPI_LINEAGE_NAMESPACE", "https://b")
    monkeypatch.setenv("UC3_EVENTS_BOOTSTRAP_SERVERS", "kafka:9092")
    monkeypatch.setenv("UC3_EVENTS_USERNAME", "uc3")
    monkeypatch.setenv("UC3_EVENTS_PASSWORD", "synthetic-password")

    lineage, events = uc3_lineage_settings(), uc3_event_settings()

    assert (lineage.sftp_lineage_namespace, lineage.oeapi_lineage_namespace) == ("sftp://a", "https://b")
    assert (events.bootstrap_servers, events.username) == ("kafka:9092", "uc3")
    assert events.password.get_secret_value() == "synthetic-password"


def test_uc3_settings_ignore_bare_variables(monkeypatch):
    """Every required field as a variable without prefix still gives a ValidationError."""
    for name in ("SFTP_LINEAGE_NAMESPACE", "OEAPI_LINEAGE_NAMESPACE", "BOOTSTRAP_SERVERS", "USERNAME", "PASSWORD"):
        monkeypatch.setenv(name, "bare")

    for settings in (uc3_lineage_settings, uc3_event_settings):
        with pytest.raises(ValidationError):
            settings()
