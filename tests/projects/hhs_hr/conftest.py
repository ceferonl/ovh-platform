from typing import NamedTuple

import polars as pl
import pytest

from etl.gold import build_contracts, build_employees, build_organisations
from etl.silver import clean_employments, clean_organisations, clean_persons
from seed.generate import REFERENCE_DATE, SourceTables, generate


def _as_bronze(frame: pl.DataFrame) -> pl.DataFrame:
    """Add the dlt load columns to a seed frame."""
    frame = frame.with_columns(
        pl.lit("1000.1").alias("_dlt_load_id"),
        pl.int_range(pl.len()).cast(pl.String).alias("_dlt_id"),
    )
    if "fte" in frame.columns:
        frame = frame.with_columns(pl.col("fte").cast(pl.Decimal(38, 9)))
    return frame


@pytest.fixture
def bronze_tables() -> SourceTables:
    """The seed as dlt writes it to bronze: load columns added and fte as decimal."""
    return SourceTables(*(_as_bronze(frame) for frame in generate()))


class SilverTables(NamedTuple):
    """The valid silver frames built from the seed."""

    persons: pl.DataFrame
    organisations: pl.DataFrame
    employments: pl.DataFrame


@pytest.fixture
def silver_tables(bronze_tables: SourceTables) -> SilverTables:
    """The valid silver frames of the seed, chained as the silver assets chain them."""
    persons = clean_persons(bronze_tables.employees).valid
    organisations = clean_organisations(bronze_tables.organisation_units, persons).valid
    employments = clean_employments(bronze_tables.contracts, persons, organisations).valid
    return SilverTables(persons=persons, organisations=organisations, employments=employments)


class GoldTables(NamedTuple):
    """The gold frames built from the valid silver frames of the seed."""

    organisations: pl.DataFrame
    contracts: pl.DataFrame
    employees: pl.DataFrame


@pytest.fixture
def gold_tables(silver_tables: SilverTables) -> GoldTables:
    """The gold frames of the seed on the seed reference date."""
    organisations = build_organisations(silver_tables.organisations)
    contracts = build_contracts(silver_tables.employments, silver_tables.persons, silver_tables.organisations)
    employees = build_employees(silver_tables.persons, contracts, organisations, REFERENCE_DATE)
    return GoldTables(organisations=organisations, contracts=contracts, employees=employees)
