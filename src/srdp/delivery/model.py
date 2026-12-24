# SPDX-License-Identifier: MPL-2.0
"""The route of a delivery, its settings, its event and its two external assets.

The delivery sensor, the lineage sensor and the check share these names.
This module does not import a Kafka client.
"""

from datetime import datetime

import dagster as dg
from pydantic import BaseModel, ConfigDict, Field, Secret, field_serializer, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.events.model import format_utc_micros
from srdp.lineage.openlineage_bridge import OPENLINEAGE_NAME_KEY, OPENLINEAGE_NAMESPACE_KEY

SENSOR_INTERVAL_SECONDS = 30


class DeliveryRoute(BaseModel):
    """The fixed names of one delivery chain: Kafka, metadata, assets, datasets and sensors."""

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    topic: str
    subject: str
    consumer_group: str
    metadata_prefix: str
    upstream_asset_key: dg.AssetKey
    api_asset_key: dg.AssetKey
    delivery_asset_key: dg.AssetKey
    api_dataset_name: str
    delivery_dataset_name: str
    delivery_sensor_name: str
    lineage_sensor_name: str


class DeliveryLineageSettings(BaseSettings):
    """The Marquez namespaces of the two external datasets.

    The class has no variable prefix of its own. The caller gives it as ``_env_prefix``,
    because without a prefix the settings read bare variables.
    """

    model_config = SettingsConfigDict(extra="ignore")

    sftp_lineage_namespace: str
    oeapi_lineage_namespace: str


class DeliveryEventSettings(BaseSettings):
    """Where Kafka is and who signs in.

    The class has no variable prefix of its own. The caller gives it as ``_env_prefix``,
    because without a prefix the settings read bare variables such as ``USERNAME``.
    """

    model_config = SettingsConfigDict(
        extra="ignore",
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password
    )

    bootstrap_servers: str
    username: str
    password: Secret[str]


class DeliveryEvent(BaseModel):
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


def delivery_metadata(event: DeliveryEvent, prefix: str) -> dict[str, dg.MetadataValue]:
    """Build the seven metadata entries of a delivery materialization.

    Args:
        event: The delivery event.
        prefix: The prefix of the metadata labels.

    Returns:
        The metadata, where ``<prefix>/ce_id`` is the ``ce_id`` of the source event.
    """
    changed_since = (
        dg.MetadataValue.null()
        if event.changed_since is None
        else dg.MetadataValue.text(format_utc_micros(event.changed_since))
    )
    return {
        f"{prefix}/ce_id": dg.MetadataValue.text(event.source_ce_id),
        f"{prefix}/run_id": dg.MetadataValue.text(event.run_id),
        f"{prefix}/file_name": dg.MetadataValue.text(event.file_name),
        f"{prefix}/changed_since": changed_since,
        f"{prefix}/max_modified_at": dg.MetadataValue.text(format_utc_micros(event.max_modified_at)),
        f"{prefix}/replay": dg.MetadataValue.bool(event.replay),
        "dagster/row_count": dg.MetadataValue.int(event.row_count),
    }


def make_delivery_assets(route: DeliveryRoute, settings: DeliveryLineageSettings) -> list[dg.AssetSpec]:
    """Build the two external assets of a delivery.

    Args:
        route: The asset keys and dataset names.
        settings: The lineage namespaces.

    Returns:
        The API asset, which depends on the upstream asset, and the delivery asset, which depends on the API asset.
    """
    api = dg.AssetSpec(
        key=route.api_asset_key,
        deps=[route.upstream_asset_key],
        metadata={
            OPENLINEAGE_NAMESPACE_KEY: settings.oeapi_lineage_namespace,
            OPENLINEAGE_NAME_KEY: route.api_dataset_name,
        },
    )
    delivery = dg.AssetSpec(
        key=route.delivery_asset_key,
        deps=[route.api_asset_key],
        metadata={
            OPENLINEAGE_NAMESPACE_KEY: settings.sftp_lineage_namespace,
            OPENLINEAGE_NAME_KEY: route.delivery_dataset_name,
        },
    )
    return [api, delivery]
