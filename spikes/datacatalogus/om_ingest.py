# SPDX-License-Identifier: MPL-2.0
"""Register the DuckLake and source tables and the source-to-bronze lineage in OpenMetadata with the bot token.

Run with ``python -m om_ingest`` in the dagster container, after a chain run.
Every run puts a new run id in the ``sourceHash`` and the description of each table, and writes it to
``om-ingest.json`` at the end.
"""

import json
import logging
import uuid
from collections.abc import Sequence
from pathlib import Path

import duckdb
import psycopg2
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from etl.catalog import hr_catalog
from seed.settings import SourceSettings
from srdp.io.lake import LakeSettings, get_lake_catalog, lineage_namespace
from srdp.openmetadata.client import OpenMetadataClient, OpenMetadataError
from srdp.openmetadata.setup import (
    DUCKLAKE_DATABASE,
    DUCKLAKE_SERVICE,
    SourceColumn,
    TableRequest,
    _add_lineage,
    _register_services,
    _source_columns,
    lake_columns,
    missing_tables,
    open_lineage_settings,
    source_edges,
    table_requests,
)

logger = logging.getLogger(__name__)

HR_CATALOG = hr_catalog(cdc=False)

OUT_DIR = Path("/out")
OUT_FILE = "om-ingest.json"
SETTINGS_PATH = "/api/v1/system/settings"
# Each run sends its own description, so the second run competes with the description of the steward.
DESCRIPTION = "Description from ingestion run"


class IngestSettings(BaseSettings):
    """The OpenMetadata address and bot token of the spike."""

    model_config = SettingsConfigDict(env_prefix="CATALOG_SPIKE_", hide_input_in_errors=True)

    openmetadata_url: str = Field(default="http://openmetadata:8585", validation_alias="OPENMETADATA_URL")
    om_bot_token: SecretStr


def _put_tables(
    client: OpenMetadataClient, service: str, database: str, requests: Sequence[TableRequest], run_id: str
) -> None:
    client.call("PUT", "/api/v1/databases", {"name": database, "service": service})
    for schema in dict.fromkeys(request.database_schema for request in requests):
        client.call(
            "PUT", "/api/v1/databaseSchemas", {"name": schema.rsplit(".", 1)[1], "database": f"{service}.{database}"}
        )
    for request in requests:
        client.call(
            "PUT",
            "/api/v1/tables",
            {**request.model_dump(by_alias=True), "sourceHash": run_id, "description": f"{DESCRIPTION} {run_id}"},
        )


def ingest(
    client: OpenMetadataClient,
    ducklake: Sequence[SourceColumn],
    source: Sequence[SourceColumn],
    out_dir: Path,
    run_id: str,
) -> list[str]:
    """Register services, tables and lineage, and write the run id after the last PUT.

    Args:
        client: The OpenMetadata client with the bot token.
        ducklake: The columns of the DuckLake tables.
        source: The columns of the source tables.
        out_dir: The folder for ``om-ingest.json``.
        run_id: The id of this run, sent as ``sourceHash`` and in the description of every table.

    Returns:
        The fully qualified names of lineage tables that are absent. Then no lineage is written and
        ``om-ingest.json`` stays unwritten.

    Raises:
        OpenMetadataError: If a call fails, except the settings PUT, which only logs a warning.
    """
    _register_services(client, HR_CATALOG.service)
    try:
        client.call("PUT", SETTINGS_PATH, open_lineage_settings(lineage_namespace("ducklake")))
    except OpenMetadataError:
        logger.warning(
            "OpenMetadata refused the OpenLineage settings for the bot token, so the tables go on without them"
        )
    ducklake_requests = table_requests(DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake)
    source_requests = table_requests(HR_CATALOG.service, HR_CATALOG.database, source)
    _put_tables(client, DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake_requests, run_id)
    _put_tables(client, HR_CATALOG.service, HR_CATALOG.database, source_requests, run_id)
    edges = source_edges(HR_CATALOG)
    missing = missing_tables(source_requests, [s for s, _ in edges]) + missing_tables(
        ducklake_requests, [t for _, t in edges]
    )
    if missing:
        return missing
    _add_lineage(client, edges)
    tables = [request.fqn for request in (*ducklake_requests, *source_requests)]
    (out_dir / OUT_FILE).write_text(json.dumps({"run_id": run_id, "tables": tables}, indent=2))
    return missing


def main() -> int:
    """Register the tables and lineage of this run.

    Returns:
        0 on success, 1 on a failure or a missing table.
    """
    try:
        settings = IngestSettings()
        client = OpenMetadataClient(settings.openmetadata_url, settings.om_bot_token.get_secret_value())
        ducklake = lake_columns(get_lake_catalog(LakeSettings()))
        source = _source_columns(HR_CATALOG, SourceSettings().dsn)
        missing = ingest(client, ducklake, source, OUT_DIR, uuid.uuid4().hex)
    except (OSError, OpenMetadataError, psycopg2.Error, duckdb.Error):
        logger.exception("OpenMetadata ingest failed")
        return 1
    for fqn in missing:
        logger.error("MISSING: table %s", fqn)
    return 1 if missing else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
