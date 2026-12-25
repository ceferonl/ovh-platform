"""The check of the ODS against Gold and the selection of the ODS assets."""

import dagster as dg
import polars as pl

from srdp.ods.assets import ODS_IO_MANAGER_KEY, ods_asset_keys, ods_check
from srdp.ods.tables import OdsTable


def test_ods_check_uses_given_tables() -> None:
    """A changed row in the one given table fails the check and names that entity."""
    tables = {"course": OdsTable(name="edu_course", key="course_id", columns=("course_id", "title"))}
    gold = pl.DataFrame({"course_id": ["c1"], "title": ["Algebra"], "is_current": [True]})
    ods = pl.DataFrame({"course_id": ["c1"], "title": ["Changed"]})

    result = ods_check({"course": gold}, {"course": ods}, tables)

    assert not result.passed
    assert result.metadata["mismatched"].value == "course"


def test_ods_asset_keys_selects_by_io_manager() -> None:
    """Only the asset with the ODS IO manager key is selected."""

    @dg.asset(key="gold_ods", io_manager_key=ODS_IO_MANAGER_KEY)
    def gold_ods() -> None: ...

    @dg.asset(key=["gold", "hr_employee"])
    def gold_employee() -> None: ...

    assert ods_asset_keys([gold_ods, gold_employee]) == {dg.AssetKey("gold_ods")}
