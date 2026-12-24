# SPDX-License-Identifier: MPL-2.0
"""Rule evaluation, latest-version split and Dagster assets of the silver layer."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import NamedTuple

import dagster as dg
import polars as pl

from etl.lineage import passthrough_lineage
from etl.rules import (
    COST_CENTRE_CODE_TYPE,
    EMPLOYEE_ROLE,
    IDENTIFIER_TYPE,
    ORGANISATION_CODE_TYPE,
    ORGANISATION_ID_NAMESPACE,
    PERSON_ID_NAMESPACE,
    stable_uuid,
)

RULE_COLUMN = "rejection_rule"
SUPERSEDED_COLUMN = "superseded"
LOAD_COLUMNS = ["_dlt_load_id", "_dlt_id"]
VERSION_ORDER = ["mutatiedatum", *LOAD_COLUMNS]
VALID_VERSION_ORDER = ["modified_at", *LOAD_COLUMNS]
PERSON_STATUSES = ["A", "U", "T"]
ORGANISATION_TYPES = ["root", "faculty", "department"]
EMPLOYER_ID = "DH"
FTE_MAX = Decimal("1.2")
FTE_DTYPE = pl.Decimal(5, 4)
DEPARTMENT_TYPE = "department"
FIXED_TERM_TYPE = "temporary_fixed"
CONTRACT_TYPES = {"V": "permanent", "vast": "permanent", "T": FIXED_TERM_TYPE, "tijdelijk": FIXED_TERM_TYPE}
SILVER_SCHEMA = "silver"
BRONZE_SCHEMA = "bronze"
DUCKLAKE_IO_MANAGER_KEY = "io_manager"
DELETED_AT_COLUMN = "deleted_at"
REJECTED_COUNT_KEY = "rejected"
SUPERSEDED_COUNT_KEY = "superseded"
ROW_INDEX = "_row"
PERSON_LINEAGE: dict[str, pl.Expr] = {
    "personId": pl.col("employee_id"),
    "primaryCode": pl.col("employee_id"),
    "givenName": pl.col("voornaam"),
    "surnamePrefix": pl.col("tussenvoegsel"),
    "surname": pl.col("achternaam"),
    "displayName": pl.struct("voornaam", "tussenvoegsel", "achternaam"),
    "affiliations": pl.lit(None),
    "activeEnrolment": pl.lit(None),
    "employee_status_source": pl.col("status"),
    "modified_at": pl.col("mutatiedatum"),
}
PERSON_RULE_SOURCES = pl.struct("employee_id", "achternaam", "status")
PERSON_SUPERSEDED_SOURCES = pl.struct("employee_id", *VERSION_ORDER)


class SilverSplit(NamedTuple):
    """Valid rows and rejected versions."""

    valid: pl.DataFrame
    rejected: pl.DataFrame


def first_failed_rule(rules: Mapping[str, pl.Expr]) -> pl.Expr:
    """Build an expression with the name of the first violated rule.

    Args:
        rules: Rule name to violation expression, in priority order.

    Returns:
        Expression that gives the first rule name whose expression is true, else null.
        A null result of a rule counts as not violated.
    """
    return pl.coalesce([pl.when(expr.fill_null(value=False)).then(pl.lit(name)) for name, expr in rules.items()])


def latest_versions(frame: pl.DataFrame, key: str, order_by: Sequence[str]) -> pl.DataFrame:
    """Keep the row with the highest `order_by` values per key.

    Args:
        frame: Rows with several versions per key.
        key: Column that identifies the entity.
        order_by: Columns that order the versions, oldest first.

    Returns:
        One row per key.
    """
    return frame.sort(list(order_by)).unique(subset=key, keep="last", maintain_order=True)


def add_validity(versions: pl.DataFrame, key: str) -> pl.DataFrame:
    """Turn versions into half-open validity intervals per key.

    Args:
        versions: Rows with the columns of `VALID_VERSION_ORDER`.
        key: Column that identifies the entity.

    Returns:
        One row per `(key, modified_at)`, the highest in `VALID_VERSION_ORDER`, with
        `valid_from`, `valid_to` (null for the last version) and `is_current`, sorted
        on `key` and `valid_from`. A version with a `DELETED_AT_COLUMN` value ends at the
        earlier of that value and the next `valid_from`. The column stays in the output.
    """
    next_start = pl.col("valid_from").shift(-1).over(key)
    valid_to = pl.min_horizontal(next_start, DELETED_AT_COLUMN) if DELETED_AT_COLUMN in versions.columns else next_start
    return (
        versions.sort(key, *VALID_VERSION_ORDER)
        .unique(subset=[key, "modified_at"], keep="last", maintain_order=True)
        .with_columns(pl.col("modified_at").alias("valid_from"))
        .with_columns(valid_to.alias("valid_to"))
        .with_columns(pl.col("valid_to").is_null().alias("is_current"))
    )


def split_latest(versions: pl.DataFrame, key: str) -> SilverSplit:
    """Split versions into valid rows and rejected rows.

    Args:
        versions: Rows with `RULE_COLUMN` and the columns of `VERSION_ORDER`.
        key: Column that identifies the entity.

    Returns:
        All rows without a violated rule as `valid` (without `RULE_COLUMN`), and all rows
        with a violated rule as `rejected`, sorted on `VERSION_ORDER`. The Boolean
        `SUPERSEDED_COLUMN` of a rejected row is true when its key has a later version in
        `VERSION_ORDER`. A row with a null key has no later version, so it is false there.
    """
    valid = versions.filter(pl.col(RULE_COLUMN).is_null()).drop(RULE_COLUMN)
    superseded = pl.col(key).is_not_null() & ~pl.col(key).is_last_distinct()
    flagged = versions.sort(VERSION_ORDER).with_columns(superseded.alias(SUPERSEDED_COLUMN))
    return SilverSplit(valid=valid, rejected=flagged.filter(pl.col(RULE_COLUMN).is_not_null()))


def _clean_text(column: str) -> pl.Expr:
    """Strip a text column and turn an empty string into null."""
    stripped = pl.col(column).str.strip_chars()
    return pl.when(stripped != "").then(stripped)


def _title_if_upper(column: str) -> pl.Expr:
    """Clean a text column and title-case it only when it is all upper case."""
    cleaned = _clean_text(column)
    return pl.when(cleaned == cleaned.str.to_uppercase()).then(cleaned.str.to_titlecase()).otherwise(cleaned)


def _split_rules(bronze: pl.DataFrame, versions: pl.DataFrame, rules: Mapping[str, pl.Expr], key: str) -> SilverSplit:
    """Evaluate the rules and split the versions on the cleaned key.

    Args:
        bronze: Bronze rows as delivered.
        versions: The bronze rows with their cleaned `c_*` columns.
        rules: Rule name to violation expression, in priority order.
        key: Cleaned column that identifies the entity.

    Returns:
        Valid rows with their `c_*` columns, and the rejected rows as the bronze rows
        as delivered plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`.
    """
    split = split_latest(versions.with_columns(first_failed_rule(rules).alias(RULE_COLUMN)), key)
    rejected = split.rejected.select(*bronze.columns, RULE_COLUMN, SUPERSEDED_COLUMN)
    return SilverSplit(valid=split.valid, rejected=rejected)


def clean_persons(bronze: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze person version.

    Args:
        bronze: Bronze `hr_employee` rows with the dlt load columns.

    Returns:
        Valid rows as `silver.hr_person` columns, and the rejected versions
        as the bronze rows as delivered plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`.
    """
    versions = bronze.with_columns(
        _clean_text("employee_id").alias("c_employee_id"),
        _title_if_upper("voornaam").alias("c_voornaam"),
        _clean_text("tussenvoegsel").str.to_lowercase().alias("c_tussenvoegsel"),
        _title_if_upper("achternaam").alias("c_achternaam"),
        _clean_text("status").alias("c_status"),
    )
    rules = {
        "employee_id_missing": pl.col("c_employee_id").is_null(),
        "surname_missing": pl.col("c_achternaam").is_null(),
        "status_unknown": ~pl.col("c_status").fill_null("").is_in(PERSON_STATUSES),
    }
    split = _split_rules(bronze, versions, rules, "c_employee_id")
    return SilverSplit(valid=_person_columns(split.valid), rejected=split.rejected)


def _person_columns(valid: pl.DataFrame) -> pl.DataFrame:
    """Map valid person rows with their cleaned `c_*` columns to the `silver.hr_person` columns."""
    return valid.select(
        stable_uuid(PERSON_ID_NAMESPACE, valid["c_employee_id"]).alias("personId"),
        pl.struct(
            pl.lit(IDENTIFIER_TYPE).alias("codeType"),
            pl.col("c_employee_id").alias("code"),
        ).alias("primaryCode"),
        pl.col("c_voornaam").alias("givenName"),
        pl.col("c_tussenvoegsel").alias("surnamePrefix"),
        pl.col("c_achternaam").alias("surname"),
        pl.concat_str(["c_voornaam", "c_tussenvoegsel", "c_achternaam"], separator=" ", ignore_nulls=True).alias(
            "displayName"
        ),
        pl.lit([EMPLOYEE_ROLE], dtype=pl.List(pl.String)).alias("affiliations"),
        pl.lit(value=False).alias("activeEnrolment"),
        pl.col("c_status").alias("employee_status_source"),
        pl.col("mutatiedatum").dt.convert_time_zone("UTC").alias("modified_at"),
        *LOAD_COLUMNS,
    )


def clean_organisations(bronze: pl.DataFrame, persons: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze organisation unit version.

    Args:
        bronze: Bronze `hr_organisation_unit` rows with the dlt load columns.
        persons: Valid `silver.hr_person` rows. Their `primaryCode.code` values are the known managers.

    Returns:
        Valid rows as `silver.hr_organisation` columns, and the rejected versions
        as the bronze rows as delivered plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`.
    """
    versions = bronze.with_columns(
        _clean_text("org_unit_id").alias("c_org_unit_id"),
        _clean_text("naam").alias("c_naam"),
        _clean_text("afkorting").alias("c_afkorting"),
        _clean_text("parent_id").alias("c_parent_id"),
        _clean_text("type").alias("c_type"),
        _clean_text("kostenplaats").alias("c_kostenplaats"),
        _clean_text("leidinggevende_id").alias("c_leidinggevende_id"),
    )
    manager_ids = persons["primaryCode"].struct.field("code").drop_nulls().unique().implode()
    own_rules = {
        "org_unit_id_missing": pl.col("c_org_unit_id").is_null(),
        "name_missing": pl.col("c_naam").is_null(),
        "type_unknown": ~pl.col("c_type").fill_null("").is_in(ORGANISATION_TYPES),
        "cost_centre_missing": pl.col("c_kostenplaats").is_null(),
    }
    manager_rule = {
        # A null manager is a violation: the model requires a manager from hr_person.
        "manager_unknown": ~pl.col("c_leidinggevende_id").fill_null("").is_in(manager_ids),
    }
    valid_unit_ids = (
        versions.filter(first_failed_rule({**own_rules, **manager_rule}).is_null())["c_org_unit_id"]
        .drop_nulls()
        .unique()
        .implode()
    )
    rules = {
        **own_rules,
        # A null parent is the top unit.
        "parent_unknown": pl.col("c_parent_id").is_not_null() & ~pl.col("c_parent_id").is_in(valid_unit_ids),
        **manager_rule,
    }
    split = _split_rules(bronze, versions, rules, "c_org_unit_id")
    return SilverSplit(valid=_organisation_columns(split.valid), rejected=split.rejected)


