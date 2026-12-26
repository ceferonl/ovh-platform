# SPDX-License-Identifier: MPL-2.0
"""The lake columns for OpenMetadata on a real Iceberg warehouse, see ``just iceberg-probe-test``."""

import polars as pl
import pytest

from srdp.openmetadata.setup import SourceColumn, lake_columns

pytestmark = pytest.mark.lakekeeper


def test_new_connection_reads_real_columns(iceberg_lake):
    """A connection that never touched a table still gives its columns, in order and without ``_lake``."""
    frame = pl.DataFrame({"unit id": ["TEC"], "fte": [1]}, schema={"unit id": pl.String, "fte": pl.Decimal(9, 2)})
    with iceberg_lake.writer.connect() as conn:
        conn.register("_data", frame)
        for schema in ("platinum", "gold"):
            iceberg_lake.writer.ensure_schema(conn, schema)
            iceberg_lake.writer.replace_table(conn, f"ducklake.{schema}.fte_per_ou", "_data")

    assert lake_columns(iceberg_lake.reader) == [
        SourceColumn(schema_name=schema, table_name="fte_per_ou", column_name=name, data_type=data_type)
        for schema in ("gold", "platinum")
        for name, data_type in (("unit id", "VARCHAR"), ("fte", "DECIMAL(9,2)"))
    ]
