# SPDX-License-Identifier: MPL-2.0
import dagster as dg
import pytest

from srdp.io.dlt_ducklake import DltBronzeIOManager


def test_dlt_bronze_cannot_be_loaded() -> None:
    """Loading an asset that dlt writes raises NotImplementedError with the asset key."""
    context = dg.build_input_context(asset_key=dg.AssetKey(["bronze", "edu_course"]))
    with pytest.raises(NotImplementedError, match="edu_course"):
        DltBronzeIOManager().load_input(context)
