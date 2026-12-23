# SPDX-License-Identifier: MPL-2.0
"""Read the Iceberg tables of the spike with DuckDB, and their metadata from the REST catalog."""

import json
import urllib.request
from collections import Counter

import duckdb
from pydantic import BaseModel, Field, Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

CATALOG_URL = "http://lakekeeper:8181"
NAMESPACE = "hr_flink"
TIMEOUT_SECONDS = 30


class S3Settings(BaseSettings):
    """The local S3 store, with the key from `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY`."""

    model_config = SettingsConfigDict(env_prefix="S3_", hide_input_in_errors=True)

    access_key_id: Secret[str]
    secret_access_key: Secret[str]
    endpoint: str = "http://silo:9000"
    region: str = "local-01"


class Snapshot(BaseModel):
    """One Iceberg snapshot with its summary."""

    snapshot_id: int = Field(alias="snapshot-id")
    sequence_number: int = Field(alias="sequence-number")
    summary: dict[str, str]

    @property
    def is_empty(self) -> bool:
        """True when the snapshot adds and removes no data file and no delete file."""
        names = ("added-data-files", "added-delete-files", "deleted-data-files", "removed-delete-files")
        return all(self.summary.get(name, "0") == "0" for name in names)


def connect(s3: S3Settings) -> duckdb.DuckDBPyConnection:
    """Attach the warehouse as `lake`, with the own S3 key of DuckDB."""
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs; SET TimeZone = 'UTC'")
    con.execute(
        "CREATE SECRET spike (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'path', USE_SSL false)",
        [
            s3.access_key_id.get_secret_value(),
            s3.secret_access_key.get_secret_value(),
            s3.region,
            s3.endpoint.removeprefix("http://"),
        ],
    )
    con.execute(
        f"ATTACH 'flink' AS lake (TYPE iceberg, ENDPOINT '{CATALOG_URL}/catalog', "
        "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none')"
    )
    return con


def _get(path: str) -> dict[str, object]:
    """Return the JSON object at a path of the REST catalog."""
    with urllib.request.urlopen(f"{CATALOG_URL}/catalog/v1/{path}", timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.load(response)


def snapshots(table: str) -> list[Snapshot]:
    """Return the snapshots of a table of `hr_flink`, oldest first."""
    config = _get("config?warehouse=flink")
    prefix = {**config["defaults"], **config["overrides"]}["prefix"]
    metadata = _get(f"{prefix}/namespaces/{NAMESPACE}/tables/{table}")["metadata"]
    found = [Snapshot.model_validate(item) for item in metadata.get("snapshots", [])]
    return sorted(found, key=lambda snapshot: snapshot.sequence_number)


def file_counts(table: str) -> Counter[str]:
    """Count snapshots, empty snapshots, data files and the two kinds of delete files of a table."""
    found = snapshots(table)
    counts = Counter(snapshots=len(found), empty_snapshots=sum(snapshot.is_empty for snapshot in found))
    for snapshot in found:
        for name in ("added-data-files", "added-equality-delete-files", "added-position-delete-files", "added-dvs"):
            counts[name] += int(snapshot.summary.get(name, "0"))
    return counts
