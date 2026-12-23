# SPDX-License-Identifier: MPL-2.0
"""SCD2 helpers and gold builders over the valid silver versions."""

from collections.abc import Iterator
from datetime import UTC, date, datetime

import dagster as dg
import polars as pl

from etl.events import MAX_MODIFIED_AT_KEY, format_utc_micros
from etl.lineage import passthrough_lineage
from etl.rules import COST_CENTRE_CODE_TYPE, is_active
from etl.silver import (
    DELETED_AT_COLUMN,
    LOAD_COLUMNS,
    ORGANISATION_TYPES,
    SILVER_SCHEMA,
    VALID_VERSION_ORDER,
    add_validity,
    latest_versions,
)

GOLD_SCHEMA = "gold"
VALIDITY_COLUMNS = ("modified_at", "valid_from", "valid_to", "is_current")
HIERARCHY_LEVELS = {unit_type: level for level, unit_type in enumerate(ORGANISATION_TYPES)}
PATH_SEPARATOR = "/"
EMPLOYER_NAME = "Demo Hogeschool"
ORGANISATION_COLUMNS: tuple[str, ...] = (
    "org_unit_id",
    "name",
    "short_name",
    "parent_org_unit_id",
    "org_unit_type",
    "hierarchy_level",
    "cost_centre_code",
    "manager_employee_id",
    "path",
    *VALIDITY_COLUMNS,
)
ORGANISATION_LINEAGE: dict[str, pl.Expr] = {
    "org_unit_id": pl.col("primaryCode"),
    "name": pl.col("name"),
    "short_name": pl.col("shortName"),
    "parent_org_unit_id": pl.struct("organisationId", "parentId", "primaryCode"),
    "org_unit_type": pl.col("organisationType"),
    "hierarchy_level": pl.col("organisationType"),
    "cost_centre_code": pl.col("otherCodes"),
    "manager_employee_id": pl.col("ext"),
    "path": pl.struct("primaryCode", "shortName", "organisationId", "parentId", "modified_at"),
    "modified_at": pl.col("modified_at"),
    "valid_from": pl.col("modified_at"),
    "valid_to": pl.col("modified_at"),
    "is_current": pl.col("modified_at"),
}
CONTRACT_COLUMNS: tuple[str, ...] = (
    "contract_id",
    "employee_id",
    "org_unit_id",
    "cost_centre_code",
    "contract_type",
    "fte",
    "fte_total",
    "employer_id",
    "employer_name",
    "start_date",
    "end_date",
    *VALIDITY_COLUMNS,
)
EMPLOYEE_COLUMNS: tuple[str, ...] = (
    "employee_id",
    "given_name",
    "surname_prefix",
    "surname",
    "display_name",
    "employment_status",
    "employment_status_source",
    "primary_org_unit_id",
    "manager_employee_id",
    "first_start_date",
    "last_end_date",
    *VALIDITY_COLUMNS,
)
STATUS_ACTIVE = "A"
STATUS_FUTURE = "T"
STATUS_LEFT = "U"
STATUS_CHECK_NAME = "employment_status_matches_source"
MISMATCH_COUNT_KEY = "mismatched"
TREE_CHECK_NAME = "organisation_tree_is_valid"
ROOT_COUNT_KEY = "root_count"
CYCLE_UNITS_KEY = "cycle_units"
CYCLE_SEPARATOR = ", "


def _deletion_columns(frame: pl.DataFrame) -> list[str]:
    """Return `[DELETED_AT_COLUMN]` when the frame has that column, otherwise an empty list."""
    return [DELETED_AT_COLUMN] if DELETED_AT_COLUMN in frame.columns else []


def current_rows(gold: pl.DataFrame) -> pl.DataFrame:
    """Keep the rows with `is_current`."""
    return gold.filter(pl.col("is_current"))


