# SPDX-License-Identifier: MPL-2.0
"""Build silver, the quarantine, gold and the ODS rows, with BSN, scale, salary and absences added."""

from datetime import date

import polars as pl
from psycopg2.extensions import connection

from etl.gold import (
    CONTRACT_COLUMNS,
    EMPLOYEE_COLUMNS,
    ORGANISATION_COLUMNS,
    VALIDITY_COLUMNS,
    build_contracts,
    build_employees,
    build_organisations,
)
from etl.gold_ods import ODS_DROPPED_COLUMNS
from etl.quarantine import rejected_table
from etl.silver import (
    LOAD_COLUMNS,
    RULE_COLUMN,
    SilverSplit,
    add_validity,
    clean_employments,
    clean_organisations,
    clean_persons,
    split_latest,
)
from srdp.layers import current_rows, first_failed_rule
from srdp.ods.tables import OdsTable, project
from srdp.quarantine import SUPERSEDED_COLUMN, quarantine_rows

type Tables = dict[str, pl.DataFrame]

ENTITIES = ("person", "organisation", "employment", "absence")
_ROW_ID = "_dlt_id"
_BSN_DIGITS = 9
_SALARY_DTYPE = pl.Decimal(10, 2)
# dlt makes no column when no row has a value: all absences are open, or the treatment drops the reason.
_OPTIONAL_ABSENCE_DTYPES: dict[str, type[pl.DataType]] = {"einddatum": pl.Date, "reden": pl.String}
_ABSENCE_COLUMNS = ("absence_id", "employee_id", "bsn", "start_date", "end_date", "reason", *VALIDITY_COLUMNS)


def _ods_table(name: str, key: str, gold_columns: tuple[str, ...]) -> OdsTable:
    columns = tuple(column for column in gold_columns if column not in ODS_DROPPED_COLUMNS)
    return OdsTable(name=name, key=key, columns=columns)


ODS_TABLES: dict[str, OdsTable] = {
    "hr_organisation": _ods_table("hr_organisation", "org_unit_id", ORGANISATION_COLUMNS),
    "hr_contract": _ods_table("hr_contract", "contract_id", (*CONTRACT_COLUMNS, "scale", "salary")),
    "hr_employee": _ods_table("hr_employee", "employee_id", (*EMPLOYEE_COLUMNS, "bsn")),
    "hr_absence": _ods_table("hr_absence", "absence_id", _ABSENCE_COLUMNS),
}


def clean_bsn() -> pl.Expr:
    """Strip the ``bsn`` column and pad it with leading zeros. A blank value becomes null."""
    stripped = pl.col("bsn").str.strip_chars()
    return pl.when(stripped != "").then(stripped.str.zfill(_BSN_DIGITS))