def _organisation_columns(valid: pl.DataFrame) -> pl.DataFrame:
    """Map valid unit rows with their cleaned `c_*` columns to the `silver.hr_organisation` columns."""
    return valid.select(
        stable_uuid(ORGANISATION_ID_NAMESPACE, valid["c_org_unit_id"]).alias("organisationId"),
        pl.struct(
            pl.lit(ORGANISATION_CODE_TYPE).alias("codeType"),
            pl.col("c_org_unit_id").alias("code"),
        ).alias("primaryCode"),
        pl.col("c_naam").alias("name"),
        pl.col("c_afkorting").alias("shortName"),
        stable_uuid(ORGANISATION_ID_NAMESPACE, valid["c_parent_id"]).alias("parentId"),
        pl.col("c_type").alias("organisationType"),
        pl.concat_list(
            pl.struct(
                pl.lit(COST_CENTRE_CODE_TYPE).alias("codeType"),
                pl.col("c_kostenplaats").alias("code"),
            )
        ).alias("otherCodes"),
        pl.struct(pl.col("c_leidinggevende_id").alias("manager_person_id")).alias("ext"),
        pl.col("mutatiedatum").dt.convert_time_zone("UTC").alias("modified_at"),
        *LOAD_COLUMNS,
    )


def _has_reference_at(versions: pl.DataFrame, references: pl.DataFrame, code_column: str) -> pl.Series:
    """Check per version whether a reference with its code is valid at its mutatiedatum.

    Args:
        versions: Contract versions with `mutatiedatum` and the cleaned code in `code_column`.
        references: Columns `code`, `valid_from` (null for an open start) and `valid_to`
            (null for an open end).
        code_column: Column of `versions` with the code to look up.

    Returns:
        Boolean series in the order of `versions`, true when a reference with the same code
        has `valid_from <= mutatiedatum < valid_to`, compared in UTC. A null code has no reference.
    """
    indexed = versions.select(
        pl.col(code_column).alias("code"),
        pl.col("mutatiedatum").dt.convert_time_zone("UTC").alias("at"),
    ).with_row_index(ROW_INDEX)
    known = references.select(
        "code",
        pl.col("valid_from", "valid_to").dt.convert_time_zone("UTC"),
        pl.lit(value=True).alias("known"),
    )
    contains = (
        pl.col("known")
        & (pl.col("valid_from").is_null() | (pl.col("valid_from") <= pl.col("at")))
        & (pl.col("valid_to").is_null() | (pl.col("at") < pl.col("valid_to")))
    )
    hits = (
        indexed.join(known, on="code", how="left")
        .group_by(ROW_INDEX)
        .agg(contains.fill_null(value=False).any().alias("hit"))
        .sort(ROW_INDEX)
    )
    return hits["hit"]