def _unit_paths(versions: pl.DataFrame) -> pl.DataFrame:
    """Build the path of each unit from the top down, from the current versions.

    Args:
        versions: Frame with `org_unit_id`, `short_name`, `parent_org_unit_id`, `modified_at`
            and the `VALID_VERSION_ORDER` columns (`_dlt_load_id`, `_dlt_id`).

    Returns:
        Frame with `org_unit_id` and `path`.
    """
    current = latest_versions(versions, "org_unit_id", VALID_VERSION_ORDER).select(
        "org_unit_id",
        "parent_org_unit_id",
        pl.coalesce("short_name", "org_unit_id").alias("label"),
    )
    parents = current.select(
        pl.col("org_unit_id").alias("ancestor"),
        pl.col("label").alias("ancestor_label"),
        pl.col("parent_org_unit_id").alias("next_ancestor"),
    )
    walk = current.select("org_unit_id", pl.col("label").alias("path"), pl.col("parent_org_unit_id").alias("ancestor"))
    # A fixed number of joins keeps a cycle in the source from looping.
    for _ in range(len(HIERARCHY_LEVELS) - 1):
        walk = (
            walk.join(parents, on="ancestor", how="left")
            .with_columns(
                pl.when(pl.col("ancestor_label").is_not_null())
                .then(pl.concat_str("ancestor_label", "path", separator=PATH_SEPARATOR))
                .otherwise(pl.col("path"))
                .alias("path"),
                pl.col("next_ancestor").alias("ancestor"),
            )
            .select("org_unit_id", "path", "ancestor")
        )
    return walk.select("org_unit_id", "path")


def _cost_centre_code() -> pl.Expr:
    """Build the expression that reads the cost centre from the `otherCodes` list of a unit."""
    return (
        pl.col("otherCodes")
        .list.eval(pl.element().filter(pl.element().struct.field("codeType") == COST_CENTRE_CODE_TYPE))
        .list.first()
        .struct.field("code")
    )


def build_organisations(organisations: pl.DataFrame) -> pl.DataFrame:
    """Build `gold.hr_organisation` from the valid silver versions.

    Args:
        organisations: Valid `silver.hr_organisation` rows.

    Returns:
        One row per unit version with the columns of `ORGANISATION_COLUMNS`.
    """
    codes = organisations.select(
        pl.col("organisationId").alias("parentId"),
        pl.col("primaryCode").struct.field("code").alias("parent_org_unit_id"),
    ).unique(subset="parentId")
    versions = organisations.join(codes, on="parentId", how="left").select(
        pl.col("primaryCode").struct.field("code").alias("org_unit_id"),
        pl.col("name"),
        pl.col("shortName").alias("short_name"),
        pl.col("parent_org_unit_id"),
        pl.col("organisationType").alias("org_unit_type"),
        pl.col("organisationType").replace_strict(HIERARCHY_LEVELS, return_dtype=pl.Int32).alias("hierarchy_level"),
        _cost_centre_code().alias("cost_centre_code"),
        pl.col("ext").struct.field("manager_person_id").alias("manager_employee_id"),
        pl.col("modified_at"),
        *_deletion_columns(organisations),
        *LOAD_COLUMNS,
    )
    return (
        add_validity(versions, "org_unit_id")
        .join(_unit_paths(versions), on="org_unit_id", how="left")
        .select(*ORGANISATION_COLUMNS)
        .sort("org_unit_id", "valid_from")
    )


def build_contracts(employments: pl.DataFrame, persons: pl.DataFrame, organisations: pl.DataFrame) -> pl.DataFrame:
    """Build `gold.hr_contract` from the valid silver versions.

    Args:
        employments: Valid `silver.hr_employment` rows.
        persons: Valid `silver.hr_person` rows, for the employee codes.
        organisations: Valid `silver.hr_organisation` rows. The current version of a unit
            gives its code and the cost centre for a contract without one.

    Returns:
        One row per contract version with the columns of `CONTRACT_COLUMNS`.
    """
    employees = persons.select(
        pl.col("personId").alias("person_id"),
        pl.col("primaryCode").struct.field("code").alias("employee_id"),
    ).unique(subset="person_id")
    units = latest_versions(organisations, "organisationId", VALID_VERSION_ORDER).select(
        pl.col("organisationId").alias("organisation_id"),
        pl.col("primaryCode").struct.field("code").alias("org_unit_id"),
        _cost_centre_code().alias("unit_cost_centre_code"),
    )
    versions = (
        employments.join(employees, on="person_id", how="left")
        .join(units, on="organisation_id", how="left")
        .select(
            pl.col("employment_id").alias("contract_id"),
            pl.col("employee_id"),
            pl.col("org_unit_id"),
            pl.coalesce("cost_centre_code", "unit_cost_centre_code").alias("cost_centre_code"),
            pl.col("employment_type").alias("contract_type"),
            pl.col("fte"),
            pl.col("fte_total"),
            pl.col("employer_id"),
            pl.lit(EMPLOYER_NAME).alias("employer_name"),
            pl.col("start_date"),
            pl.col("end_date"),
            pl.col("modified_at"),
            *_deletion_columns(employments),
            *LOAD_COLUMNS,
        )
    )
    return add_validity(versions, "contract_id").select(*CONTRACT_COLUMNS).sort("contract_id", "valid_from")


