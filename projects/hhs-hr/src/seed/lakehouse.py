# SPDX-License-Identifier: MPL-2.0
"""Remove what ingestion left in DuckLake and in the local dlt working folder."""

import logging

import dlt
import duckdb

from srdp.io.ducklake import DuckLakeSettings, attach_catalog

logger = logging.getLogger(__name__)

HR_PIPELINE_NAME = "hhs_hr_ingest"
CDC_PIPELINE_NAME = "hhs_hr_cdc"
LAKEHOUSE_SCHEMAS = ("bronze", "silver", "gold", "platinum", "quarantine")


def drop_pipeline_state() -> None:
    """Delete the local state, schemas and working files of the HR and CDC pipelines."""
    for name in (HR_PIPELINE_NAME, CDC_PIPELINE_NAME):
        dlt.pipeline(pipeline_name=name).drop()
        logger.info("Dropped the local state of dlt pipeline %s.", name)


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
