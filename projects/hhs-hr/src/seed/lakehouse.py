# SPDX-License-Identifier: MPL-2.0
"""Remove what ingestion left in the lake and in the local dlt working folder."""

import logging

import dlt

from srdp.io.lake import LakeCatalog

logger = logging.getLogger(__name__)

HR_PIPELINE_NAME = "hhs_hr_ingest"
CDC_PIPELINE_NAME = "hhs_hr_cdc"
LAKEHOUSE_SCHEMAS = ("bronze", "silver", "gold", "platinum", "quarantine")


def drop_pipeline_state() -> None:
    """Delete the local state, schemas and working files of the HR and CDC pipelines."""
    for name in (HR_PIPELINE_NAME, CDC_PIPELINE_NAME):
        dlt.pipeline(pipeline_name=name).drop()
        logger.info("Dropped the local state of dlt pipeline %s.", name)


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