def _contract_derivations(contracts: pl.DataFrame, reference_date: date) -> pl.DataFrame:
    """Derive status, primary unit and first and last dates per employee from the current contracts.

    Args:
        contracts: `gold.hr_contract` rows.
        reference_date: Date the status and the primary unit refer to.

    Returns:
        One row per employee with a current contract, with `employment_status`,
        `primary_org_unit_id`, `first_start_date` and `last_end_date`.
    """
    current = current_rows(contracts).with_columns(is_active(reference_date).alias("active"))
    primary_units = (
        current.filter(pl.col("active"))
        .sort(["fte", "start_date", "contract_id"], descending=[True, False, False])
        .group_by("employee_id", maintain_order=True)
        .agg(pl.col("org_unit_id").first().alias("primary_org_unit_id"))
    )
    dates = current.group_by("employee_id").agg(
        pl.col("active").any().alias("has_active"),
        (pl.col("start_date") > reference_date).any().alias("has_future"),
        pl.col("start_date").min().alias("first_start_date"),
        pl.when(pl.col("end_date").is_null().any())
        .then(None)
        .otherwise(pl.col("end_date").max())
        .alias("last_end_date"),
    )
    return dates.join(primary_units, on="employee_id", how="left").select(
        "employee_id",
        pl.when("has_active")
        .then(pl.lit(STATUS_ACTIVE))
        .when("has_future")
        .then(pl.lit(STATUS_FUTURE))
        .otherwise(pl.lit(STATUS_LEFT))
        .alias("employment_status"),
        "primary_org_unit_id",
        "first_start_date",
        "last_end_date",
    )


def _managers(derivations: pl.DataFrame, organisations: pl.DataFrame) -> pl.DataFrame:
    """Find the manager of the primary unit, or of its parent when the employee manages the unit.

    Args:
        derivations: Frame with `employee_id` and `primary_org_unit_id`.
        organisations: `gold.hr_organisation` rows; the current versions are used.

    Returns:
        Frame with `employee_id` and `manager_employee_id`.
    """
    units = current_rows(organisations).select("org_unit_id", "parent_org_unit_id", "manager_employee_id")
    parents = units.select(
        pl.col("org_unit_id").alias("parent_org_unit_id"),
        pl.col("manager_employee_id").alias("parent_manager_employee_id"),
    )
    return (
        derivations.join(units, left_on="primary_org_unit_id", right_on="org_unit_id", how="left")
        .join(parents, on="parent_org_unit_id", how="left")
        .select(
            "employee_id",
            pl.when(pl.col("manager_employee_id") == pl.col("employee_id"))
            .then(pl.col("parent_manager_employee_id"))
            .otherwise(pl.col("manager_employee_id"))
            .alias("manager_employee_id"),
        )
    )


