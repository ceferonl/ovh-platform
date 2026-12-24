# SPDX-License-Identifier: MPL-2.0
"""A made-up delivery route for the tests of the delivery chain."""

import dagster as dg

from srdp.delivery.model import DeliveryRoute

ROUTE = DeliveryRoute(
    topic="demo.edu.delivered",
    subject="edu/roster_delivery",
    consumer_group="edu-delivery-group",
    metadata_prefix="edu",
    upstream_asset_key=dg.AssetKey("roster_store"),
    api_asset_key=dg.AssetKey(["roster_api", "students"]),
    delivery_asset_key=dg.AssetKey(["edu", "roster_delivery"]),
    api_dataset_name="/students",
    delivery_dataset_name="/upload/edu",
    delivery_sensor_name="edu_delivery_sensor",
    lineage_sensor_name="edu_lineage_sensor",
)
