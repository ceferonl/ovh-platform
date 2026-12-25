# SPDX-License-Identifier: MPL-2.0
"""Dagster definitions of hr with contract descriptions and the sensor of one data catalog."""

from collections.abc import Sequence
from functools import partial
from pathlib import Path

import dagster as dg
from contracts import load_contracts, with_contract
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

import etl.definitions as hr
from srdp.io.lake import LakeSettings, lineage_namespace
from srdp.lineage.openlineage_bridge import build_run_events
from srdp.openmetadata.client import OpenMetadataClient
from srdp.openmetadata.sensor import (
    BATCH_PATH,
    BatchSummary,
    batch_body,
    check_batch_summary,
    ducklake_datasets_only,
)

DEFAULT_CONTRACTS_DIR = Path("/repo/projects/hr/contracts")
OM_SENSOR_NAME = "catalog_spike_openmetadata_sensor"
DATAHUB_SENSOR_NAME = "catalog_spike_datahub_sensor"
DATAHUB_SERVER = "http://datahub-gms:8080"
DATAHUB_PLATFORM = "dagster"
DATAHUB_ENV = "PROD"


class CatalogSettings(BaseSettings):
    """The catalog choice and the tokens of the spike."""

    model_config = SettingsConfigDict(env_prefix="CATALOG_SPIKE_", hide_input_in_errors=True)

    catalog: str
    contracts_dir: Path = DEFAULT_CONTRACTS_DIR
    om_bot_token: SecretStr
    datahub_token: SecretStr
    openmetadata_url: str = Field(default="http://openmetadata:8585", validation_alias="OPENMETADATA_URL")


def make_om_bot_sensor(base_url: str, token: str) -> dg.SensorDefinition:
    """Build the sensor that posts OpenLineage events to OpenMetadata with a bot token.

    Args:
        base_url: The OpenMetadata URL.
        token: The access token of the ingestion bot.

    Returns:
        A run-status sensor on SUCCESS that is running by default.
    """

    @dg.run_status_sensor(
        name=OM_SENSOR_NAME, run_status=dg.DagsterRunStatus.SUCCESS, default_status=dg.DefaultSensorStatus.RUNNING
    )
    def catalog_spike_openmetadata_sensor(context: dg.RunStatusSensorContext) -> None:
        namespace = lineage_namespace(LakeSettings().format)
        run_events = build_run_events(
            context.dagster_run, context.instance, context.repository_def, namespace=namespace
        )
        events = ducklake_datasets_only(run_events, namespace)
        if not events:
            context.log.info("Run has no materializations, so nothing goes to OpenMetadata")
            return
        response = OpenMetadataClient(base_url, token).call("POST", BATCH_PATH, batch_body(events))
        check_batch_summary(BatchSummary.model_validate(response))

    return catalog_spike_openmetadata_sensor


def dataset_name(asset_key: Sequence[str]) -> str:
    """Return the DataHub dataset name of an asset key, such as ``gold.hr_employee``."""
    return ".".join(asset_key)


def make_datahub_sensor(token: str) -> dg.SensorDefinition:
    """Build the sensor of the DataHub Dagster plugin, which is only installed for the datahub profile.

    Args:
        token: The DataHub access token.

    Returns:
        The plugin sensor, running by default. Each asset key maps to the dataset ``dagster,<key>,PROD``.
    """
    from datahub.ingestion.graph.config import DatahubClientConfig  # noqa: PLC0415
    from datahub.utilities.urns.dataset_urn import DatasetUrn  # noqa: PLC0415
    from datahub_dagster_plugin.client.dagster_generator import DatahubDagsterSourceConfig  # noqa: PLC0415
    from datahub_dagster_plugin.sensors.datahub_sensors import make_datahub_sensor as plugin_sensor  # noqa: PLC0415

    # The default converter of the plugin needs an asset key of three parts or more and skips two-part keys.
    def to_urn(asset_key: Sequence[str]) -> DatasetUrn:
        return DatasetUrn(platform=DATAHUB_PLATFORM, name=dataset_name(asset_key), env=DATAHUB_ENV)

    config = DatahubDagsterSourceConfig(
        datahub_client_config=DatahubClientConfig(server=DATAHUB_SERVER, token=token),
        asset_keys_to_dataset_urn_converter=to_urn,
    )
    return plugin_sensor(config, name=DATAHUB_SENSOR_NAME, default_status=dg.DefaultSensorStatus.RUNNING)


def build_defs(settings: CatalogSettings) -> dg.Definitions:
    """Build the hr definitions with contracts, without schedules, plus the sensor of the chosen catalog.

    Args:
        settings: The catalog settings.

    Returns:
        The definitions. The chain schedule stays out, because the runner starts every chain run.

    Raises:
        ValueError: If the catalog is not ``openmetadata`` or ``datahub``.
    """
    if settings.catalog == "openmetadata":
        catalog_sensor = make_om_bot_sensor(settings.openmetadata_url, settings.om_bot_token.get_secret_value())
    elif settings.catalog == "datahub":
        catalog_sensor = make_datahub_sensor(settings.datahub_token.get_secret_value())
    else:
        message = f"CATALOG_SPIKE_CATALOG must be openmetadata or datahub, got {settings.catalog!r}"
        raise ValueError(message)
    assets = dg.map_asset_specs(
        partial(with_contract, contracts=load_contracts(settings.contracts_dir)), list(hr.defs.assets or [])
    )
    return dg.Definitions(
        assets=assets,
        asset_checks=hr.defs.asset_checks,
        jobs=hr.defs.jobs,
        sensors=[*(hr.defs.sensors or []), catalog_sensor],
        resources=hr.defs.resources,
    )


defs = build_defs(CatalogSettings())
