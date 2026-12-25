# SPDX-License-Identifier: MPL-2.0
"""hr code location. Holds the bronze, silver, quarantine, gold and platinum assets of the HR source, the `gold_ods` asset that projects the current Gold rows into the ODS, and the chain job with its schedule, run-success sensor, run-failure sensor, lineage sensor, gold event sensor and the opt-in OpenMetadata sensor (on with OPENMETADATA_ENABLED=true), and the freshness checks of gold and platinum with their freshness sensor. It also holds the maintenance job of the lake with its daily schedule. Without ``HR_CDC_BOOTSTRAP_SERVERS`` bronze and silver come from the source database (pad A). With it they come from the CDC topics, and gold reads the linked contracts (pad D). With ``UC3_EVENTS_BOOTSTRAP_SERVERS`` set it also holds the two UC3 external assets, the UC3 delivery sensor and the UC3 lineage sensor."""

import os
from functools import partial

import dagster as dg
from openlineage.client import OpenLineageClient

from etl.cdc import HR_CDC, cdc_settings
from etl.cdc_silver import CDC_SILVER_ASSETS, LINKED_ENTITY, UNLINKED_TABLE
from etl.gold import GOLD_ASSET_KEYS, make_gold_assets
from etl.gold_ods import make_gold_ods_asset
from etl.ingest import make_hr_assets
from etl.location import CODE_LOCATION_NAME, EVENT_SOURCE
from etl.platinum import PLATINUM_ASSETS
from etl.platinum_columns import MAX_LOOKBACK_VERSIONS, PLATINUM_SCHEMA
from etl.quarantine import make_quarantine_assets, rejected_table
from etl.silver import SILVER_ASSETS
from etl.uc3 import UC3_ROUTE, uc3_event_settings, uc3_lineage_settings
from seed.settings import SourceSettings
from srdp.cdc import CdcSettings, kafka_consumer, make_cdc_assets
from srdp.delivery.delivery_sensor import kafka_delivery_consumer, make_delivery_sensor
from srdp.delivery.lineage_sensor import make_delivery_lineage_sensor
from srdp.delivery.model import make_delivery_assets
from srdp.events.model import GoldEventSettings
from srdp.events.sensor import make_gold_event_sensor
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.io_manager import lake_io_manager
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog, lineage_namespace
from srdp.lineage.sensor import LineageSettings, make_lineage_sensor
from srdp.maintenance import (
    KeepVersions,
    LakeMaintenanceSettings,
    make_lake_maintenance_job,
    make_lake_maintenance_schedule,
)
from srdp.ods.assets import ODS_IO_MANAGER_KEY, OdsIOManager
from srdp.ods.tables import OdsSettings
from srdp.openmetadata.client import OpenMetadataSettings
from srdp.openmetadata.sensor import make_openmetadata_sensor
from srdp.orchestration.chain import (
    make_chain_job,
    make_chain_schedule,
    run_failure_sensor,
    run_success_sensor,
)
from srdp.orchestration.freshness import make_freshness_checks, make_freshness_sensor


def _pad_a_assets(catalog: LakeCatalog) -> list[dg.AssetsDefinition]:
    """Build the assets of pad A from the bronze ingestion of the source database up to gold."""
    return [
        make_hr_assets(SourceSettings(), catalog),
        *SILVER_ASSETS,
        *make_quarantine_assets([rejected_table("employment")]),
        *make_gold_assets("employment"),
    ]


def _pad_d_assets(cdc: CdcSettings, catalog: LakeCatalog) -> list[dg.AssetsDefinition]:
    """Build the assets of pad D from the CDC topics up to gold."""
    return [
        *make_cdc_assets(HR_CDC, partial(kafka_consumer, cdc, HR_CDC.consumer_group), catalog),
        *CDC_SILVER_ASSETS,
        *make_quarantine_assets([rejected_table("employment"), UNLINKED_TABLE]),
        *make_gold_assets(LINKED_ENTITY),
    ]


def _build_definitions() -> dg.Definitions:
    """Make the settings once and build the definitions of pad A or pad D from them."""
    lake = LakeSettings()
    catalog = get_lake_catalog(lake)
    lineage = LineageSettings()
    openmetadata = OpenMetadataSettings()
    gold_events = GoldEventSettings() if os.environ.get("GOLD_EVENTS_BOOTSTRAP_SERVERS") else None
    ods = OdsSettings()
    if os.environ.get("HR_CDC_BOOTSTRAP_SERVERS"):
        route = _pad_d_assets(cdc_settings(), catalog)
    else:
        route = _pad_a_assets(catalog)
    freshness_checks = make_freshness_checks([*GOLD_ASSET_KEYS, *PLATINUM_ASSETS])
    chain_job = make_chain_job(freshness_checks)
    uc3 = bool(os.environ.get("UC3_EVENTS_BOOTSTRAP_SERVERS"))
    uc3_assets = make_delivery_assets(UC3_ROUTE, uc3_lineage_settings()) if uc3 else []
    uc3_sensors = (
        [
            make_delivery_sensor(
                UC3_ROUTE, partial(kafka_delivery_consumer, uc3_event_settings(), UC3_ROUTE.consumer_group)
            ),
            make_delivery_lineage_sensor(
                UC3_ROUTE, OpenLineageClient(url=lineage.url).emit, lineage_namespace(lake.format)
            ),
        ]
        if uc3
        else []
    )
    report_versions = KeepVersions(schema_name=PLATINUM_SCHEMA, table="fte_per_ou", versions=MAX_LOOKBACK_VERSIONS + 1)
    maintenance_job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [report_versions])
    return dg.Definitions(
        assets=[*route, *PLATINUM_ASSETS, make_gold_ods_asset(ods), *uc3_assets],
        asset_checks=[*freshness_checks],
        jobs=[chain_job, maintenance_job],
        schedules=[
            make_chain_schedule(chain_job, CODE_LOCATION_NAME),
            make_lake_maintenance_schedule(maintenance_job, catalog),
        ],
        sensors=[
            run_success_sensor,
            run_failure_sensor,
            make_freshness_sensor(freshness_checks),
            make_lineage_sensor(lineage, lineage_namespace(lake.format)),
            *([make_gold_event_sensor(gold_events, EVENT_SOURCE)] if gold_events is not None else []),
            *uc3_sensors,
            *([make_openmetadata_sensor(openmetadata, lineage_namespace(lake.format))] if openmetadata.enabled else []),
        ],
        resources={
            "io_manager": lake_io_manager,
            BRONZE_IO_MANAGER_KEY: DltBronzeIOManager(),
            ODS_IO_MANAGER_KEY: OdsIOManager(),
        },
    )


defs = _build_definitions()
