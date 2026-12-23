# SPDX-License-Identifier: MPL-2.0
"""Silver layer of pad D: versions of the source rows from the Debezium change events."""

import polars as pl

from etl.cdc import CDC_KEYS, CHANGE_ORDER, DELETE_OP, OP_COLUMN, TS_COLUMN
from etl.silver import (
    DELETED_AT_COLUMN,
    LOAD_COLUMNS,
    SUPERSEDED_COLUMN,
    SilverSplit,
    clean_employment_rows,
    clean_organisations,
    clean_persons,
)
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA

SOURCE_MUTATIEDATUM_COLUMN = "source_mutatiedatum"
MUTATIEDATUM_COLUMN = "mutatiedatum"
SOURCE_SCHEMAS: dict[str, pl.Schema] = {
    "organisation_unit": ORG_UNIT_SCHEMA,
    "employee": EMPLOYEE_SCHEMA,
    "contract": CONTRACT_SCHEMA,
}
MICROSECONDS_PER_MILLISECOND = 1000
RANK_COLUMN = "_rank"
CHANGED_AT_COLUMN = "_changed_at"


def with_source_columns(changes: pl.DataFrame, table: str) -> pl.DataFrame:
    """Add every source column that the bronze table lacks.

    Args:
        changes: Bronze rows of `bronze.hr_cdc_<table>`.
        table: Source table, a key of `SOURCE_SCHEMAS`.

    Returns:
        The rows plus each missing column of `SOURCE_SCHEMAS[table]` as null, with the dtype of that schema.
    """
    missing = [name for name in SOURCE_SCHEMAS[table] if name not in changes.columns]
    return changes.with_columns(pl.lit(None, dtype=SOURCE_SCHEMAS[table][name]).alias(name) for name in missing)


def change_versions(changes: pl.DataFrame, key: str) -> pl.DataFrame:
    """Turn change events into the versions that the silver cleaning rules read.

    Args:
        changes: Bronze change rows with the columns of `CHANGE_ORDER`, `LOAD_COLUMNS`, `OP_COLUMN`,
            `TS_COLUMN` and `mutatiedatum`.
        key: Primary key column.

    Returns:
        One row per message position that is not a delete, with every column of `changes`.
        `mutatiedatum` is the change time: the source time in microseconds, at least one microsecond
        after the previous change of the same key. `SOURCE_MUTATIEDATUM_COLUMN` holds the source value
        of `mutatiedatum`, and `DELETED_AT_COLUMN` the change time of the first delete after the row,
        or null. Both come last. Sorted on `key` and `CHANGE_ORDER`.
    """
    rank = pl.col(RANK_COLUMN)
    source_us = pl.col(TS_COLUMN) * MICROSECONDS_PER_MILLISECOND
    # The closed form of changed = max(source, previous changed + 1 us) per key.
    changed_us = rank + (source_us - rank).cum_max().over(key)
    changed_at = pl.from_epoch(changed_us, time_unit="us").dt.replace_time_zone("UTC")
    is_delete = pl.col(OP_COLUMN) == DELETE_OP
    deleted_at = pl.when(is_delete).then(pl.col(CHANGED_AT_COLUMN)).backward_fill().over(key)
    return (
        changes.sort(*CHANGE_ORDER, *LOAD_COLUMNS)
        .unique(subset=CHANGE_ORDER, keep="first", maintain_order=True)
        .sort(key, *CHANGE_ORDER)
        .with_columns(pl.int_range(pl.len()).over(key).alias(RANK_COLUMN))
        .with_columns(changed_at.alias(CHANGED_AT_COLUMN))
        .with_columns(deleted_at.alias(DELETED_AT_COLUMN))
        .filter(~is_delete)
        .with_columns(
            pl.col(MUTATIEDATUM_COLUMN).alias(SOURCE_MUTATIEDATUM_COLUMN),
            pl.col(CHANGED_AT_COLUMN).alias(MUTATIEDATUM_COLUMN),
        )
        .select(*changes.columns, SOURCE_MUTATIEDATUM_COLUMN, DELETED_AT_COLUMN)
    )


def mark_deletions(split: SilverSplit, versions: pl.DataFrame) -> SilverSplit:
    """Carry the delete time of each version into a silver split.

    Args:
        split: Output of a silver cleaning function on `versions`.
        versions: Output of `change_versions`.

    Returns:
        The valid rows with `DELETED_AT_COLUMN` last, joined on `_dlt_id`, and the rejected rows with
        `SUPERSEDED_COLUMN` also true when their `DELETED_AT_COLUMN` is filled.
    """
    deletions = versions.select("_dlt_id", DELETED_AT_COLUMN)
    valid = split.valid.join(deletions, on="_dlt_id", how="left", maintain_order="left")
    rejected = split.rejected.with_columns(
        (pl.col(SUPERSEDED_COLUMN) | pl.col(DELETED_AT_COLUMN).is_not_null()).alias(SUPERSEDED_COLUMN)
    )
    return SilverSplit(valid=valid, rejected=rejected)


def _versions(changes: pl.DataFrame, table: str) -> pl.DataFrame:
    """Return the versions of one source table from its bronze change rows."""
    return change_versions(with_source_columns(changes, table), CDC_KEYS[table])


def cdc_persons(changes: pl.DataFrame) -> SilverSplit:
    """Clean and validate the employee versions of pad D.

    Args:
        changes: Bronze `hr_cdc_employee` rows.

    Returns:
        The split of `clean_persons` with the delete time of each version.
    """
    versions = _versions(changes, "employee")
    return mark_deletions(clean_persons(versions), versions)


def cdc_organisations(changes: pl.DataFrame, persons: pl.DataFrame) -> SilverSplit:
    """Clean and validate the organisation unit versions of pad D.

    Args:
        changes: Bronze `hr_cdc_organisation_unit` rows.
        persons: Valid `silver.hr_person` rows. Their `primaryCode.code` values are the known managers.

    Returns:
        The split of `clean_organisations` with the delete time of each version.
    """
    versions = _versions(changes, "organisation_unit")
    return mark_deletions(clean_organisations(versions, persons), versions)


def cdc_employments(changes: pl.DataFrame) -> SilverSplit:
    """Clean and validate the contract versions of pad D on their own columns.

    Args:
        changes: Bronze `hr_cdc_contract` rows.

    Returns:
        The split of `clean_employment_rows` with the delete time of each version.
    """
    versions = _versions(changes, "contract")
    return mark_deletions(clean_employment_rows(versions), versions)
