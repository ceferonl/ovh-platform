# SPDX-License-Identifier: MPL-2.0
"""The source tables and the lineage table of the hr location in OpenMetadata."""

from etl.cdc import HR_CDC
from seed.source import TABLES
from srdp.openmetadata.check import CatalogExpectation
from srdp.openmetadata.setup import DUCKLAKE_DATABASE, DUCKLAKE_SERVICE, SourceCatalog


def hr_catalog(*, cdc: bool) -> SourceCatalog:
    """Return the HR source database with the bronze table of each source table.

    Args:
        cdc: Whether bronze comes from the CDC topics.
    """
    return SourceCatalog(
        service="hr_source",
        database="hr",
        schema_name="public",
        bronze_tables={table: HR_CDC.bronze_key(table).path[-1] if cdc else f"hr_{table}" for table in TABLES},
    )


def hr_expectation(*, cdc: bool) -> CatalogExpectation:
    """Return the HR source database and the table that must have upstream lineage.

    Args:
        cdc: Whether bronze comes from the CDC topics.
    """
    return CatalogExpectation(
        source=hr_catalog(cdc=cdc), lineage_table=f"{DUCKLAKE_SERVICE}.{DUCKLAKE_DATABASE}.platinum.fte_per_ou"
    )
