# SPDX-License-Identifier: MPL-2.0
"""hr code location. Holds the bronze, silver, quarantine, gold and platinum assets of the HR source, the `gold_ods` asset that projects the current Gold rows into the ODS, and the chain job with its schedule, run-success sensor, run-failure sensor, lineage sensor, gold event sensor and the opt-in OpenMetadata sensor (on with OPENMETADATA_ENABLED=true), and the freshness checks of gold and platinum with their freshness sensor. It also holds the maintenance job of the lake with its daily schedule. Without ``HR_CDC_BOOTSTRAP_SERVERS`` bronze and silver come from the source database (pad A). With it they come from the CDC topics, and gold reads the linked contracts (pad D). With ``UC3_EVENTS_BOOTSTRAP_SERVERS`` set it also holds the two UC3 external assets, the UC3 delivery sensor and the UC3 lineage sensor."""

import os
from functools import partial

import dagster as dg
from openlineage.client import OpenLineageClient

from etl.cdc import CdcSettings, kafka_consumer, make_cdc_assets
from etl.cdc_silver import CDC_SILVER_ASSETS, LINKED_ENTITY, UNLINKED_TABLE
from etl.event_sensor import make_gold_event_sensor
from etl.events import GoldEventSettings
from etl.freshness import FRESHNESS_CHECKS, hr_freshness_sensor
from etl.gold import make_gold_assets
from etl.gold_ods import ODS_IO_MANAGER_KEY, OdsIOManager, make_gold_ods_asset
from etl.ingest import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager, make_hr_assets
from etl.lineage import LineageSettings, make_lineage_sensor
from etl.ods import OdsSettings
from etl.openmetadata import OpenMetadataSettings, make_openmetadata_sensor
from etl.orchestration import (
    hr_chain_job,
    hr_chain_schedule,
    hr_run_failure_sensor,
    hr_run_success_sensor,
)
from etl.platinum import PLATINUM_ASSETS
from etl.platinum_columns import MAX_LOOKBACK_VERSIONS, PLATINUM_SCHEMA
from etl.quarantine import make_quarantine_assets, rejected_table
from etl.silver import SILVER_ASSETS
from etl.uc3 import Uc3DeliveryEventSettings, Uc3LineageSettings, make_uc3_assets
from etl.uc3_delivery_sensor import kafka_delivery_consumer, make_uc3_delivery_sensor
from etl.uc3_lineage_sensor import make_uc3_lineage_sensor
from seed.settings import SourceSettings
from srdp.io.io_manager import lake_io_manager
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog
from srdp.maintenance import (
    KeepVersions,
    LakeMaintenanceSettings,
    make_lake_maintenance_job,
    make_lake_maintenance_schedule,
)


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
        *make_cdc_assets(partial(kafka_consumer, cdc), catalog),
        *CDC_SILVER_ASSETS,
        *make_quarantine_assets([rejected_table("employment"), UNLINKED_TABLE]),
        *make_gold_assets(LINKED_ENTITY),
    ]


def _build_definitions() -> dg.Definitions:
    """Make the settings once and build the definitions of pad A or pad D from them."""
    catalog = get_lake_catalog(LakeSettings())
    lineage = LineageSettings()
    openmetadata = OpenMetadataSettings()
    gold_events = GoldEventSettings() if os.environ.get("GOLD_EVENTS_BOOTSTRAP_SERVERS") else None
    ods = OdsSettings()
    if os.environ.get("HR_CDC_BOOTSTRAP_SERVERS"):
        route = _pad_d_assets(CdcSettings(), catalog)
    else:
        route = _pad_a_assets(catalog)
    uc3 = bool(os.environ.get("UC3_EVENTS_BOOTSTRAP_SERVERS"))
    uc3_assets = make_uc3_assets(Uc3LineageSettings()) if uc3 else []
    uc3_sensors = (
        [
            make_uc3_delivery_sensor(partial(kafka_delivery_consumer, Uc3DeliveryEventSettings())),
            make_uc3_lineage_sensor(OpenLineageClient(url=lineage.url).emit),
        ]
        if uc3
        else []
    )
    report_versions = KeepVersions(schema_name=PLATINUM_SCHEMA, table="fte_per_ou", versions=MAX_LOOKBACK_VERSIONS + 1)
    maintenance_job = make_lake_maintenance_job(catalog, LakeMaintenanceSettings(), [report_versions])
    return dg.Definitions(
        assets=[*route, *PLATINUM_ASSETS, make_gold_ods_asset(ods), *uc3_assets],
        asset_checks=[*FRESHNESS_CHECKS],
        jobs=[hr_chain_job, maintenance_job],
        schedules=[hr_chain_schedule, make_lake_maintenance_schedule(maintenance_job)],
        sensors=[
            hr_run_success_sensor,
            hr_run_failure_sensor,
            hr_freshness_sensor,
            make_lineage_sensor(lineage),
            *([make_gold_event_sensor(gold_events)] if gold_events is not None else []),
            *uc3_sensors,
            *([make_openmetadata_sensor(openmetadata)] if openmetadata.enabled else []),
        ],
        resources={
            "io_manager": lake_io_manager,
            BRONZE_IO_MANAGER_KEY: DltBronzeIOManager(),
            ODS_IO_MANAGER_KEY: OdsIOManager(),
        },
    )


defs = _build_definitions()
