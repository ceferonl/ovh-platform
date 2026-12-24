# SPDX-License-Identifier: MPL-2.0
import dagster as dg
import pytest
from pydantic import ValidationError

from etl.gold_ods import ODS_ASSET_KEY
from etl.uc3 import (
    API_ASSET_KEY,
    make_uc3_assets,
)
from srdp.delivery.model import Uc3DeliveryEvent, Uc3LineageSettings, delivery_metadata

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
EXAMPLE_NULL_SINCE = EXAMPLE.replace('"2026-12-22T08:00:12.000000Z"', "null")
EXAMPLE_EXTRA = EXAMPLE.replace('"row_count": 1', '"row_count": 1, "extra": true')
EXAMPLE_NAIVE = EXAMPLE.replace("2026-12-22T08:09:41.123456Z", "2026-12-22T08:09:41.123456")
SETTINGS = Uc3LineageSettings(
    sftp_lineage_namespace="sftp://uc3-sftp-receiver:2222",
    oeapi_lineage_namespace="https://api.example.test",
)


def test_event_parses_spec_example():
    """The JSON of spec 10.2 parses into Uc3DeliveryEvent."""
    event = Uc3DeliveryEvent.model_validate_json(EXAMPLE)
    assert (event.row_count, event.replay) == (1, False)


def test_first_delivery_has_no_changed_since():
    """changed_since null is a valid full first delivery."""
    assert Uc3DeliveryEvent.model_validate_json(EXAMPLE_NULL_SINCE).changed_since is None


def test_event_refuses_unknown_field():
    """An extra field fails validation."""
    with pytest.raises(ValidationError):
        Uc3DeliveryEvent.model_validate_json(EXAMPLE_EXTRA)


def test_event_refuses_naive_time():
    """A time without timezone fails validation."""
    with pytest.raises(ValidationError):
        Uc3DeliveryEvent.model_validate_json(EXAMPLE_NAIVE)


def test_metadata_keeps_gold_ce_id():
    """delivery_metadata gives the seven keys, with the ce_id of the gold event."""
    meta = delivery_metadata(Uc3DeliveryEvent.model_validate_json(EXAMPLE))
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


def test_metadata_null_changed_since():
    """A first delivery gives a null changed_since."""
    meta = delivery_metadata(Uc3DeliveryEvent.model_validate_json(EXAMPLE_NULL_SINCE))
    assert meta["uc3/changed_since"] == dg.MetadataValue.null()


def test_assets_chain_ods_api_delivery():
    """The API asset depends on gold_ods and the delivery on the API asset."""
    api, delivery = make_uc3_assets(SETTINGS)
    assert [d.asset_key for d in api.deps] == [ODS_ASSET_KEY]
    assert [d.asset_key for d in delivery.deps] == [API_ASSET_KEY]
    assert api.metadata == {"openlineage/namespace": "https://api.example.test", "openlineage/name": "/persons"}
    assert delivery.metadata == {
        "openlineage/namespace": "sftp://uc3-sftp-receiver:2222",
        "openlineage/name": "/upload/hr",
    }