EMPLOYMENT_ROW_RULES: dict[str, pl.Expr] = {
    "contract_id_missing": pl.col("c_contract_id").is_null(),
    "contract_type_unknown": pl.col("c_type").is_null(),
    "fte_missing": pl.col("fte").is_null(),
    # A null fte gives null, which counts as not violated: fte_missing covers it.
    # The range applies to the value as silver stores it, rounded to the scale of FTE_DTYPE.
    "fte_out_of_range": (pl.col("fte").round(FTE_DTYPE.scale) <= 0) | (pl.col("fte").round(FTE_DTYPE.scale) > FTE_MAX),
    "start_date_missing": pl.col("startdatum").is_null(),
    # A null end or start date gives null: the open end is valid and a missing start has its own rule.
    "end_before_start": pl.col("einddatum") < pl.col("startdatum"),
    "end_date_missing": (pl.col("c_type") == FIXED_TERM_TYPE) & pl.col("einddatum").is_null(),
}
EMPLOYMENT_REFERENCE_RULES: dict[str, pl.Expr] = {
    "person_unknown": ~pl.col("c_person_found"),
    "organisation_not_department": ~pl.col("c_department_found"),
    # An empty cost centre means the cost centre of the unit, so only a filled one is checked.
    "cost_centre_unknown": pl.col("c_kostenplaats").is_not_null() & ~pl.col("c_cost_centre_found"),
}
EMPLOYMENT_RULE_ORDER: tuple[str, ...] = (
    "contract_id_missing",
    "person_unknown",
    "organisation_not_department",
    "contract_type_unknown",
    "fte_missing",
    "fte_out_of_range",
    "start_date_missing",
    "end_before_start",
    "end_date_missing",
    "cost_centre_unknown",
)


