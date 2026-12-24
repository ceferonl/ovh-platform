# SPDX-License-Identifier: MPL-2.0
"""UC3 building blocks: the names of the delivery and its two external assets.

The delivery sensor, the lineage sensor and the checks share these names.
"""

import dagster as dg

from etl.gold_ods import ODS_ASSET_KEY
from srdp.delivery.model import Uc3LineageSettings
from srdp.lineage.openlineage_bridge import OPENLINEAGE_NAME_KEY, OPENLINEAGE_NAMESPACE_KEY

DELIVERED_TOPIC = "srdp.uc3.delivered"
DELIVERY_SUBJECT = "uc3/hr_csv_delivery"
API_ASSET_KEY = dg.AssetKey(["oeapi", "oeapi_persons"])
DELIVERY_ASSET_KEY = dg.AssetKey(["uc3", "hr_csv_delivery"])
API_DATASET_NAME = "/persons"
SFTP_DATASET_NAME = "/upload/hr"
UC3_SENSOR_INTERVAL_SECONDS = 30


def make_uc3_assets(settings: Uc3LineageSettings) -> list[dg.AssetSpec]:
    """Build the two external assets of UC3.

    Args:
        settings: The lineage namespaces.

    Returns:
        The API asset, which depends on ``gold_ods``, and the delivery asset, which depends on the API asset.
    """
    api = dg.AssetSpec(
        key=API_ASSET_KEY,
        deps=[ODS_ASSET_KEY],
        metadata={
            OPENLINEAGE_NAMESPACE_KEY: settings.oeapi_lineage_namespace,
            OPENLINEAGE_NAME_KEY: API_DATASET_NAME,
        },
    )
    delivery = dg.AssetSpec(
        key=DELIVERY_ASSET_KEY,
        deps=[API_ASSET_KEY],
        metadata={
            OPENLINEAGE_NAMESPACE_KEY: settings.sftp_lineage_namespace,
            OPENLINEAGE_NAME_KEY: SFTP_DATASET_NAME,
        },
    )
    return [api, delivery]
