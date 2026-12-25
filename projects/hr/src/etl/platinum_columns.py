# SPDX-License-Identifier: MPL-2.0
"""Names of the platinum layer, free of Dagster so the dashboard image can import them."""

PLATINUM_SCHEMA = "platinum"
MAX_LOOKBACK_VERSIONS = 144
FTE_PER_OU_COLUMNS: tuple[str, ...] = (
    "reference_date",
    "org_unit_id",
    "org_unit_name",
    "hierarchy_level",
    "parent_org_unit_id",
    "active_employees",
    "total_fte",
)
