# SPDX-License-Identifier: MPL-2.0
import dagster as dg

from etl.quarantine import QUARANTINE_ASSETS
from srdp.quarantine import CHECK_NAME

ENTITIES = ["person", "organisation", "employment"]


def test_assets_cover_three_entities() -> None:
    """Each entity has an asset with one check and the silver rejected table as only upstream."""
    assert {key for asset in QUARANTINE_ASSETS for key in asset.keys} == {
        dg.AssetKey(["quarantine", f"hr_{entity}"]) for entity in ENTITIES
    }
    for asset, entity in zip(QUARANTINE_ASSETS, ENTITIES, strict=True):
        assert [check.name for check in asset.check_keys] == [CHECK_NAME]
        assert asset.keys_by_input_name == {"rejected": dg.AssetKey(["silver", f"hr_{entity}_rejected"])}
