# SPDX-License-Identifier: MPL-2.0
"""The source tables and the lineage table of the hr location in OpenMetadata."""

from seed.source import TABLES
from srdp.openmetadata.check import CatalogExpectation
from srdp.openmetadata.setup import DUCKLAKE_DATABASE, DUCKLAKE_SERVICE, SourceCatalog

HR_CATALOG = SourceCatalog(
    service="hr_source",
    database="hr",
    schema_name="public",
    bronze_tables={table: f"hr_{table}" for table in TABLES},
)
HR_EXPECTATION = CatalogExpectation(
    source=HR_CATALOG, lineage_table=f"{DUCKLAKE_SERVICE}.{DUCKLAKE_DATABASE}.platinum.fte_per_ou"
)