def build_employees(
    persons: pl.DataFrame, contracts: pl.DataFrame, organisations: pl.DataFrame, reference_date: date
) -> pl.DataFrame:
    """Build `gold.hr_employee` from the valid silver person versions and the gold contracts.

    Args:
        persons: Valid `silver.hr_person` rows.
        contracts: `gold.hr_contract` rows.
        organisations: `gold.hr_organisation` rows.
        reference_date: Date the derived status, primary unit and manager refer to.

    Returns:
        One row per person version with the columns of `EMPLOYEE_COLUMNS`. Only the current
        row carries the derivations; `modified_at` is the latest change of the person or of
        one of its contracts, including the end of a contract version, on every row.
    """
    versions = persons.select(
        pl.col("primaryCode").struct.field("code").alias("employee_id"),
        pl.col("givenName").alias("given_name"),
        pl.col("surnamePrefix").alias("surname_prefix"),
        pl.col("surname"),
        pl.col("displayName").alias("display_name"),
        pl.col("employee_status_source").alias("employment_status_source"),
        pl.col("modified_at"),
        *_deletion_columns(persons),
        *LOAD_COLUMNS,
    )
    contract_changes = contracts.group_by("employee_id").agg(
        pl.max_horizontal(pl.col("modified_at").max(), pl.col("valid_to").max()).alias("contract_modified_at")
    )
    derivations = _contract_derivations(contracts, reference_date)
    derivations = derivations.join(_managers(derivations, organisations), on="employee_id", how="left")
    derived_columns = [name for name in derivations.columns if name != "employee_id"]
    return (
        add_validity(versions, "employee_id")
        .join(contract_changes, on="employee_id", how="left")
        .with_columns(
            pl.max_horizontal(pl.col("modified_at").max().over("employee_id"), "contract_modified_at").alias(
                "modified_at"
            )
        )
        .join(derivations, on="employee_id", how="left")
        .with_columns(pl.when("is_current").then(pl.col(name)).alias(name) for name in derived_columns)
        .with_columns(
            pl.when("is_current").then(pl.col("employment_status").fill_null(STATUS_LEFT)).alias("employment_status")
        )
        .select(*EMPLOYEE_COLUMNS)
        .sort("employee_id", "valid_from")
    )


def status_check(employees: pl.DataFrame) -> dg.AssetCheckResult:
    """Build the WARN check result that compares the derived status with the source status.

    Args:
        employees: `gold.hr_employee` rows; the current rows are compared.

    Returns:
        A result that passes without mismatches and otherwise warns without blocking.
    """
    mismatched = (
        current_rows(employees)
        .filter(pl.col("employment_status").ne_missing(pl.col("employment_status_source")))
        .height
    )
    return dg.AssetCheckResult(
        check_name=STATUS_CHECK_NAME,
        passed=mismatched == 0,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={MISMATCH_COUNT_KEY: mismatched},
    )


def cycle_units(units: pl.DataFrame) -> list[str]:
    """Find the units that reach themselves through their parents.

    Args:
        units: Frame with `org_unit_id` and `parent_org_unit_id`, one row per unit.

    Returns:
        The sorted `org_unit_id` values of the units on a cycle.
    """
    if units.is_empty():
        return []
    parents = units.select(pl.col("org_unit_id").alias("ancestor"), pl.col("parent_org_unit_id").alias("next_ancestor"))
    walk = units.select("org_unit_id", pl.col("parent_org_unit_id").alias("ancestor"))
    found: list[pl.Series] = []
    # After `units.height` steps a chain without a cycle has reached the top and the inner join drops it.
    for _ in range(units.height):
        found.append(walk.filter(pl.col("ancestor") == pl.col("org_unit_id"))["org_unit_id"])
        walk = walk.join(parents, on="ancestor", how="inner").select(
            "org_unit_id", pl.col("next_ancestor").alias("ancestor")
        )
        if walk.is_empty():
            break
    return sorted(set(pl.concat(found).to_list()))


def tree_check(organisations: pl.DataFrame) -> dg.AssetCheckResult:
    """Build the ERROR check result for the unit tree: one top unit and no cycle.

    Args:
        organisations: `gold.hr_organisation` rows; the current rows are checked.

    Returns:
        A result that passes with one top unit and no cycle.
    """
    units = current_rows(organisations)
    root_count = units.filter(pl.col("parent_org_unit_id").is_null()).height
    cycles = cycle_units(units)
    return dg.AssetCheckResult(
        check_name=TREE_CHECK_NAME,
        passed=root_count == 1 and not cycles,
        severity=dg.AssetCheckSeverity.ERROR,
        metadata={ROOT_COUNT_KEY: root_count, CYCLE_UNITS_KEY: CYCLE_SEPARATOR.join(cycles)},
    )


