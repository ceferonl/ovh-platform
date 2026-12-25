# SPDX-License-Identifier: MPL-2.0
import dagster as dg
import pytest
from pydantic import ValidationError
from tests.delivery.fakes import ROUTE

from srdp.delivery.model import DeliveryEvent, DeliveryLineageSettings, delivery_metadata, make_delivery_assets

EXAMPLE = """{
  "asset_key": ["edu", "roster_delivery"],
  "source_ce_id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/roster",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "file_name": "roster-3417c8a5-1430-48af-badb-9518dc7ccccb.csv",
  "changed_since": "2026-12-22T08:00:12.000000Z",
  "max_modified_at": "2026-12-22T08:09:41.123456Z",
  "replay": false,
  "row_count": 1
}"""
EXAMPLE_NULL_SINCE = EXAMPLE.replace('"2026-12-22T08:00:12.000000Z"', "null")
EXAMPLE_EXTRA = EXAMPLE.replace('"row_count": 1', '"row_count": 1, "extra": true')
EXAMPLE_NAIVE = EXAMPLE.replace("2026-12-22T08:09:41.123456Z", "2026-12-22T08:09:41.123456")
SETTINGS = DeliveryLineageSettings(
    sftp_lineage_namespace="sftp://receiver.example.test:2222",
    oeapi_lineage_namespace="https://api.example.test",
)


def test_first_delivery_has_no_changed_since():
    """changed_since null is a valid full first delivery."""
    assert DeliveryEvent.model_validate_json(EXAMPLE_NULL_SINCE).changed_since is None


def test_event_refuses_unknown_field():
    """An extra field fails validation."""
    with pytest.raises(ValidationError):
        DeliveryEvent.model_validate_json(EXAMPLE_EXTRA)


def test_event_refuses_naive_time():
    """A time without timezone fails validation."""
    with pytest.raises(ValidationError):
        DeliveryEvent.model_validate_json(EXAMPLE_NAIVE)


def test_metadata_uses_prefix():
    """With prefix edu the keys are edu/ce_id to edu/replay, and dagster/row_count stays."""
    meta = delivery_metadata(DeliveryEvent.model_validate_json(EXAMPLE), "edu")

    assert list(meta) == [
        "edu/ce_id",
        "edu/run_id",
        "edu/file_name",
        "edu/changed_since",
        "edu/max_modified_at",
        "edu/replay",
        "dagster/row_count",
    ]


def test_metadata_null_changed_since():
    """A first delivery gives a null changed_since."""
    meta = delivery_metadata(DeliveryEvent.model_validate_json(EXAMPLE_NULL_SINCE), "edu")
    assert meta["edu/changed_since"] == dg.MetadataValue.null()


def test_assets_follow_the_route():
    """The API asset depends on the upstream asset and the delivery on the API asset."""
    api, delivery = make_delivery_assets(ROUTE, SETTINGS)

    assert (api.key, delivery.key) == (ROUTE.api_asset_key, ROUTE.delivery_asset_key)
    assert [d.asset_key for d in api.deps] == [ROUTE.upstream_asset_key]
    assert [d.asset_key for d in delivery.deps] == [ROUTE.api_asset_key]
    assert api.metadata == {"openlineage/namespace": "https://api.example.test", "openlineage/name": "/students"}
    assert delivery.metadata == {
        "openlineage/namespace": "sftp://receiver.example.test:2222",
        "openlineage/name": "/upload/edu",
    }