def clean_absences(bronze: pl.DataFrame, persons: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze absence version.

    Args:
        bronze: Bronze ``hr_verzuim`` rows with the dlt load columns. The columns ``einddatum``
            and ``reden`` are optional.
        persons: Valid ``hr_person`` rows. Their ``bsn`` values are the known persons.

    Returns:
        Valid rows as ``hr_absence`` columns, and the rejected versions as the bronze rows
        as delivered plus ``RULE_COLUMN`` and ``SUPERSEDED_COLUMN``.
    """
    missing = [
        pl.lit(None, dtype=dtype).alias(name)
        for name, dtype in _OPTIONAL_ABSENCE_DTYPES.items()
        if name not in bronze.columns
    ]
    versions = bronze.with_columns(*missing, clean_bsn().alias("c_bsn"))
    rules = {
        "bsn_unknown": ~pl.col("c_bsn").fill_null("").is_in(persons["bsn"].drop_nulls().unique().implode()),
        "end_before_start": pl.col("einddatum") < pl.col("startdatum"),
    }
    split = split_latest(versions.with_columns(first_failed_rule(rules).alias(RULE_COLUMN)), "verzuim_id")
    valid = split.valid.select(
        pl.col("verzuim_id").alias("absence_id"),
        pl.col("c_bsn").alias("bsn"),
        pl.col("startdatum").alias("start_date"),
        pl.col("einddatum").alias("end_date"),
        pl.col("reden").alias("reason"),
        pl.col("mutatiedatum").dt.convert_time_zone("UTC").alias("modified_at"),
        *LOAD_COLUMNS,
    )
    return SilverSplit(valid=valid, rejected=split.rejected.select(*bronze.columns, RULE_COLUMN, SUPERSEDED_COLUMN))


def add_columns(rows: pl.DataFrame, added: pl.DataFrame, key: list[str]) -> pl.DataFrame:
    """Add the columns of the one row in ``added`` with the same key."""
    return rows.join(added, on=key, how="left", validate="1:1", maintain_order="left")


def build_silver(bronze: Tables) -> Tables:
    """Build the silver tables.

    Args:
        bronze: The bronze tables by name, ``hr_<source table>``.

    Returns:
        ``hr_<entity>`` with the valid versions and ``hr_<entity>_rejected`` for each of ``ENTITIES``.
        ``hr_person`` has the extra column ``bsn``, and ``hr_employment`` has ``scale`` and ``salary``.
    """
    employees, contracts = bronze["hr_employee"], bronze["hr_contract"]
    person_split = clean_persons(employees)
    persons = add_columns(person_split.valid, employees.select(_ROW_ID, clean_bsn().alias("bsn")), [_ROW_ID])
    organisation_split = clean_organisations(bronze["hr_organisation_unit"], persons)
    employment_split = clean_employments(contracts, persons, organisation_split.valid)
    pay = contracts.select(
        _ROW_ID, pl.col("schaal").alias("scale"), pl.col("salaris").cast(_SALARY_DTYPE).alias("salary")
    )
    splits = {
        "person": person_split._replace(valid=persons),
        "organisation": organisation_split,
        "employment": employment_split._replace(valid=add_columns(employment_split.valid, pay, [_ROW_ID])),
        "absence": clean_absences(bronze["hr_verzuim"], persons),
    }
    return {f"hr_{entity}": split.valid for entity, split in splits.items()} | {
        rejected_table(entity): split.rejected for entity, split in splits.items()
    }


def build_quarantine(silver: Tables, run_id: str) -> Tables:
    """Build the quarantine table ``hr_<entity>`` for each of ``ENTITIES``.

    Args:
        silver: The tables of ``build_silver``.
        run_id: Id of the run, which goes into every row.

    Returns:
        The rejected versions that no later version replaces.
    """
    return {f"hr_{entity}": quarantine_rows(silver[rejected_table(entity)], run_id) for entity in ENTITIES}


def _add_versioned(gold: pl.DataFrame, silver: pl.DataFrame, key: str, columns: list[str]) -> pl.DataFrame:
    """Add silver columns to each gold version.

    Args:
        gold: Gold rows with ``key`` and ``valid_from``.
        silver: The valid silver versions, with the same key.
        key: Column that identifies the entity.
        columns: The silver columns to add.

    Returns:
        The gold rows, each with the values of its own version.
    """
    # The demo builds valid_from with the same function, so both sides keep the same row per moment.
    versions = add_validity(silver, key).select(key, "valid_from", *columns)
    return add_columns(gold, versions, [key, "valid_from"])


def _build_absences(absences: pl.DataFrame, persons: pl.DataFrame) -> pl.DataFrame:
    """Build the absence versions, with the employee that has the BSN."""
    employees = persons.select("bsn", "employee_id").unique()
    return (
        add_validity(absences, "absence_id")
        .join(employees, on="bsn", how="left", validate="m:1")
        .select(_ABSENCE_COLUMNS)
        .sort("absence_id", "valid_from")
    )


def build_gold(silver: Tables, reference_date: date) -> Tables:
    """Build the gold tables with all versions.

    Args:
        silver: The tables of ``build_silver``.
        reference_date: Date the derived status, primary unit and manager refer to.

    Returns:
        ``hr_organisation``, ``hr_contract`` with ``scale`` and ``salary``, ``hr_employee`` with ``bsn``,
        and ``hr_absence``.

    Raises:
        polars.exceptions.ComputeError: If two employees have the same BSN.
    """
    persons = silver["hr_person"].with_columns(pl.col("primaryCode").struct.field("code").alias("employee_id"))
    employments = silver["hr_employment"].with_columns(pl.col("employment_id").alias("contract_id"))
    organisations = build_organisations(silver["hr_organisation"])
    contracts = build_contracts(silver["hr_employment"], silver["hr_person"], silver["hr_organisation"])
    employees = build_employees(silver["hr_person"], contracts, organisations, reference_date)
    return {
        "hr_organisation": organisations,
        "hr_contract": _add_versioned(contracts, employments, "contract_id", ["scale", "salary"]),
        "hr_employee": _add_versioned(employees, persons, "employee_id", ["bsn"]),
        "hr_absence": _build_absences(silver["hr_absence"], persons),
    }


def ods_rows(gold: Tables) -> Tables:
    """Return the current gold rows with the columns of ``ODS_TABLES``, by table name."""
    return {name: current_rows(gold[name]).select(table.columns) for name, table in ODS_TABLES.items()}


def project_rows(conn: connection, rows: Tables) -> None:
    """Make each ODS table hold exactly the given rows, in one transaction.

    Args:
        conn: Connection to the ODS, without autocommit.
        rows: The rows by table name of ``ODS_TABLES``.
    """
    with conn, conn.cursor() as cur:
        for name, table_rows in rows.items():
            project(cur, ODS_TABLES[name], table_rows)


def project_ods(conn: connection, gold: Tables) -> None:
    """Make the ODS hold exactly the current gold rows, in one transaction.

    Args:
        conn: Connection to the ODS, without autocommit.
        gold: The tables of ``build_gold``.
    """
    project_rows(conn, ods_rows(gold))
