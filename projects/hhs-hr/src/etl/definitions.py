# SPDX-License-Identifier: MPL-2.0
"""hhs-hr code location. Holds the bronze ingestion, the silver, quarantine, gold and platinum assets of the HR source, and the chain job with its schedule, run-success sensor, run-failure sensor, lineage sensor and the opt-in OpenMetadata sensor (on with OPENMETADATA_ENABLED=true), and the freshness checks of gold and platinum with their freshness sensor."""

import dagster as dg

from etl.freshness import FRESHNESS_CHECKS, hhs_hr_freshness_sensor
from etl.gold import GOLD_ASSETS
from etl.ingest import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager, make_hr_assets
from etl.lineage import LineageSettings, make_lineage_sensor
from etl.openmetadata import OpenMetadataSettings, make_openmetadata_sensor
from etl.orchestration import (
    hhs_hr_chain_job,
    hhs_hr_chain_schedule,
    hhs_hr_run_failure_sensor,
    hhs_hr_run_success_sensor,
)
from etl.platinum import PLATINUM_ASSETS
from etl.quarantine import QUARANTINE_ASSETS
from etl.silver import SILVER_ASSETS
from seed.settings import SourceSettings
from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, ducklake_io_manager


def _build_definitions() -> dg.Definitions:
    """Make the settings once and build the definitions from them."""
    ducklake = DuckLakeSettings()
    lineage = LineageSettings()
    openmetadata = OpenMetadataSettings()
    s3 = S3StorageSettings() if ducklake.storage_backend == "s3" else None
    return dg.Definitions(
        assets=[
            make_hr_assets(SourceSettings(), ducklake, s3),
            *SILVER_ASSETS,
            *QUARANTINE_ASSETS,
            *GOLD_ASSETS,
            *PLATINUM_ASSETS,
        ],
        asset_checks=[*FRESHNESS_CHECKS],
        jobs=[hhs_hr_chain_job],
        schedules=[hhs_hr_chain_schedule],
        sensors=[
            hhs_hr_run_success_sensor,
            hhs_hr_run_failure_sensor,
            hhs_hr_freshness_sensor,
            make_lineage_sensor(lineage),
            *([make_openmetadata_sensor(openmetadata)] if openmetadata.enabled else []),
        ],
        resources={"io_manager": ducklake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()},
    )


defs = _build_definitions()
