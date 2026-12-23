# SPDX-License-Identifier: MPL-2.0
"""Report data of `platinum.fte_per_ou` with the previous differing version from DuckLake time travel."""

import io
from collections.abc import Iterable
from datetime import date, datetime
from decimal import Decimal

import duckdb
import polars as pl
from pydantic import BaseModel, ConfigDict

from etl.platinum_columns import FTE_PER_OU_COLUMNS, PLATINUM_SCHEMA

FTE_PER_OU_TABLE = f"ducklake.{PLATINUM_SCHEMA}.fte_per_ou"
CURRENT_SQL = f"SELECT {', '.join(FTE_PER_OU_COLUMNS)} FROM {FTE_PER_OU_TABLE} ORDER BY org_unit_id"  # noqa: S608
MAX_LOOKBACK_VERSIONS = 144
PREVIOUS_COLUMNS = ("previous_active_employees", "previous_total_fte", "total_fte_change")
REPORT_COLUMNS: tuple[str, ...] = (*FTE_PER_OU_COLUMNS, *PREVIOUS_COLUMNS)
COMPARED_COLUMNS = ("org_unit_id", "active_employees", "total_fte")

_VERSIONS_SQL = """
SELECT snapshot_id, snapshot_time FROM ducklake_snapshots('ducklake')
WHERE list_contains(changes['tables_created'], ?)
  AND snapshot_id >= (
    SELECT coalesce(max(snapshot_id), 0) FROM ducklake_snapshots('ducklake')
    WHERE list_contains(changes['schemas_created'], ?)
  )
ORDER BY snapshot_id DESC LIMIT ?
"""
_VERSION_SQL = CURRENT_SQL.replace("ORDER BY", "AT (VERSION => ?) ORDER BY")


class PlatinumVersion(BaseModel):
    """One DuckLake snapshot in which `platinum.fte_per_ou` was created."""

    snapshot_id: int
    snapshot_time: datetime


class ReportTotals(BaseModel):
    """Totals of the whole organisation, with the previous differing total."""

    reference_date: date
    active_employees: int
    total_fte: Decimal
    previous_total_fte: Decimal | None
    previous_version: PlatinumVersion | None


class Report(BaseModel):
    """The report rows with their totals."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    rows: pl.DataFrame
    totals: ReportTotals


def platinum_versions(conn: duckdb.DuckDBPyConnection) -> list[PlatinumVersion]:
    """List the versions of `platinum.fte_per_ou` since the last platinum schema creation.

    Args:
        conn: Connection with the DuckLake catalog attached as `ducklake`.

    Returns:
        Versions newest first, at most `MAX_LOOKBACK_VERSIONS + 1`.
    """
    frame = conn.sql(
        _VERSIONS_SQL, params=[f"{PLATINUM_SCHEMA}.fte_per_ou", PLATINUM_SCHEMA, MAX_LOOKBACK_VERSIONS + 1]
    ).pl()
    return [PlatinumVersion(**row) for row in frame.iter_rows(named=True)]


def read_fte_per_ou(conn: duckdb.DuckDBPyConnection, version: PlatinumVersion | None) -> pl.DataFrame:
    """Read `platinum.fte_per_ou` as of a version.

    Args:
        conn: Connection with the DuckLake catalog attached as `ducklake`.
        version: Version to read, or None for the current state.

    Returns:
        Rows with the columns of `FTE_PER_OU_COLUMNS`, sorted on `org_unit_id`.
    """
    if version is None:
        return conn.sql(CURRENT_SQL).pl()
    return conn.sql(_VERSION_SQL, params=[version.snapshot_id]).pl()


def previous_differing(
    current: pl.DataFrame, candidates: Iterable[tuple[PlatinumVersion, pl.DataFrame]]
) -> tuple[PlatinumVersion, pl.DataFrame] | None:
    """Pick the first candidate whose units, employees or fte differ from the current frame.

    Args:
        current: Current `fte_per_ou` rows.
        candidates: Earlier versions with their rows, newest first. Read lazily.

    Returns:
        The first differing candidate, or None when all are equal to `current`.
    """
    current_key = current.select(COMPARED_COLUMNS).sort("org_unit_id")
    for version, frame in candidates:
        if not frame.select(COMPARED_COLUMNS).sort("org_unit_id").equals(current_key):
            return version, frame
    return None


def build_report(current: pl.DataFrame, previous: pl.DataFrame | None) -> pl.DataFrame:
    """Add the previous values and the fte change to the current rows.

    Args:
        current: Current `fte_per_ou` rows.
        previous: Rows of the previous version, or None.

    Returns:
        Frame with `REPORT_COLUMNS`, sorted on `org_unit_id`. A unit missing from `previous` has null previous values.
    """
    if previous is None:
        previous = current.head(0)
    previous_values = previous.select(
        "org_unit_id",
        pl.col("active_employees").alias("previous_active_employees"),
        pl.col("total_fte").alias("previous_total_fte"),
    )
    return (
        current.join(previous_values, on="org_unit_id", how="left")
        .with_columns((pl.col("total_fte") - pl.col("previous_total_fte")).alias("total_fte_change"))
        .select(REPORT_COLUMNS)
        .sort("org_unit_id")
    )


def report_totals(rows: pl.DataFrame, previous_version: PlatinumVersion | None) -> ReportTotals:
    """Take the totals from the root unit row.

    Args:
        rows: Report rows from `build_report`.
        previous_version: Version the previous values come from, or None.

    Returns:
        Totals of the root unit.

    Raises:
        ValueError: If the rows do not hold exactly one root unit.
    """
    roots = rows.filter(pl.col("parent_org_unit_id").is_null())
    if roots.height != 1:
        msg = f"expected exactly one root unit, found {roots.height}"
        raise ValueError(msg)
    root = roots.row(0, named=True)
    return ReportTotals(
        reference_date=root["reference_date"],
        active_employees=root["active_employees"],
        total_fte=root["total_fte"],
        previous_total_fte=root["previous_total_fte"],
        previous_version=previous_version,
    )


def load_report(conn: duckdb.DuckDBPyConnection) -> Report:
    """Load the current report with the previous differing version.

    Args:
        conn: Connection with the DuckLake catalog attached as `ducklake`.

    Returns:
        The report rows and totals.

    Raises:
        ValueError: If the current state does not hold exactly one root unit.
    """
    current = read_fte_per_ou(conn, None)
    # The first version is the current state, so it is not a candidate.
    older = platinum_versions(conn)[1:]
    candidates = ((version, read_fte_per_ou(conn, version)) for version in older)
    chosen = previous_differing(current, candidates)
    previous_version, previous = chosen or (None, None)
    rows = build_report(current, previous)
    return Report(rows=rows, totals=report_totals(rows, previous_version))


def to_csv(rows: pl.DataFrame) -> bytes:
    """Encode the report rows as CSV.

    Args:
        rows: Report rows.

    Returns:
        UTF-8 CSV bytes with a header.
    """
    return rows.write_csv().encode()


def to_parquet(rows: pl.DataFrame) -> bytes:
    """Encode the report rows as Parquet.

    Args:
        rows: Report rows.

    Returns:
        Parquet bytes.
    """
    buffer = io.BytesIO()
    rows.write_parquet(buffer)
    return buffer.getvalue()
