# SPDX-License-Identifier: MPL-2.0
"""Figure logic of the Cube spikes, shared by the test and the Qlik gateway script."""

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import NamedTuple

import polars as pl

from etl.gold import build_contracts, build_organisations
from etl.platinum import build_fte_per_ou
from etl.silver import clean_employments, clean_organisations, clean_persons
from seed.generate import REFERENCE_DATE, SourceTables, generate

FTE_QUANTUM = Decimal("0.0001")
SQL_API_PORT = 15432
SQL_API_DATABASE = "db"
WORKFORCE_QUERY = (
    "SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce GROUP BY 1 ORDER BY 1"
)
TOTAL_QUERY = "SELECT MEASURE(active_employees), MEASURE(total_fte) FROM workforce"
TOTAL_KEY = "total"


class UnitFigures(NamedTuple):
    """Headcount figures of one organisational unit."""

    active_employees: int
    total_fte: Decimal


NO_FIGURES = UnitFigures(0, Decimal("0.0000"))


def to_fte(value: float | Decimal) -> Decimal:
    """Round an FTE value to four decimals.

    Args:
        value: FTE as a double from Cube or a Decimal from platinum.

    Returns:
        The value as a Decimal with four decimals.
    """
    return Decimal(str(value)).quantize(FTE_QUANTUM)


def _rounded(figures: UnitFigures) -> UnitFigures:
    return UnitFigures(figures.active_employees, to_fte(figures.total_fte))


def compare_figures(platinum: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> list[str]:
    """Compare Cube figures with platinum figures, exactly.

    A unit missing at Cube is correct only when platinum has no employees and no FTE.

    Args:
        platinum: Figures per unit from the platinum table.
        cube: Figures per unit from the Cube SQL API.

    Returns:
        One text per difference, empty when both sides are equal.
    """
    differences: list[str] = []
    for unit, raw in sorted(platinum.items()):
        expected = _rounded(raw)
        if unit not in cube:
            if expected != NO_FIGURES:
                differences.append(f"{unit}: missing at Cube, platinum has {expected}")
            continue
        actual = _rounded(cube[unit])
        if actual != expected:
            differences.append(f"{unit}: platinum {expected}, Cube {actual}")
    differences.extend(f"{unit}: only at Cube, {cube[unit]}" for unit in sorted(set(cube) - set(platinum)))
    return differences


def cube_rows(rows: Iterable[tuple[str, int | None, float | Decimal | None]]) -> dict[str, UnitFigures]:
    """Turn SQL API rows into figures per unit.

    Args:
        rows: Tuples of unit, active employees and total FTE.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.

    Raises:
        ValueError: When a unit comes twice or a measure is None.
    """
    figures: dict[str, UnitFigures] = {}
    for unit, count, fte in rows:
        if unit in figures:
            msg = f"unit {unit} comes twice in the Cube rows"
            raise ValueError(msg)
        if count is None or fte is None:
            msg = f"unit {unit} has a None measure at Cube: {count}, {fte}"
            raise ValueError(msg)
        figures[unit] = UnitFigures(count, to_fte(fte))
    return figures


class SpikeTables(NamedTuple):
    """The HR frames that every spike source holds."""

    organisations: pl.DataFrame
    contracts: pl.DataFrame
    platinum: pl.DataFrame


def _as_bronze(frame: pl.DataFrame) -> pl.DataFrame:
    """Add the dlt load columns to a seed frame, with fte as decimal."""
    frame = frame.with_columns(
        pl.lit("1000.1").alias("_dlt_load_id"),
        pl.int_range(pl.len()).cast(pl.String).alias("_dlt_id"),
    )
    if "fte" in frame.columns:
        frame = frame.with_columns(pl.col("fte").cast(pl.Decimal(38, 9)))
    return frame


def build_tables() -> SpikeTables:
    """Build gold organisations, gold contracts and platinum from the seed, as the assets chain them.

    Returns:
        The three frames on the seed reference date.
    """
    bronze = SourceTables(*(_as_bronze(frame) for frame in generate()))
    persons = clean_persons(bronze.employees).valid
    organisations = clean_organisations(bronze.organisation_units, persons).valid
    employments = clean_employments(bronze.contracts, persons, organisations).valid
    gold_organisations = build_organisations(organisations)
    contracts = build_contracts(employments, persons, organisations)
    platinum = build_fte_per_ou(contracts, gold_organisations, REFERENCE_DATE)
    return SpikeTables(gold_organisations, contracts, platinum)
