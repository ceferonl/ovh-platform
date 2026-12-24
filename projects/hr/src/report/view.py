# SPDX-License-Identifier: MPL-2.0
"""Display preparation of the HR report: pure functions, free of Streamlit."""

from datetime import UTC

import polars as pl

from report.data import ReportTotals

COLUMN_LABELS = {
    "org_unit_name": "Organisatieonderdeel",
    "active_employees": "Actieve medewerkers",
    "previous_total_fte": "Vorige FTE",
    "total_fte": "FTE",
    "total_fte_change": "Verschil FTE",
}
FTE_COLUMNS = ("previous_total_fte", "total_fte", "total_fte_change")
NO_PREVIOUS_LABEL = "geen"


def department_chart_rows(rows: pl.DataFrame) -> pl.DataFrame:
    """Select the leaf units, with `total_fte` as Float64.

    Args:
        rows: Report rows.

    Returns:
        Columns `org_unit_name` and `total_fte` of the units that are no unit's parent. Roots and faculties are left out, as they roll up their children.
    """
    return rows.filter(~pl.col("org_unit_id").is_in(rows["parent_org_unit_id"].drop_nulls())).select(
        "org_unit_name", pl.col("total_fte").cast(pl.Float64)
    )


def table_rows(rows: pl.DataFrame) -> pl.DataFrame:
    """Select and label the table columns, with the FTE columns as Float64.

    Args:
        rows: Report rows.

    Returns:
        Frame with the Dutch column headings of `COLUMN_LABELS`.
    """
    return rows.select(
        pl.col(name).cast(pl.Float64) if name in FTE_COLUMNS else pl.col(name) for name in COLUMN_LABELS
    ).rename(COLUMN_LABELS)


def fte_delta_label(totals: ReportTotals) -> str | None:
    """Format the total fte change, or None without a previous total."""
    if totals.previous_total_fte is None:
        return None
    return f"{totals.total_fte - totals.previous_total_fte:+.2f}"


def previous_version_label(totals: ReportTotals) -> str:
    """Format the time of the previous version, or `NO_PREVIOUS_LABEL`."""
    if totals.previous_version is None:
        return NO_PREVIOUS_LABEL
    return f"{totals.previous_version.snapshot_time.astimezone(UTC):%d-%m-%Y %H:%M} UTC"