def watermark_metadata(frame: pl.DataFrame) -> dict[str, dg.MetadataValue]:
    """Build the watermark metadata of a gold frame.

    Args:
        frame: A gold table with a `modified_at` column.

    Returns:
        The highest `modified_at` as UTC text under `hhs/max_modified_at`, or a null value
        when the frame has no `modified_at` value.
    """
    latest = frame.get_column("modified_at").max()
    if latest is None:
        return {MAX_MODIFIED_AT_KEY: dg.MetadataValue.null()}
    return {MAX_MODIFIED_AT_KEY: dg.MetadataValue.text(format_utc_micros(latest))}


def _silver_in(entity: str) -> dg.AssetIn:
    """Input of the valid silver table of an entity."""
    return dg.AssetIn(key=[SILVER_SCHEMA, f"hr_{entity}"])


def _gold_in(entity: str) -> dg.AssetIn:
    """Input of the gold table of an entity."""
    return dg.AssetIn(key=[GOLD_SCHEMA, f"hr_{entity}"])


_ORGANISATION_KEY = dg.AssetKey([GOLD_SCHEMA, "hr_organisation"])


@dg.asset(
    key=_ORGANISATION_KEY,
    ins={"organisations": _silver_in("organisation")},
    check_specs=[dg.AssetCheckSpec(TREE_CHECK_NAME, asset=_ORGANISATION_KEY)],
)
def gold_hr_organisation(organisations: pl.LazyFrame) -> Iterator[dg.Output[pl.DataFrame] | dg.AssetCheckResult]:
    """Build `gold.hr_organisation` from `silver.hr_organisation` and check its tree."""
    frame = build_organisations(organisations.collect())
    lineage = passthrough_lineage(frame.columns, dg.AssetKey([SILVER_SCHEMA, "hr_organisation"]), ORGANISATION_LINEAGE)
    yield dg.Output(frame, metadata={**lineage, **watermark_metadata(frame)})
    yield tree_check(frame)


def make_gold_contract_asset(employments: str) -> dg.AssetsDefinition:
    """Build the `gold.hr_contract` asset over `silver.hr_<employments>`.

    Args:
        employments: Entity name of the silver employments table, such as `employment`.

    Returns:
        The asset that builds `gold.hr_contract` from those employments.
    """

    @dg.asset(
        key=[GOLD_SCHEMA, "hr_contract"],
        ins={
            "employments": _silver_in(employments),
            "persons": _silver_in("person"),
            "organisations": _silver_in("organisation"),
        },
    )
    def gold_hr_contract(
        employments: pl.LazyFrame, persons: pl.LazyFrame, organisations: pl.LazyFrame
    ) -> dg.Output[pl.DataFrame]:
        """Build `gold.hr_contract` from the valid silver employments, persons and organisations."""
        frame = build_contracts(employments.collect(), persons.collect(), organisations.collect())
        return dg.Output(frame, metadata=watermark_metadata(frame))

    return gold_hr_contract


_EMPLOYEE_KEY = dg.AssetKey([GOLD_SCHEMA, "hr_employee"])


@dg.asset(
    key=_EMPLOYEE_KEY,
    ins={
        "persons": _silver_in("person"),
        "contracts": _gold_in("contract"),
        "organisations": _gold_in("organisation"),
    },
    check_specs=[dg.AssetCheckSpec(STATUS_CHECK_NAME, asset=_EMPLOYEE_KEY)],
)
def gold_hr_employee(
    persons: pl.LazyFrame, contracts: pl.LazyFrame, organisations: pl.LazyFrame
) -> Iterator[dg.Output[pl.DataFrame] | dg.AssetCheckResult]:
    """Build `gold.hr_employee` for today and check its status against the source status."""
    employees = build_employees(
        persons.collect(), contracts.collect(), organisations.collect(), datetime.now(UTC).date()
    )
    yield dg.Output(employees, metadata=watermark_metadata(employees))
    yield status_check(employees)


GOLD_ASSET_KEYS: list[dg.AssetKey] = [
    _ORGANISATION_KEY,
    dg.AssetKey([GOLD_SCHEMA, "hr_contract"]),
    _EMPLOYEE_KEY,
]


def make_gold_assets(employments: str) -> list[dg.AssetsDefinition]:
    """Build the three gold assets, with the contracts read from `silver.hr_<employments>`.

    Args:
        employments: Entity name of the silver employments table.

    Returns:
        The organisation, contract and employee assets.
    """
    return [gold_hr_organisation, make_gold_contract_asset(employments), gold_hr_employee]
