# SPDX-License-Identifier: MPL-2.0
import polars as pl

from srdp.lineage import column_lineage_metadata
from srdp.lineage.openlineage_bridge import _dataset_facets


def test_column_lineage_names_table_refs():
    """A column-lineage input field names the upstream DuckLake table, like the input dataset."""
    metadata = column_lineage_metadata({"surname": pl.col("achternaam")}, ["bronze", "hr_employee"])
    facets = _dataset_facets(metadata)
    field = facets["columnLineage"].fields["surname"].inputFields[0]
    assert field.namespace == "ducklake"
    assert field.name == "ducklake.bronze.hr_employee"
    assert field.field == "achternaam"