def employment_versions(bronze: pl.DataFrame) -> pl.DataFrame:
    """Add the cleaned `c_*` columns to every bronze contract version.

    Args:
        bronze: Bronze `hr_contract` rows with the dlt load columns.

    Returns:
        The bronze rows plus `c_contract_id`, `c_employee_id`, `c_org_unit_id`, `c_kostenplaats` and `c_type`.
    """
    return bronze.with_columns(
        _clean_text("contract_id").alias("c_contract_id"),
        _clean_text("employee_id").alias("c_employee_id"),
        _clean_text("org_unit_id").alias("c_org_unit_id"),
        _clean_text("kostenplaats").alias("c_kostenplaats"),
        _clean_text("contracttype")
        .replace_strict(CONTRACT_TYPES, default=None, return_dtype=pl.String)
        .alias("c_type"),
    )


def with_reference_columns(versions: pl.DataFrame, persons: pl.DataFrame, organisations: pl.DataFrame) -> pl.DataFrame:
    """Add the reference lookups that `EMPLOYMENT_REFERENCE_RULES` read.

    Args:
        versions: Output of `employment_versions`.
        persons: Valid `silver.hr_person` rows. Their codes are the known persons.
        organisations: Valid `silver.hr_organisation` rows. They give the validity interval of
            each unit version. The first version of a unit also holds before its own date.
            A contract version is checked against the unit versions valid at its `mutatiedatum`.

    Returns:
        The versions plus `c_person_found`, `c_department_found` and `c_cost_centre_found`.
    """
    person_codes = persons["primaryCode"].struct.field("code").drop_nulls().unique().implode()
    intervals = add_validity(organisations, "organisationId").with_columns(
        pl.when(~pl.col("organisationId").is_first_distinct()).then(pl.col("valid_from")).alias("valid_from")
    )
    departments = intervals.filter(pl.col("organisationType") == DEPARTMENT_TYPE).select(
        pl.col("primaryCode").struct.field("code").alias("code"), "valid_from", "valid_to"
    )
    cost_centres = (
        intervals.select("otherCodes", "valid_from", "valid_to")
        .explode("otherCodes")
        .select(pl.col("otherCodes").struct.field("code").alias("code"), "valid_from", "valid_to")
    )
    return versions.with_columns(
        pl.col("c_employee_id").fill_null("").is_in(person_codes).alias("c_person_found"),
        _has_reference_at(versions, departments, "c_org_unit_id").alias("c_department_found"),
        _has_reference_at(versions, cost_centres, "c_kostenplaats").alias("c_cost_centre_found"),
    )


