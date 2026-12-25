"""The check of the ODS against Gold."""

import polars as pl

from srdp.ods.assets import ods_check
from srdp.ods.tables import OdsTable


def test_ods_check_uses_given_tables() -> None:
    """A changed row in the one given table fails the check and names that entity."""
    tables = {"course": OdsTable(name="edu_course", key="course_id", columns=("course_id", "title"))}
    gold = pl.DataFrame({"course_id": ["c1"], "title": ["Algebra"], "is_current": [True]})
    ods = pl.DataFrame({"course_id": ["c1"], "title": ["Changed"]})

    result = ods_check({"course": gold}, {"course": ods}, tables)

    assert not result.passed
    assert result.metadata["mismatched"].value == "course"
