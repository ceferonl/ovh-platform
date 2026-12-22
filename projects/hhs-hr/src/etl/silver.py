# SPDX-License-Identifier: MPL-2.0
"""Rule evaluation, latest-version split and Dagster assets of the silver layer."""

import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import NamedTuple

import dagster as dg
import polars as pl

from etl.lineage import passthrough_lineage

RULE_COLUMN = "rejection_rule"
VERSION_ORDER = ["mutatiedatum", "_dlt_load_id", "_dlt_id"]
PERSON_ID_NAMESPACE = uuid.UUID("bf338ab9-5755-4c18-8d87-fc716194b69b")
PERSON_STATUSES = ["A", "U", "T"]
IDENTIFIER_TYPE = "identifier"
EMPLOYEE_ROLE = "employee"
ORGANISATION_ID_NAMESPACE = uuid.UUID("811677a5-559c-4cac-b1a9-83ea18732c98")
ORGANISATION_TYPES = ["root", "faculty", "department"]
ORGANISATION_CODE_TYPE = "organisation_id"
COST_CENTRE_CODE_TYPE = "x-cost_centre"
EMPLOYER_ID = "DH"
FTE_MAX = Decimal("1.2")
FTE_DTYPE = pl.Decimal(5, 4)
DEPARTMENT_TYPE = "department"
FIXED_TERM_TYPE = "temporary_fixed"
CONTRACT_TYPES = {"V": "permanent", "vast": "permanent", "T": FIXED_TERM_TYPE, "tijdelijk": FIXED_TERM_TYPE}
SILVER_SCHEMA = "silver"
BRONZE_SCHEMA = "bronze"
DUCKLAKE_IO_MANAGER_KEY = "io_manager"
REJECTED_COUNT_KEY = "rejected"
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


class SilverSplit(NamedTuple):
    """Valid rows and rejected latest versions."""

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


def split_latest(versions: pl.DataFrame, key: str) -> SilverSplit:
    """Split versions into valid rows and rejected latest versions.

    Args:
        versions: Rows with `RULE_COLUMN` and the columns of `VERSION_ORDER`.
        key: Column that identifies the entity.

    Returns:
        All rows without a violated rule as `valid` (without `RULE_COLUMN`), and the latest
        version per key as `rejected` when that version violates a rule. A row with a null
        key has no later version, so it is rejected when it violates a rule.
    """
    valid = versions.filter(pl.col(RULE_COLUMN).is_null()).drop(RULE_COLUMN)
    keyed = versions.filter(pl.col(key).is_not_null())
    unkeyed = versions.filter(pl.col(key).is_null())
    latest = pl.concat([latest_versions(keyed, key, VERSION_ORDER), unkeyed])
    return SilverSplit(valid=valid, rejected=latest.filter(pl.col(RULE_COLUMN).is_not_null()))


def stable_uuid(namespace: uuid.UUID, codes: pl.Series) -> pl.Series:
    """Derive a stable uuid string from each code.

    Args:
        namespace: Namespace of the uuid5 values.
        codes: String codes, possibly with nulls.

    Returns:
        String series with `str(uuid5(namespace, code))` per code, null where the code is null.
    """
    lookup = {code: str(uuid.uuid5(namespace, code)) for code in codes.drop_nulls().unique().to_list()}
    return codes.replace_strict(lookup, default=None, return_dtype=pl.String)


def _clean_text(column: str) -> pl.Expr:
    """Strip a text column and turn an empty string into null."""
    stripped = pl.col(column).str.strip_chars()
    return pl.when(stripped != "").then(stripped)


def _split_rules(bronze: pl.DataFrame, versions: pl.DataFrame, rules: Mapping[str, pl.Expr], key: str) -> SilverSplit:
    """Evaluate the rules and split the latest versions on the cleaned key.

    Args:
        bronze: Bronze rows as delivered.
        versions: The bronze rows with their cleaned `c_*` columns.
        rules: Rule name to violation expression, in priority order.
        key: Cleaned column that identifies the entity.

    Returns:
        Valid rows with their `c_*` columns, and the rejected rows as the bronze rows
        as delivered plus `RULE_COLUMN`.
    """
    split = split_latest(versions.with_columns(first_failed_rule(rules).alias(RULE_COLUMN)), key)
    return SilverSplit(valid=split.valid, rejected=split.rejected.select(*bronze.columns, RULE_COLUMN))


