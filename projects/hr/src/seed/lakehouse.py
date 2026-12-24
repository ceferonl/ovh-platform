# SPDX-License-Identifier: MPL-2.0
"""Remove what ingestion left in DuckLake and in the local dlt working folder."""

import logging

import dlt
import duckdb

from seed.source import TABLES
from srdp.io.ducklake import DuckLakeSettings, attach_catalog

logger = logging.getLogger(__name__)

HR_PIPELINE_NAME = "hr_ingest"
CDC_PIPELINE_NAME = "hr_cdc"
LAKEHOUSE_SCHEMAS = ("bronze", "silver", "gold", "platinum", "quarantine")


def drop_pipeline_state() -> None:
    """Delete the local state, schemas and working files of the HR and CDC pipelines."""
    for name in (HR_PIPELINE_NAME, CDC_PIPELINE_NAME):
        _drop_local_state(name)


def _drop_local_state(pipeline_name: str) -> None:
    """Delete the local state, schemas and working files of one pipeline."""
    dlt.pipeline(pipeline_name=pipeline_name).drop()
    logger.info("Dropped the local state of dlt pipeline %s.", pipeline_name)


def drop_cdc_generation(settings: DuckLakeSettings) -> None:
    """Remove the CDC bronze tables and the CDC pipeline state, so the next load starts at the first offset.

    Tables that do not exist are skipped.

    Args:
        settings: DuckLake settings of the writer role.

    Raises:
        duckdb.Error: If the catalog cannot be attached or a table cannot be dropped or cleared.
    """
    with duckdb.connect() as conn:
        attach_catalog(conn, settings)
        for table in TABLES:
            # The table name comes from the fixed tuple in seed.source, never from input.
            conn.execute(f"DROP TABLE IF EXISTS ducklake.bronze.hr_cdc_{table}")
        existing = {
            name
            for (name,) in conn.execute(
                "SELECT table_name FROM duckdb_tables() WHERE database_name = 'ducklake' AND schema_name = 'bronze'"
            ).fetchall()
        }
        # The run pods keep no local state, so dlt restores the offsets from these rows.
        if "_dlt_pipeline_state" in existing:
            conn.execute("DELETE FROM ducklake.bronze._dlt_pipeline_state WHERE pipeline_name = ?", [CDC_PIPELINE_NAME])
        # The dlt schema of the pipeline has the name of the pipeline.
        if "_dlt_version" in existing:
            conn.execute("DELETE FROM ducklake.bronze._dlt_version WHERE schema_name = ?", [CDC_PIPELINE_NAME])
    _drop_local_state(CDC_PIPELINE_NAME)
    logger.info("Dropped the CDC generation from DuckLake.")


def drop_schemas(settings: DuckLakeSettings) -> None:
    """Drop the five lakehouse schemas with their tables, if they exist.

    Args:
        settings: DuckLake settings of the writer role.

    Raises:
        duckdb.Error: If the catalog cannot be attached or a schema cannot be dropped.
    """
    with duckdb.connect() as conn:
        attach_catalog(conn, settings)
        for schema in LAKEHOUSE_SCHEMAS:
            # The schema name comes from the fixed tuple above, never from input.
            conn.execute(f"DROP SCHEMA IF EXISTS ducklake.{schema} CASCADE")
    logger.info("Dropped the DuckLake schemas %s.", ", ".join(LAKEHOUSE_SCHEMAS))
