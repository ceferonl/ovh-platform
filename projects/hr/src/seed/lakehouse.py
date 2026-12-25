# SPDX-License-Identifier: MPL-2.0
"""Remove what ingestion left in the lake and in the local dlt working folder."""

import logging

import dlt

from seed.source import TABLES
from srdp.io.lake import LakeCatalog
from srdp.layers import BRONZE_SCHEMA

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


def drop_cdc_generation(catalog: LakeCatalog) -> None:
    """Remove the CDC bronze tables and the CDC pipeline state, so the next load starts at the first offset.

    Tables that do not exist are skipped.

    Args:
        catalog: The lake catalog, with the settings of the writer role.

    Raises:
        duckdb.Error: If the catalog cannot be attached or a table cannot be dropped or cleared.
        OSError: If the files of a table or of the pipeline state cannot be deleted.
    """
    with catalog.connect(writer=True) as conn:
        # The run pods keep no local state, so dlt restores the offsets from the lake.
        catalog.drop_dlt_tables(conn, BRONZE_SCHEMA, [f"hr_cdc_{table}" for table in TABLES], CDC_PIPELINE_NAME)
    _drop_local_state(CDC_PIPELINE_NAME)
    logger.info("Dropped the CDC generation from the lake.")


def drop_schemas(catalog: LakeCatalog) -> None:
    """Drop the five lakehouse schemas with their tables, if they exist.

    Args:
        catalog: The lake catalog, with the settings of the writer role.

    Raises:
        duckdb.Error: If the catalog cannot be attached or a schema cannot be dropped.
    """
    with catalog.connect(writer=True) as conn:
        catalog.drop_schemas(conn, LAKEHOUSE_SCHEMAS)
    logger.info("Dropped the lake schemas %s.", ", ".join(LAKEHOUSE_SCHEMAS))