def clean_persons(bronze: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze person version.

    Args:
        bronze: Bronze `hr_employee` rows with the dlt load columns.

    Returns:
        Valid rows as `silver.hr_person` columns, and the rejected latest versions
        as the bronze rows as delivered plus `RULE_COLUMN`.
    """
    versions = bronze.with_columns(
        _clean_text("employee_id").alias("c_employee_id"),
        _clean_text("voornaam").str.to_titlecase().alias("c_voornaam"),
        _clean_text("tussenvoegsel").str.to_lowercase().alias("c_tussenvoegsel"),
        _clean_text("achternaam").str.to_titlecase().alias("c_achternaam"),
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
    )


def clean_organisations(bronze: pl.DataFrame, persons: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze organisation unit version.

    Args:
        bronze: Bronze `hr_organisation_unit` rows with the dlt load columns.
        persons: Valid `silver.hr_person` rows. Their `primaryCode.code` values are the known managers.

    Returns:
        Valid rows as `silver.hr_organisation` columns, and the rejected latest versions
        as the bronze rows as delivered plus `RULE_COLUMN`.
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
    unit_ids = versions["c_org_unit_id"].drop_nulls().unique().implode()
    manager_ids = persons["primaryCode"].struct.field("code").drop_nulls().unique().implode()
    rules = {
        "org_unit_id_missing": pl.col("c_org_unit_id").is_null(),
        "name_missing": pl.col("c_naam").is_null(),
        "type_unknown": ~pl.col("c_type").fill_null("").is_in(ORGANISATION_TYPES),
        "cost_centre_missing": pl.col("c_kostenplaats").is_null(),
        # A null parent is the top unit.
        "parent_unknown": pl.col("c_parent_id").is_not_null() & ~pl.col("c_parent_id").is_in(unit_ids),
        # A null manager is a violation: the model requires a manager from hr_person.
        "manager_unknown": ~pl.col("c_leidinggevende_id").fill_null("").is_in(manager_ids),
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
    )


def clean_employments(bronze: pl.DataFrame, persons: pl.DataFrame, organisations: pl.DataFrame) -> SilverSplit:
    """Type, clean and validate every bronze contract version.

    Args:
        bronze: Bronze `hr_contract` rows with the dlt load columns.
        persons: Valid `silver.hr_person` rows. Their latest versions are the known persons.
        organisations: Valid `silver.hr_organisation` rows. Their latest versions give the
            departments and the known cost centres.

    Returns:
        Valid rows as `silver.hr_employment` columns, and the rejected latest versions
        as the bronze rows as delivered plus `RULE_COLUMN`.
    """
    latest_persons = latest_versions(persons, "personId", ["modified_at"])
    latest_units = latest_versions(organisations, "organisationId", ["modified_at"])
    person_codes = latest_persons["primaryCode"].struct.field("code").drop_nulls().unique().implode()
    department_codes = (
        latest_units.filter(pl.col("organisationType") == DEPARTMENT_TYPE)["primaryCode"]
        .struct.field("code")
        .drop_nulls()
        .unique()
        .implode()
    )
    cost_centres = latest_units["otherCodes"].explode().struct.field("code").drop_nulls().unique().implode()
    versions = bronze.with_columns(
        _clean_text("contract_id").alias("c_contract_id"),
        _clean_text("employee_id").alias("c_employee_id"),
        _clean_text("org_unit_id").alias("c_org_unit_id"),
        _clean_text("kostenplaats").alias("c_kostenplaats"),
        _clean_text("contracttype")
        .replace_strict(CONTRACT_TYPES, default=None, return_dtype=pl.String)
        .alias("c_type"),
    )
    rules = {
        "contract_id_missing": pl.col("c_contract_id").is_null(),
        "person_unknown": ~pl.col("c_employee_id").fill_null("").is_in(person_codes),
        "organisation_not_department": ~pl.col("c_org_unit_id").fill_null("").is_in(department_codes),
        "contract_type_unknown": pl.col("c_type").is_null(),
        "fte_missing": pl.col("fte").is_null(),
        # A null fte gives null, which counts as not violated: fte_missing covers it.
        # The range applies to the value as silver stores it, rounded to the scale of FTE_DTYPE.
        "fte_out_of_range": (pl.col("fte").round(FTE_DTYPE.scale) <= 0)
        | (pl.col("fte").round(FTE_DTYPE.scale) > FTE_MAX),
        "start_date_missing": pl.col("startdatum").is_null(),
        # A null end or start date gives null: the open end is valid and a missing start has its own rule.
        "end_before_start": pl.col("einddatum") < pl.col("startdatum"),
        "end_date_missing": (pl.col("c_type") == FIXED_TERM_TYPE) & pl.col("einddatum").is_null(),
        # An empty cost centre means the cost centre of the unit, so only a filled one is checked.
        "cost_centre_unknown": pl.col("c_kostenplaats").is_not_null() & ~pl.col("c_kostenplaats").is_in(cost_centres),
    }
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
    )


SilverOutputs = tuple[dg.Output[pl.DataFrame], dg.Output[pl.DataFrame]]


def _silver_outs(entity: str) -> dict[str, dg.AssetOut]:
    """Build the `valid` and `rejected` outs with the keys `silver.hr_<entity>` and `silver.hr_<entity>_rejected`."""
    return {
        "valid": dg.AssetOut(key=[SILVER_SCHEMA, f"hr_{entity}"]),
        "rejected": dg.AssetOut(key=[SILVER_SCHEMA, f"hr_{entity}_rejected"]),
    }


def _bronze_in(table: str) -> dg.AssetIn:
    """Build the input of bronze table `hr_<table>`, loaded from DuckLake by the default IO manager."""
    return dg.AssetIn(key=[BRONZE_SCHEMA, f"hr_{table}"], input_manager_key=DUCKLAKE_IO_MANAGER_KEY)


def _silver_in(entity: str) -> dg.AssetIn:
    """Build the input of silver table `hr_<entity>`."""
    return dg.AssetIn(key=[SILVER_SCHEMA, f"hr_{entity}"])


def _as_outputs(
    split: SilverSplit,
    valid_metadata: Mapping[str, dg.MetadataValue] | None = None,
    rejected_metadata: Mapping[str, dg.MetadataValue] | None = None,
) -> SilverOutputs:
    """Wrap a split as the `valid` and `rejected` outputs, with the rejected row count as metadata.

    Args:
        split: The valid rows and the rejected latest versions.
        valid_metadata: Extra metadata of the `valid` output.
        rejected_metadata: Extra metadata of the `rejected` output.

    Returns:
        The `valid` and `rejected` outputs.
    """
    return (
        dg.Output(split.valid, metadata=dict(valid_metadata or {})),
        dg.Output(split.rejected, metadata={REJECTED_COUNT_KEY: split.rejected.height, **(rejected_metadata or {})}),
    )


@dg.multi_asset(name="silver_hr_person", outs=_silver_outs("person"), ins={"bronze": _bronze_in("employee")})
def silver_hr_person(bronze: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze employee versions into `silver.hr_person`."""
    split = clean_persons(bronze.collect())
    upstream = dg.AssetKey([BRONZE_SCHEMA, "hr_employee"])
    return _as_outputs(
        split,
        passthrough_lineage(split.valid.columns, upstream, PERSON_LINEAGE),
        passthrough_lineage(split.rejected.columns, upstream, {RULE_COLUMN: PERSON_RULE_SOURCES}),
    )


@dg.multi_asset(
    name="silver_hr_organisation",
    outs=_silver_outs("organisation"),
    ins={"bronze": _bronze_in("organisation_unit"), "persons": _silver_in("person")},
)
def silver_hr_organisation(bronze: pl.LazyFrame, persons: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze organisation unit versions into `silver.hr_organisation`."""
    return _as_outputs(clean_organisations(bronze.collect(), persons.collect()))


@dg.multi_asset(
    name="silver_hr_employment",
    outs=_silver_outs("employment"),
    ins={
        "bronze": _bronze_in("contract"),
        "persons": _silver_in("person"),
        "organisations": _silver_in("organisation"),
    },
)
def silver_hr_employment(bronze: pl.LazyFrame, persons: pl.LazyFrame, organisations: pl.LazyFrame) -> SilverOutputs:
    """Clean and validate all bronze contract versions into `silver.hr_employment`."""
    return _as_outputs(clean_employments(bronze.collect(), persons.collect(), organisations.collect()))


SILVER_ASSETS: list[dg.AssetsDefinition] = [silver_hr_person, silver_hr_organisation, silver_hr_employment]
