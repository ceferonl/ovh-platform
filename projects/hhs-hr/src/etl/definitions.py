# SPDX-License-Identifier: MPL-2.0
"""hhs-hr code location. Holds the bronze ingestion, the silver, quarantine, gold and platinum assets of the HR source, the `gold_ods` asset that projects the current Gold rows into the ODS, and the chain job with its schedule, run-success sensor, run-failure sensor, lineage sensor, gold event sensor and the opt-in OpenMetadata sensor (on with OPENMETADATA_ENABLED=true), and the freshness checks of gold and platinum with their freshness sensor. With ``HR_CDC_BOOTSTRAP_SERVERS`` set it also holds the CDC assets with their job and schedule. With ``HHS_UC3_EVENTS_BOOTSTRAP_SERVERS`` set it also holds the two UC3 external assets, the UC3 delivery sensor and the UC3 lineage sensor."""

import os
from functools import partial

import dagster as dg
from openlineage.client import OpenLineageClient

from etl.cdc import CdcSettings, kafka_consumer, make_cdc_assets
from etl.event_sensor import make_gold_event_sensor
from etl.events import GoldEventSettings
from etl.freshness import FRESHNESS_CHECKS, hhs_hr_freshness_sensor
from etl.gold import GOLD_ASSETS
from etl.gold_ods import ODS_IO_MANAGER_KEY, OdsIOManager, make_gold_ods_asset
from etl.ingest import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager, make_hr_assets
from etl.lineage import LineageSettings, make_lineage_sensor
from etl.ods import OdsSettings
from etl.openmetadata import OpenMetadataSettings, make_openmetadata_sensor
from etl.orchestration import (
    hhs_hr_cdc_job,
    hhs_hr_cdc_schedule,
    hhs_hr_chain_job,
    hhs_hr_chain_schedule,
    hhs_hr_run_failure_sensor,
    hhs_hr_run_success_sensor,
)
from etl.platinum import PLATINUM_ASSETS
from etl.quarantine import QUARANTINE_ASSETS
from etl.silver import SILVER_ASSETS
from etl.uc3 import Uc3DeliveryEventSettings, Uc3LineageSettings, make_uc3_assets
from etl.uc3_delivery_sensor import kafka_delivery_consumer, make_uc3_delivery_sensor
from etl.uc3_lineage_sensor import make_uc3_lineage_sensor
from seed.settings import SourceSettings
from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, ducklake_io_manager


def _build_definitions() -> dg.Definitions:
    """Make the settings once and build the definitions from them."""
    ducklake = DuckLakeSettings()
    lineage = LineageSettings()
    openmetadata = OpenMetadataSettings()
    gold_events = GoldEventSettings() if os.environ.get("GOLD_EVENTS_BOOTSTRAP_SERVERS") else None
    ods = OdsSettings()
    s3 = S3StorageSettings() if ducklake.storage_backend == "s3" else None
    cdc = CdcSettings() if os.environ.get("HR_CDC_BOOTSTRAP_SERVERS") else None
    cdc_assets = make_cdc_assets(partial(kafka_consumer, cdc), ducklake, s3) if cdc is not None else []
    uc3 = bool(os.environ.get("HHS_UC3_EVENTS_BOOTSTRAP_SERVERS"))
    uc3_assets = make_uc3_assets(Uc3LineageSettings()) if uc3 else []
    uc3_sensors = (
        [
            make_uc3_delivery_sensor(partial(kafka_delivery_consumer, Uc3DeliveryEventSettings())),
            make_uc3_lineage_sensor(OpenLineageClient(url=lineage.url).emit),
        ]
        if uc3
        else []
    )
    return dg.Definitions(
        assets=[
            make_hr_assets(SourceSettings(), ducklake, s3),
            *SILVER_ASSETS,
            *QUARANTINE_ASSETS,
            *GOLD_ASSETS,
            *PLATINUM_ASSETS,
            make_gold_ods_asset(ods),
            *cdc_assets,
            *uc3_assets,
        ],
        asset_checks=[*FRESHNESS_CHECKS],
        jobs=[hhs_hr_chain_job, *([hhs_hr_cdc_job] if cdc_assets else [])],
        schedules=[hhs_hr_chain_schedule, *([hhs_hr_cdc_schedule] if cdc_assets else [])],
        sensors=[
            hhs_hr_run_success_sensor,
            hhs_hr_run_failure_sensor,
            hhs_hr_freshness_sensor,
            make_lineage_sensor(lineage),
            *([make_gold_event_sensor(gold_events)] if gold_events is not None else []),
            *uc3_sensors,
            *([make_openmetadata_sensor(openmetadata)] if openmetadata.enabled else []),
        ],
        resources={
            "io_manager": ducklake_io_manager,
            BRONZE_IO_MANAGER_KEY: DltBronzeIOManager(),
            ODS_IO_MANAGER_KEY: OdsIOManager(),
        },
    )


defs = _build_definitions()
