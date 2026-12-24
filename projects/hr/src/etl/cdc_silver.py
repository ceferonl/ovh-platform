# SPDX-License-Identifier: MPL-2.0
"""Silver layer of pad D: versions of the source rows from the Debezium change events, and their assets."""

import dagster as dg
import polars as pl
import polars.selectors as cs

from etl.cdc import CDC_KEYS, HR_CDC
from etl.silver import (
    EMPLOYMENT_REFERENCE_RULES,
    LOAD_COLUMNS,
    RULE_COLUMN,
    VALID_VERSION_ORDER,
    SilverOutputs,
    SilverSplit,
    as_outputs,
    clean_employment_rows,
    clean_organisations,
    clean_persons,
    employment_versions,
    silver_in,
    silver_outs,
    split_latest,
    with_reference_columns,
)
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA
from srdp.cdc import CHANGE_ORDER, DELETE_OP, OP_COLUMN, TS_COLUMN
from srdp.layers import DELETED_AT_COLUMN, DUCKLAKE_IO_MANAGER_KEY, SILVER_SCHEMA, first_failed_rule, latest_versions
from srdp.quarantine import SUPERSEDED_COLUMN

SOURCE_MUTATIEDATUM_COLUMN = "source_mutatiedatum"
MUTATIEDATUM_COLUMN = "mutatiedatum"
SOURCE_SCHEMAS: dict[str, pl.Schema] = {
    "organisation_unit": ORG_UNIT_SCHEMA,
    "employee": EMPLOYEE_SCHEMA,
    "contract": CONTRACT_SCHEMA,
}
MICROSECONDS_PER_MILLISECOND = 1000
LINKED_ENTITY = "employment_linked"
UNLINKED_TABLE = "hr_employment_unlinked"
RANK_COLUMN = "_rank"
CHANGED_AT_COLUMN = "_changed_at"
UTC = "UTC"
CODE_COLUMN = "code"
PERSON_DELETED_AT_COLUMN = "_person_deleted_at"
UNIT_DELETED_AT_COLUMN = "_unit_deleted_at"
REFERENCE_VIOLATED_COLUMN = "_reference_violated"
# A rejected version that the source deleted afterwards leaves the quarantine.
SUPERSEDED_OR_DELETED = (pl.col(SUPERSEDED_COLUMN) | pl.col(DELETED_AT_COLUMN).is_not_null()).alias(SUPERSEDED_COLUMN)
LINK_RULE_ORDER: tuple[str, ...] = (
    "person_unknown",
    "person_deleted",
    "organisation_not_department",
    "organisation_deleted",
    "cost_centre_unknown",
)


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
    changed_at = pl.from_epoch(changed_us, time_unit="us").dt.replace_time_zone(UTC)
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
        split: Output of a silver cleaning function on `versions`. Its rejected rows already carry
            `DELETED_AT_COLUMN`, because the cleaning functions keep every column of `versions` there.
        versions: Output of `change_versions`.

    Returns:
        The valid rows with `DELETED_AT_COLUMN` last, joined on `_dlt_id`, and the rejected rows with
        `SUPERSEDED_COLUMN` also true when their `DELETED_AT_COLUMN` is filled.
    """
    deletions = versions.select("_dlt_id", DELETED_AT_COLUMN)
    valid = split.valid.join(deletions, on="_dlt_id", how="left", maintain_order="left")
    return SilverSplit(valid=valid, rejected=split.rejected.with_columns(SUPERSEDED_OR_DELETED))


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


def current_deletions(valid: pl.DataFrame) -> pl.DataFrame:
    """Find the persons or units that are deleted now.

    Args:
        valid: Valid silver rows of pad D with `primaryCode`, `DELETED_AT_COLUMN` and the columns of
            `VALID_VERSION_ORDER`.

    Returns:
        Columns `code` and `DELETED_AT_COLUMN`, one row per code whose latest valid version in
        `VALID_VERSION_ORDER` has a filled `DELETED_AT_COLUMN`.
    """
    coded = valid.with_columns(pl.col("primaryCode").struct.field(CODE_COLUMN).alias(CODE_COLUMN))
    latest = latest_versions(coded, CODE_COLUMN, VALID_VERSION_ORDER)
    return latest.filter(pl.col(DELETED_AT_COLUMN).is_not_null()).select(CODE_COLUMN, DELETED_AT_COLUMN)


def _in_utc(frame: pl.DataFrame) -> pl.DataFrame:
    """Convert every time-zone-aware datetime column to UTC."""
    return frame.with_columns(cs.datetime(time_zone="*").dt.convert_time_zone(UTC))


def _with_deletion(versions: pl.DataFrame, deletions: pl.DataFrame, code_column: str, alias: str) -> pl.DataFrame:
    """Join the delete time of the referenced code onto each version as column `alias`."""
    renamed = deletions.rename({CODE_COLUMN: code_column, DELETED_AT_COLUMN: alias})
    return versions.join(renamed, on=code_column, how="left", maintain_order="left")


def _before(deleted_at_column: str) -> pl.Expr:
    """Build an expression that is true when `modified_at` is before the delete time, or there is none."""
    return pl.col(deleted_at_column).is_null() | (pl.col("modified_at") < pl.col(deleted_at_column))


def link_employments(
    changes: pl.DataFrame, employments: pl.DataFrame, persons: pl.DataFrame, organisations: pl.DataFrame
) -> SilverSplit:
    """Check the references of the valid contract versions of pad D against persons and units.

    Args:
        changes: Bronze `hr_cdc_contract` rows.
        employments: Valid silver contract rows of pad D, with `DELETED_AT_COLUMN`.
        persons: Valid silver person rows of pad D, with `DELETED_AT_COLUMN`.
        organisations: Valid silver unit rows of pad D, with `DELETED_AT_COLUMN`.

    Returns:
        As `valid`, the rows of `employments` without a violated rule of `EMPLOYMENT_REFERENCE_RULES`
        and with a `modified_at` before the delete time of their person and unit. Their
        `DELETED_AT_COLUMN` is the earliest of their own and those delete times. As `rejected`, every
        contract version of `employments` that violates a rule of `LINK_RULE_ORDER`, as the columns of
        `change_versions` plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`. A rejected version is superseded
        when its contract has a later version in `changes` or when its own `DELETED_AT_COLUMN` is filled.
    """
    employments, persons, organisations = (_in_utc(frame) for frame in (employments, persons, organisations))
    versions = _versions(changes, "contract")
    checked = with_reference_columns(employment_versions(versions), persons, organisations.drop(DELETED_AT_COLUMN))
    checked = _with_deletion(checked, current_deletions(persons), "c_employee_id", PERSON_DELETED_AT_COLUMN)
    checked = _with_deletion(checked, current_deletions(organisations), "c_org_unit_id", UNIT_DELETED_AT_COLUMN)
    rules = {
        **EMPLOYMENT_REFERENCE_RULES,
        "person_deleted": pl.col(PERSON_DELETED_AT_COLUMN).is_not_null(),
        "organisation_deleted": pl.col(UNIT_DELETED_AT_COLUMN).is_not_null(),
    }
    in_silver = pl.col("_dlt_id").is_in(employments["_dlt_id"].implode())
    rule = pl.when(in_silver).then(first_failed_rule({name: rules[name] for name in LINK_RULE_ORDER}))
    split = split_latest(checked.with_columns(rule.alias(RULE_COLUMN)), "c_contract_id")
    rejected = split.rejected.with_columns(SUPERSEDED_OR_DELETED).select(
        *versions.columns, RULE_COLUMN, SUPERSEDED_COLUMN
    )
    references_violated = pl.any_horizontal(expr.fill_null(value=False) for expr in EMPLOYMENT_REFERENCE_RULES.values())
    links = checked.filter(in_silver).select(
        "_dlt_id",
        references_violated.alias(REFERENCE_VIOLATED_COLUMN),
        PERSON_DELETED_AT_COLUMN,
        UNIT_DELETED_AT_COLUMN,
    )
    valid = (
        employments.join(links, on="_dlt_id", how="inner", maintain_order="left")
        .filter(
            ~pl.col(REFERENCE_VIOLATED_COLUMN) & _before(PERSON_DELETED_AT_COLUMN) & _before(UNIT_DELETED_AT_COLUMN)
        )
        .with_columns(
            pl.min_horizontal(DELETED_AT_COLUMN, PERSON_DELETED_AT_COLUMN, UNIT_DELETED_AT_COLUMN).alias(
                DELETED_AT_COLUMN
            )
        )
        .select(employments.columns)
    )
    return SilverSplit(valid=valid, rejected=rejected)


def _cdc_bronze_in(table: str) -> dg.AssetIn:
    """Build the input of bronze table `hr_cdc_<table>`, loaded from DuckLake by the default IO manager."""
    return dg.AssetIn(key=HR_CDC.bronze_key(table), input_manager_key=DUCKLAKE_IO_MANAGER_KEY)


@dg.multi_asset(name="cdc_silver_hr_person", outs=silver_outs("person"), ins={"changes": _cdc_bronze_in("employee")})
def cdc_silver_hr_person(changes: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate the employee versions of pad D into `silver.hr_person`."""
    return as_outputs(cdc_persons(changes.collect()))


@dg.multi_asset(
    name="cdc_silver_hr_organisation",
    outs=silver_outs("organisation"),
    ins={"changes": _cdc_bronze_in("organisation_unit"), "persons": silver_in("person")},
)
def cdc_silver_hr_organisation(changes: pl.LazyFrame, persons: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate the organisation unit versions of pad D into `silver.hr_organisation`."""
    return as_outputs(cdc_organisations(changes.collect(), persons.collect()))


@dg.multi_asset(
    name="cdc_silver_hr_employment", outs=silver_outs("employment"), ins={"changes": _cdc_bronze_in("contract")}
)
def cdc_silver_hr_employment(changes: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate the contract versions of pad D on their own columns into `silver.hr_employment`."""
    return as_outputs(cdc_employments(changes.collect()))


@dg.multi_asset(
    name="silver_hr_employment_links",
    outs={
        "valid": dg.AssetOut(key=[SILVER_SCHEMA, f"hr_{LINKED_ENTITY}"]),
        "rejected": dg.AssetOut(key=[SILVER_SCHEMA, UNLINKED_TABLE]),
    },
    ins={
        "changes": _cdc_bronze_in("contract"),
        "employments": silver_in("employment"),
        "persons": silver_in("person"),
        "organisations": silver_in("organisation"),
    },
)
def silver_hr_employment_links(
    changes: pl.LazyFrame, employments: pl.LazyFrame, persons: pl.LazyFrame, organisations: pl.LazyFrame
) -> SilverOutputs:
    """Check the references of the valid contract versions of pad D into `silver.hr_employment_linked`."""
    return as_outputs(
        link_employments(changes.collect(), employments.collect(), persons.collect(), organisations.collect())
    )


CDC_SILVER_ASSETS: list[dg.AssetsDefinition] = [
    cdc_silver_hr_person,
    cdc_silver_hr_organisation,
    cdc_silver_hr_employment,
    silver_hr_employment_links,
]
