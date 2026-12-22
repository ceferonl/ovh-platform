# SPDX-License-Identifier: MPL-2.0
"""SCD2 helpers and gold builders over the valid silver versions."""

import polars as pl

from etl.silver import COST_CENTRE_CODE_TYPE, ORGANISATION_TYPES, latest_versions

GOLD_SCHEMA = "gold"
VALIDITY_COLUMNS = ("modified_at", "valid_from", "valid_to", "is_current")
HIERARCHY_LEVELS = {unit_type: level for level, unit_type in enumerate(ORGANISATION_TYPES)}
PATH_SEPARATOR = "/"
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


def add_validity(versions: pl.DataFrame, key: str) -> pl.DataFrame:
    """Turn versions into half-open validity intervals per key.

    Args:
        versions: Rows with a `modified_at` column.
        key: Column that identifies the entity.

    Returns:
        One row per `(key, modified_at)` with `valid_from`, `valid_to` (null for the last
        version) and `is_current`, sorted on `key` and `valid_from`.
    """
    return (
        versions.unique(subset=[key, "modified_at"], keep="last", maintain_order=True)
        .sort(key, "modified_at")
        .with_columns(pl.col("modified_at").alias("valid_from"))
        .with_columns(pl.col("valid_from").shift(-1).over(key).alias("valid_to"))
        .with_columns(pl.col("valid_to").is_null().alias("is_current"))
    )


def current_rows(gold: pl.DataFrame) -> pl.DataFrame:
    """Keep the rows with `is_current`."""
    return gold.filter(pl.col("is_current"))


def _unit_paths(versions: pl.DataFrame) -> pl.DataFrame:
    """Build the path of each unit from the top down, from the current versions.

    Args:
        versions: Frame with `org_unit_id`, `short_name`, `parent_org_unit_id` and `modified_at`.

    Returns:
        Frame with `org_unit_id` and `path`.
    """
    current = latest_versions(versions, "org_unit_id", ["modified_at"]).select(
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
    cost_centre = (
        pl.col("otherCodes")
        .list.eval(pl.element().filter(pl.element().struct.field("codeType") == COST_CENTRE_CODE_TYPE))
        .list.first()
        .struct.field("code")
    )
    versions = organisations.join(codes, on="parentId", how="left").select(
        pl.col("primaryCode").struct.field("code").alias("org_unit_id"),
        pl.col("name"),
        pl.col("shortName").alias("short_name"),
        pl.col("parent_org_unit_id"),
        pl.col("organisationType").alias("org_unit_type"),
        pl.col("organisationType").replace_strict(HIERARCHY_LEVELS, return_dtype=pl.Int32).alias("hierarchy_level"),
        cost_centre.alias("cost_centre_code"),
        pl.col("ext").struct.field("manager_person_id").alias("manager_employee_id"),
        pl.col("modified_at"),
    )
    return (
        add_validity(versions, "org_unit_id")
        .join(_unit_paths(versions), on="org_unit_id", how="left")
        .select(*ORGANISATION_COLUMNS)
        .sort("org_unit_id", "valid_from")
    )
