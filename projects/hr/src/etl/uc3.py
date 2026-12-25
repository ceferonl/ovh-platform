# SPDX-License-Identifier: MPL-2.0
"""The HR values of UC3: the delivery route, the gold node of the lineage check and the settings."""

import dagster as dg

from etl.gold_ods import ODS_ASSET_KEY
from srdp.delivery.model import DeliveryEventSettings, DeliveryLineageSettings, DeliveryRoute
from srdp.io.lake import table_ref

UC3_ROUTE = DeliveryRoute(
    topic="srdp.uc3.delivered",
    subject="uc3/hr_csv_delivery",
    consumer_group="uc3-delivery-sensor",
    metadata_prefix="uc3",
    upstream_asset_key=ODS_ASSET_KEY,
    api_asset_key=dg.AssetKey(["oeapi", "oeapi_persons"]),
    delivery_asset_key=dg.AssetKey(["uc3", "hr_csv_delivery"]),
    api_dataset_name="/persons",
    delivery_dataset_name="/upload/hr",
    delivery_sensor_name="uc3_delivery_sensor",
    lineage_sensor_name="uc3_lineage_sensor",
)


def gold_node(namespace: str) -> str:
    """Build the Marquez node id of the gold employee dataset.

    Args:
        namespace: The lineage namespace of the lake tables.

    Returns:
        The node id as ``dataset:<namespace>:<name>``.
    """
    return f"dataset:{namespace}:{table_ref(['gold', 'hr_employee'])}"


def uc3_lineage_settings() -> DeliveryLineageSettings:
    """Read the lineage namespaces from the ``UC3_*`` variables."""
    return DeliveryLineageSettings(_env_prefix="UC3_")


def uc3_event_settings() -> DeliveryEventSettings:
    """Read the broker and the credentials of the delivery sensor from the ``UC3_EVENTS_*`` variables."""
    return DeliveryEventSettings(_env_prefix="UC3_EVENTS_")
