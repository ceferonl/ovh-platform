# SPDX-License-Identifier: MPL-2.0
"""The report on a real Iceberg warehouse, see ``just iceberg-probe-test``."""

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

import duckdb
import polars as pl
import pytest
from polars.testing import assert_frame_equal
from report.data import Report, load_report, platinum_versions, read_fte_per_ou

from srdp.io.iceberg import LakeRegisterError

if TYPE_CHECKING:
    from tests.lakekeeper import IcebergLake

pytestmark = pytest.mark.lakekeeper

REGISTER = 'ducklake._lake."platinum__fte_per_ou"'
SCHEMA = {
    "reference_date": pl.Date,
    "org_unit_id": pl.String,
    "org_unit_name": pl.String,
    "hierarchy_level": pl.Int32,
    "parent_org_unit_id": pl.String,
    "active_employees": pl.Int64,
    "total_fte": pl.Decimal(38, 4),
}


def _fte_per_ou(total_fte: str, day: int = 4) -> pl.DataFrame:
    """Build the root unit and one faculty with the same total."""
    reference_date, total = date(2027, 1, day), Decimal(total_fte)
    rows = [
        (reference_date, "DH", "Hogeschool", 0, None, 3, total),
        (reference_date, "TEC", "Techniek", 1, "DH", 3, total),
    ]
    return pl.DataFrame(rows, schema=SCHEMA, orient="row")


@pytest.fixture
def conn(iceberg_lake: "IcebergLake"):
    """A connection of the writer."""
    with iceberg_lake.writer.connect(writer=True) as connection:
        yield connection


def _write(lake: "IcebergLake", conn: duckdb.DuckDBPyConnection, *frames: pl.DataFrame) -> None:
    """Write each frame to platinum.fte_per_ou the way the IO manager does."""
    lake.writer.ensure_schema(conn, "platinum")
    for frame in frames:
        conn.register("_data", frame)
        lake.writer.replace_table(conn, "ducklake.platinum.fte_per_ou", "_data")


def _report(lake: "IcebergLake") -> Report:
    """Load the report with the login of the reader."""
    with lake.reader.connect() as reader:
        return load_report(lake.reader, reader)


def test_report_skips_intermediate_snapshot(iceberg_lake, conn):
    """An overwrite that makes two snapshots counts as one version (r1-f4)."""
    before, after = _fte_per_ou("10.0"), _fte_per_ou("10.4")
    _write(iceberg_lake, conn, before, after)

    [(snapshots,)] = conn.execute("SELECT count(*) FROM iceberg_snapshots(ducklake.platinum.fte_per_ou)").fetchall()
    assert snapshots == 3
    with iceberg_lake.reader.connect() as reader:
        frames = [read_fte_per_ou(reader, version) for version in platinum_versions(iceberg_lake.reader, reader)]
    assert len(frames) == 2
    assert_frame_equal(frames[0], after)
    assert_frame_equal(frames[1], before)
    assert _report(iceberg_lake).totals.previous_total_fte == Decimal("10.0")


def test_report_finds_previous_differing(iceberg_lake, conn):
    """platinum_versions plus previous_differing find the earlier fte_per_ou (AC 4)."""
    # The run of a later day without a change must not hide the difference.
    _write(iceberg_lake, conn, _fte_per_ou("9.0"), _fte_per_ou("10.0"), _fte_per_ou("10.4"), _fte_per_ou("10.4", day=5))
    versions = platinum_versions(iceberg_lake.writer, conn)

    report = _report(iceberg_lake)

    assert report.totals.previous_version == versions[2]
    assert report.totals.previous_total_fte == Decimal("10.0")
    assert report.rows["total_fte_change"].to_list() == [Decimal("0.4"), Decimal("0.4")]


def test_report_without_the_latest_version(iceberg_lake, conn):
    """When the register misses the current state, the report still compares with the version just before it."""
    _write(iceberg_lake, conn, _fte_per_ou("9.0"), _fte_per_ou("10.0"))
    conn.execute(f"ALTER TABLE {REGISTER} RENAME COLUMN recorded_at TO broken")
    with pytest.raises(LakeRegisterError):
        _write(iceberg_lake, conn, _fte_per_ou("10.4"))
    conn.execute(f"ALTER TABLE {REGISTER} RENAME COLUMN broken TO recorded_at")

    report = _report(iceberg_lake)

    assert report.totals.total_fte == Decimal("10.4")
    assert report.totals.previous_total_fte == Decimal("10.0")
