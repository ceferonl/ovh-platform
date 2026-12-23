# SPDX-License-Identifier: MPL-2.0
"""UC3 building blocks: the lineage settings, the delivery event and the two external assets.

The delivery sensor, the lineage sensor and the checks share these names.
This module does not import a Kafka client.
"""

from datetime import datetime

import dagster as dg
from pydantic import BaseModel, ConfigDict, Field, Secret, field_serializer, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from etl.events import format_utc_micros
from etl.gold_ods import ODS_ASSET_KEY
from srdp.lineage.openlineage_bridge import OPENLINEAGE_NAME_KEY, OPENLINEAGE_NAMESPACE_KEY

DELIVERED_TOPIC = "srdp.uc3.delivered"
DELIVERY_SUBJECT = "hhs_uc3/hr_csv_delivery"
API_ASSET_KEY = dg.AssetKey(["hhs_api", "oeapi_persons"])
DELIVERY_ASSET_KEY = dg.AssetKey(["hhs_uc3", "hr_csv_delivery"])
API_DATASET_NAME = "/persons"
SFTP_DATASET_NAME = "/upload/hr"
UC3_SENSOR_INTERVAL_SECONDS = 30


class Uc3LineageSettings(BaseSettings):
    """The Marquez namespaces of the two external datasets, read from ``HHS_UC3_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="HHS_UC3_", extra="ignore")

    sftp_lineage_namespace: str
    oeapi_lineage_namespace: str


class Uc3DeliveryEventSettings(BaseSettings):
    """Where Kafka is and who signs in, read from ``HHS_UC3_EVENTS_*`` variables."""

    model_config = SettingsConfigDict(
        env_prefix="HHS_UC3_EVENTS_",
        extra="ignore",
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password
    )

    bootstrap_servers: str
    username: str
    password: Secret[str]


class Uc3DeliveryEvent(BaseModel):
    """The value of a message on the delivery topic: one CSV file was delivered."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_key: list[str] = Field(min_length=1)
    source_ce_id: str
    run_id: str
    file_name: str
    changed_since: datetime | None
    max_modified_at: datetime
    replay: bool
    row_count: int = Field(ge=0)

    @field_validator("changed_since", "max_modified_at")
    @classmethod
    def _require_timezone(cls, value: datetime | None) -> datetime | None:
        """Refuse a naive datetime, because a watermark is a UTC instant."""
        if value is not None and value.tzinfo is None:
            msg = "a time needs a timezone"
            raise ValueError(msg)
        return value

    @field_serializer("changed_since", "max_modified_at")
    def _serialize_time(self, value: datetime | None) -> str | None:
        """Write a time with microseconds and a ``Z`` suffix."""
        return None if value is None else format_utc_micros(value)


def delivery_metadata(event: Uc3DeliveryEvent) -> dict[str, dg.MetadataValue]:
    """Build the seven metadata entries of a delivery materialization.

    Args:
        event: The delivery event.

    Returns:
        The metadata, where ``uc3/ce_id`` is the ``ce_id`` of the gold event.
    """
    changed_since = (
        dg.MetadataValue.null()
        if event.changed_since is None
        else dg.MetadataValue.text(format_utc_micros(event.changed_since))
    )
    return {
        "uc3/ce_id": dg.MetadataValue.text(event.source_ce_id),
        "uc3/run_id": dg.MetadataValue.text(event.run_id),
        "uc3/file_name": dg.MetadataValue.text(event.file_name),
        "uc3/changed_since": changed_since,
        "uc3/max_modified_at": dg.MetadataValue.text(format_utc_micros(event.max_modified_at)),
        "uc3/replay": dg.MetadataValue.bool(event.replay),
        "dagster/row_count": dg.MetadataValue.int(event.row_count),
    }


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