def clean_employment_rows(bronze: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze contract version on its own columns only.

    Args:
        bronze: Bronze `hr_contract` rows with the dlt load columns.

    Returns:
        Valid rows as `silver.hr_employment` columns, and the rejected versions
        as the bronze rows as delivered plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`.
    """
    versions = employment_versions(bronze)
    rules = {name: EMPLOYMENT_ROW_RULES[name] for name in EMPLOYMENT_RULE_ORDER if name in EMPLOYMENT_ROW_RULES}
    split = _split_rules(bronze, versions, rules, "c_contract_id")
    return SilverSplit(valid=_employment_columns(split.valid), rejected=split.rejected)


def clean_employments(bronze: pl.DataFrame, persons: pl.DataFrame, organisations: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze contract version.

    Args:
        bronze: Bronze `hr_contract` rows with the dlt load columns.
        persons: Valid `silver.hr_person` rows. Their codes are the known persons.
        organisations: Valid `silver.hr_organisation` rows. They give the validity interval of
            each unit version. The first version of a unit also holds before its own date.
            A contract version is checked against the unit versions valid at its `mutatiedatum`.

    Returns:
        Valid rows as `silver.hr_employment` columns, and the rejected versions
        as the bronze rows as delivered plus `RULE_COLUMN` and `SUPERSEDED_COLUMN`.
    """
    versions = with_reference_columns(employment_versions(bronze), persons, organisations)
    all_rules = {**EMPLOYMENT_ROW_RULES, **EMPLOYMENT_REFERENCE_RULES}
    rules = {name: all_rules[name] for name in EMPLOYMENT_RULE_ORDER}
    split = _split_rules(bronze, versions, rules, "c_contract_id")
    return SilverSplit(valid=_employment_columns(split.valid), rejected=split.rejected)


def _employment_columns(valid: pl.DataFrame) -> pl.DataFrame:
    """Map valid contract rows with their cleaned `c_*` columns to the `silver.hr_employment` columns."""
    fte = pl.col("fte").cast(FTE_DTYPE)
    return valid.select(
        pl.col("c_contract_id").alias("employment_id"),
        stable_uuid(PERSON_ID_NAMESPACE, valid["c_employee_id"]).alias("person_id"),
        stable_uuid(ORGANISATION_ID_NAMESPACE, valid["c_org_unit_id"]).alias("organisation_id"),
        pl.col("c_kostenplaats").alias("cost_centre_code"),
        pl.col("c_type").alias("employment_type"),
        fte.alias("fte"),
        fte.alias("fte_total"),
        pl.lit(EMPLOYER_ID).alias("employer_id"),
        pl.col("startdatum").alias("start_date"),
        pl.col("einddatum").alias("end_date"),
        pl.col("mutatiedatum").dt.convert_time_zone("UTC").alias("modified_at"),
        *LOAD_COLUMNS,
    )


SilverOutputs = tuple[dg.Output[pl.DataFrame], dg.Output[pl.DataFrame]]


def silver_outs(entity: str) -> dict[str, dg.AssetOut]:
    """Build the `valid` and `rejected` outs with the keys `silver.hr_<entity>` and `silver.hr_<entity>_rejected`."""
    return {
        "valid": dg.AssetOut(key=[SILVER_SCHEMA, f"hr_{entity}"]),
        "rejected": dg.AssetOut(key=[SILVER_SCHEMA, f"hr_{entity}_rejected"]),
    }


def bronze_in(table: str) -> dg.AssetIn:
    """Build the input of bronze table `hr_<table>`, loaded from DuckLake by the default IO manager."""
    return dg.AssetIn(key=[BRONZE_SCHEMA, f"hr_{table}"], input_manager_key=DUCKLAKE_IO_MANAGER_KEY)


def silver_in(entity: str) -> dg.AssetIn:
    """Build the input of silver table `hr_<entity>`."""
    return dg.AssetIn(key=[SILVER_SCHEMA, f"hr_{entity}"])


def as_outputs(
    split: SilverSplit,
    valid_metadata: Mapping[str, dg.MetadataValue] | None = None,
    rejected_metadata: Mapping[str, dg.MetadataValue] | None = None,
) -> SilverOutputs:
    """Wrap a split as the `valid` and `rejected` outputs.

    The `rejected` output has the count of rows that are not superseded as `REJECTED_COUNT_KEY`
    metadata, and the count of superseded rows as `SUPERSEDED_COUNT_KEY` metadata.

    Args:
        split: The valid rows and the rejected versions.
        valid_metadata: Extra metadata of the `valid` output.
        rejected_metadata: Extra metadata of the `rejected` output.

    Returns:
        The `valid` and `rejected` outputs.
    """
    current = split.rejected.filter(~pl.col(SUPERSEDED_COLUMN)).height
    counts = {REJECTED_COUNT_KEY: current, SUPERSEDED_COUNT_KEY: split.rejected.height - current}
    return (
        dg.Output(split.valid, metadata=dict(valid_metadata or {})),
        dg.Output(split.rejected, metadata={**counts, **(rejected_metadata or {})}),
    )


@dg.multi_asset(name="silver_hr_person", outs=silver_outs("person"), ins={"bronze": bronze_in("employee")})
def silver_hr_person(bronze: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze employee versions into `silver.hr_person`."""
    split = clean_persons(bronze.collect())
    upstream = dg.AssetKey([BRONZE_SCHEMA, "hr_employee"])
    return as_outputs(
        split,
        passthrough_lineage(split.valid.columns, upstream, PERSON_LINEAGE),
        passthrough_lineage(
            split.rejected.columns,
            upstream,
            {RULE_COLUMN: PERSON_RULE_SOURCES, SUPERSEDED_COLUMN: PERSON_SUPERSEDED_SOURCES},
        ),
    )


@dg.multi_asset(
    name="silver_hr_organisation",
    outs=silver_outs("organisation"),
    ins={"bronze": bronze_in("organisation_unit"), "persons": silver_in("person")},
)
def silver_hr_organisation(bronze: pl.LazyFrame, persons: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze organisation unit versions into `silver.hr_organisation`."""
    return as_outputs(clean_organisations(bronze.collect(), persons.collect()))


@dg.multi_asset(
    name="silver_hr_employment",
    outs=silver_outs("employment"),
    ins={
        "bronze": bronze_in("contract"),
        "persons": silver_in("person"),
        "organisations": silver_in("organisation"),
    },
)
def silver_hr_employment(bronze: pl.LazyFrame, persons: pl.LazyFrame, organisations: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze contract versions into `silver.hr_employment`."""
    return as_outputs(clean_employments(bronze.collect(), persons.collect(), organisations.collect()))


SILVER_ASSETS: list[dg.AssetsDefinition] = [silver_hr_person, silver_hr_organisation, silver_hr_employment]
