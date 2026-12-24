# SPDX-License-Identifier: MPL-2.0
"""DuckLake on S3 spike (#368): a Postgres catalog and its data on OVHcloud Object Storage.

Usage: ``python spike.py <part>``, with part ``maintenance``.
Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import logging
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from importlib.metadata import version
from typing import TYPE_CHECKING

import boto3
import duckdb
from botocore.config import Config
from botocore.exceptions import ClientError
from cases import (
    ListingDiff,
    Result,
    clip,
    dangling,
    diff_listing,
    maintenance_result,
    orphans,
    redact,
    result_line,
)

if TYPE_CHECKING:
    from botocore.client import BaseClient
    from cases import Outcome

logger = logging.getLogger(__name__)

ERROR_LENGTH = 400
# Shorter values are not real secrets, and replacing them would garble every log line.
MIN_SECRET_LENGTH = 8
SEED_ROWS = "(1, 'HHS-ICT', 'Ada', 10), (2, 'HHS-ICT', 'Bas', 11), (3, 'HHS-FIN', 'Cor', 9), (4, 'HHS-HRM', 'Dee', 12)"
MERGE_ROWS = "(3, 'HHS-FIN', 'Cor', 10), (5, 'HHS-HRM', 'Eef', 8)"
SMALL_INSERTS = 50
MANY_INSERTS = 1100
FIRST_SMALL_ID = 100
# The smallest age that DuckLake accepts for the cleanup options.
CLEANUP_AGE = "0 seconds"
CLEANUP_OPTIONS = ("expire_older_than", "delete_older_than")
S3_URL_PREFIX = re.compile(r"^s3://[^/]+/")
HTTP_NOT_FOUND = "404"
METADATA_SCHEMA = "__ducklake_metadata_lake"
FILE_TABLES = ("ducklake_data_file", "ducklake_delete_file")
ORPHAN_BODY = b"synthetic orphan file of the DuckLake S3 spike\n"


# ─── Shared helpers ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class S3Key:
    """An S3 access key and its secret."""

    access_key_id: str
    secret_access_key: str = field(repr=False)


@dataclass(frozen=True)
class S3Target:
    """A bucket, its endpoint and its region."""

    bucket: str
    endpoint: str
    region: str


class RedactFilter(logging.Filter):
    """Logging filter that replaces every secret value in a log line by ``<key>``."""

    def __init__(self, values: set[str]) -> None:
        """Store the values that no log line may show."""
        super().__init__()
        self.values = values

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact the formatted message of the record.

        Returns:
            True, so the record is always logged.
        """
        record.msg = redact(record.getMessage(), self.values)
        record.args = ()
        return True


def secret_values() -> set[str]:
    """Return every access key id, secret and password in the environment of the process."""
    return {
        value
        for name, value in os.environ.items()
        if len(value) >= MIN_SECRET_LENGTH and name.endswith(("_ACCESS_KEY_ID", "_SECRET_ACCESS_KEY", "_PG_PASSWORD"))
    }


def env(name: str) -> str:
    """Return a non-empty environment variable.

    Raises:
        KeyError: If the variable is missing or empty.
    """
    value = os.environ.get(name, "")
    if not value:
        msg = f"{name} is missing or empty, run the spike through just spike-ducklake-run"
        raise KeyError(msg)
    return value


def spike_target() -> S3Target:
    """Return the bucket of this spike."""
    return S3Target(
        env("DUCKLAKE_S3_SPIKE_S3_BUCKET"),
        env("DUCKLAKE_S3_SPIKE_S3_ENDPOINT"),
        env("DUCKLAKE_S3_SPIKE_S3_REGION"),
    )


def spike_key() -> S3Key:
    """Return the S3 key of this spike."""
    return S3Key(env("DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID"), env("DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY"))


def boto_config() -> Config:
    """Return the botocore config: one attempt, virtual-host addressing, no extra checksums."""
    return Config(
        signature_version="s3v4",
        s3={"addressing_style": "virtual"},
        retries={"max_attempts": 1, "mode": "standard"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )


def s3_client(target: S3Target, key: S3Key) -> "BaseClient":
    """Return a boto3 S3 client for the target with the key."""
    return boto3.client(
        "s3",
        endpoint_url=target.endpoint,
        region_name=target.region,
        aws_access_key_id=key.access_key_id,
        aws_secret_access_key=key.secret_access_key,
        config=boto_config(),
    )


def list_keys(client: "BaseClient", bucket: str, prefix: str) -> set[str]:
    """Return every object key under the prefix, across all pages of the listing."""
    keys: set[str] = set()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys.update(item["Key"] for item in page.get("Contents", []))
    return keys


def short(text: str) -> str:
    """Return the text redacted, on one line and cut to the error length."""
    return clip(text, secret_values(), ERROR_LENGTH)


def describe(err: Exception) -> str:
    """Return the type and the message of any error on one line, with the HTTP status of a boto3 error."""
    if isinstance(err, ClientError):
        status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        error = err.response.get("Error", {})
        return short(f"HTTP {status} {error.get('Code', '')}: {error.get('Message', '')}")
    return short(f"{type(err).__name__}: {err}")


def emit(result: Result) -> None:
    """Log one result line."""
    logger.info("%s", result_line(result))


def duckdb_s3_secret(con: duckdb.DuckDBPyConnection, target: S3Target, key: S3Key) -> None:
    """Create the only S3 secret of a DuckDB connection."""
    con.execute(
        "CREATE SECRET spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'vhost', USE_SSL ?)",
        [
            key.access_key_id,
            key.secret_access_key,
            target.region,
            target.endpoint.split("://", 1)[1],
            target.endpoint.startswith("https://"),
        ],
    )


def lake_connection(target: S3Target, key: S3Key, data_path: str) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with the DuckLake ``lake`` attached: catalog in Postgres, data on S3.

    Args:
        target: The bucket, endpoint and region.
        key: The S3 key.
        data_path: The ``s3://`` data path of the lake.

    Returns:
        The connection with ``lake`` attached and no inlined rows.

    Raises:
        ValueError: If the Postgres password has a quote or a space, which would break the connection string.
    """
    password = env("DUCKLAKE_S3_SPIKE_PG_PASSWORD")
    if any(char in password for char in "' \\"):
        msg = "DUCKLAKE_S3_SPIKE_PG_PASSWORD has a quote, a space or a backslash"
        raise ValueError(msg)
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake; INSTALL httpfs; LOAD httpfs; INSTALL postgres; LOAD postgres;")
    duckdb_s3_secret(con, target, key)
    catalog = f"ducklake:postgres:dbname=ducklake host=db user=spike password={password}"
    con.execute(f"ATTACH '{catalog}' AS lake (DATA_PATH '{data_path}', DATA_INLINING_ROW_LIMIT 0)")
    return con


# ─── Catalog paths ────────────────────────────────────────────────────────────


def resolve_path(data_path: str, steps: list[tuple[str, bool]]) -> str:
    """Resolve a catalog path against the data path.

    Args:
        data_path: The data path of the lake.
        steps: The (path, path_is_relative) pairs from the schema down to the file.

    Returns:
        The path of the last step without ``s3://<bucket>/``. A step that is not relative replaces everything before it.
    """
    resolved = data_path
    for path, relative in steps:
        resolved = f"{resolved.rstrip('/')}/{path}" if relative else path
    return S3_URL_PREFIX.sub("", resolved)


def lake_data_path(con: duckdb.DuckDBPyConnection) -> str:
    """Return the ``data_path`` that the catalog stores."""
    row = con.execute(f"SELECT value FROM {METADATA_SCHEMA}.ducklake_metadata WHERE key = 'data_path'").fetchone()  # noqa: S608
    if row is None:
        msg = "The catalog has no data_path"
        raise LookupError(msg)
    return str(row[0])


def cataloged_paths(con: duckdb.DuckDBPyConnection) -> set[str]:
    """Return the S3 keys of every data file and delete file in the catalog, also of older snapshots."""
    data_path = lake_data_path(con)
    keys: set[str] = set()
    for table in FILE_TABLES:
        rows = con.execute(
            "SELECT f.path, f.path_is_relative, t.path, t.path_is_relative, s.path, s.path_is_relative "  # noqa: S608 - table names are constants
            f"FROM {METADATA_SCHEMA}.{table} f "
            f"JOIN {METADATA_SCHEMA}.ducklake_table t ON f.table_id = t.table_id "
            f"JOIN {METADATA_SCHEMA}.ducklake_schema s ON t.schema_id = s.schema_id"
        ).fetchall()
        for file_path, file_rel, table_path, table_rel, schema_path, schema_rel in rows:
            keys.add(
                resolve_path(data_path, [(schema_path, schema_rel), (table_path, table_rel), (file_path, file_rel)])
            )
    return keys


def scheduled_paths(con: duckdb.DuckDBPyConnection) -> set[str]:
    """Return the S3 keys of the files that wait for cleanup."""
    data_path = lake_data_path(con)
    rows = con.execute(
        f"SELECT path, path_is_relative FROM {METADATA_SCHEMA}.ducklake_files_scheduled_for_deletion"  # noqa: S608
    ).fetchall()
    return {resolve_path(data_path, [(path, relative)]) for path, relative in rows}


# ─── Part maintenance ─────────────────────────────────────────────────────────


def enable_immediate_cleanup(con: duckdb.DuckDBPyConnection) -> None:
    """Set the expiry and the deletion age of the lake to the smallest value, and log both.

    A failing option is a ``cleanup-options`` result, and the caller goes on.
    """
    try:
        for option in CLEANUP_OPTIONS:
            con.execute(f"CALL lake.set_option('{option}', '{CLEANUP_AGE}')")
    except duckdb.Error as err:
        emit(Result("maintenance", "cleanup-options", "faalt", describe(err)))
        return
    logger.info("Cleanup options: %s", ", ".join(f"{option}={CLEANUP_AGE}" for option in CLEANUP_OPTIONS))
    emit(Result("maintenance", "cleanup-options", "werkt", f"{', '.join(CLEANUP_OPTIONS)} = {CLEANUP_AGE}"))


def populate(con: duckdb.DuckDBPyConnection, table: str) -> int:
    """Create a table and change it in separate transactions, so the lake has many small files.

    Args:
        con: The connection with ``lake`` attached.
        table: The name of the new table, a constant of the spike.

    Returns:
        The snapshot id right after the seed insert.
    """
    full = f"lake.{table}"
    con.execute(f"CREATE TABLE {full} (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER)")
    con.execute(f"INSERT INTO {full} VALUES {SEED_ROWS}")  # noqa: S608
    row = con.execute("SELECT max(snapshot_id) FROM lake.snapshots()").fetchone()
    seed_snapshot = int(row[0]) if row else 0
    con.execute(f"UPDATE {full} SET scale = scale + 1 WHERE person_id = 1")  # noqa: S608
    con.execute(f"DELETE FROM {full} WHERE person_id = 2")  # noqa: S608
    con.execute(
        f"MERGE INTO {full} AS t USING (VALUES {MERGE_ROWS}) AS s(person_id, org, name, scale) "
        "ON t.person_id = s.person_id "
        "WHEN MATCHED THEN UPDATE SET org = s.org, name = s.name, scale = s.scale "
        "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
    )
    for offset in range(SMALL_INSERTS):
        con.execute(f"INSERT INTO {full} VALUES ({FIRST_SMALL_ID + offset}, 'HHS-ICT', 'Small', 1)")  # noqa: S608
    return seed_snapshot


def insert_many(con: duckdb.DuckDBPyConnection) -> None:
    """Create ``lake.many`` with one insert per row, so a listing needs more than one page."""
    con.execute("CREATE TABLE lake.many (id BIGINT)")
    for number in range(MANY_INSERTS):
        con.execute(f"INSERT INTO lake.many VALUES ({number})")  # noqa: S608


class MaintenanceRun:
    """Runs maintenance functions and judges each one from the bucket listing around the call."""

    def __init__(self, con: duckdb.DuckDBPyConnection, client: "BaseClient", bucket: str, prefix: str) -> None:
        """Store the connection, the S3 client, the bucket and the listing prefix."""
        self.con = con
        self.client = client
        self.bucket = bucket
        self.prefix = prefix

    def keys(self) -> set[str]:
        """Return the keys under the prefix."""
        return list_keys(self.client, self.bucket, self.prefix)

    def call(self, function: str, sql: str, *, expect_removed: bool, must_remove: str | None = None) -> ListingDiff:
        """Run one statement, log its result and go on after an error.

        Args:
            function: The name of the function, used as the case.
            sql: The statement, a constant of the spike.
            expect_removed: Whether the call must remove objects.
            must_remove: A key that the call must remove, or None.

        Returns:
            The listing difference around the call.
        """
        before = self.keys()
        error: str | None = None
        try:
            self.con.execute(sql)
        except duckdb.Error as err:
            error = describe(err)
        diff = diff_listing(before, self.keys())
        result = maintenance_result(function, diff, expect_removed, error)
        if must_remove is not None and result.outcome == "werkt":
            if must_remove in diff.removed:
                result = replace(result, detail=f"{result.detail}; removed {must_remove}")
            else:
                result = replace(result, outcome="faalt", detail=f"{result.detail}; {must_remove} is still there")
        emit(result)
        return diff


def time_travel_result(con: duckdb.DuckDBPyConnection, snapshot: int) -> Result:
    """Read an expired snapshot and judge the answer.

    Args:
        con: The connection with ``lake`` attached.
        snapshot: The snapshot id right after the seed insert.

    Returns:
        ``werkt`` for a clear error about the snapshot, ``werkt met omweg`` for an HTTP 404 from S3
        and ``faalt`` for a result or for any other error.
    """
    case = "time-travel"
    try:
        row = con.execute(f"SELECT count(*) FROM lake.person AT (VERSION => {int(snapshot)})").fetchone()  # noqa: S608
    except duckdb.Error as err:
        message = describe(err)
        if HTTP_NOT_FOUND in message:
            return Result("maintenance", case, "werkt met omweg", message)
        if any(word in message.lower() for word in ("snapshot", "version")):
            return Result("maintenance", case, "werkt", message)
        return Result("maintenance", case, "faalt", f"ongeldige meting: {message}")
    return Result("maintenance", case, "faalt", f"verlopen snapshot leest nog: {row}")


def final_check(run: MaintenanceRun) -> Result:
    """Compare the listing with the catalog and the files that wait for cleanup.

    Returns:
        ``werkt`` when there is no orphan and no dangling path.
    """
    listed = run.keys()
    cataloged = cataloged_paths(run.con)
    lost = orphans(listed, cataloged | scheduled_paths(run.con))
    missing = dangling(listed, cataloged)
    outcome: Outcome = "werkt" if not lost and not missing else "faalt"
    detail = f"orphans={len(lost)} dangling={len(missing)}"
    for name, keys in (("orphan", lost), ("dangling", missing)):
        if keys:
            detail += f"; {name} e.g. {min(keys)}"
    return Result("maintenance", "final-check", outcome, detail)


def part_maintenance(run_id: str) -> int:
    """Run every DuckLake maintenance function on a lake under ``maintenance/<run_id>/`` and judge the bucket.

    Returns:
        0, also when a step fails: a failure is a spike result.
    """
    target, key = spike_target(), spike_key()
    prefix = f"maintenance/{run_id}/"
    data_prefix = f"{prefix}data/"
    con = lake_connection(target, key, f"s3://{target.bucket}/{data_prefix}")
    run = MaintenanceRun(con, s3_client(target, key), target.bucket, prefix)
    try:
        seed_snapshot = populate(con, "person")
        insert_many(con)
        count = len(run.keys())
        outcome: Outcome = "werkt" if count >= MANY_INSERTS else "faalt"
        emit(Result("maintenance", "list-pagination", outcome, f"{count} keys under {prefix}"))

        run.call("ducklake_merge_adjacent_files", "CALL ducklake_merge_adjacent_files('lake')", expect_removed=False)
        run.call("ducklake_rewrite_data_files", "CALL ducklake_rewrite_data_files('lake')", expect_removed=False)
        run.call(
            "ducklake_expire_snapshots",
            "CALL ducklake_expire_snapshots('lake', older_than => now())",
            expect_removed=False,
        )
        emit(time_travel_result(con, seed_snapshot))
        run.call(
            "ducklake_cleanup_old_files",
            "CALL ducklake_cleanup_old_files('lake', cleanup_all => true)",
            expect_removed=True,
        )

        orphan_key = f"{data_prefix}main/orphan-{run_id}.parquet"
        run.client.put_object(Bucket=target.bucket, Key=orphan_key, Body=ORPHAN_BODY)
        run.call(
            "ducklake_delete_orphaned_files",
            "CALL ducklake_delete_orphaned_files('lake', cleanup_all => true)",
            expect_removed=True,
            must_remove=orphan_key,
        )

        populate(con, "second")
        enable_immediate_cleanup(con)
        run.call("CHECKPOINT", "CHECKPOINT lake", expect_removed=True)
        emit(final_check(run))
    finally:
        con.close()
    return 0


# ─── Entry point ──────────────────────────────────────────────────────────────

PARTS: dict[str, Callable[[str], int]] = {
    "maintenance": part_maintenance,
}


def ducklake_extension_version() -> str:
    """Return the version of the DuckLake extension that DuckDB loads."""
    con = duckdb.connect()
    try:
        con.execute("INSTALL ducklake; LOAD ducklake")
        row = con.execute(
            "SELECT extension_version FROM duckdb_extensions() WHERE extension_name = 'ducklake'"
        ).fetchone()
    finally:
        con.close()
    return str(row[0]) if row else "unknown"


def main(part: str) -> int:
    """Run one part and log its results.

    Returns:
        The exit code of the part, or 1 when the part itself breaks off.

    Raises:
        ValueError: If the part is unknown.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    redact_filter = RedactFilter(secret_values())
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact_filter)
    if part not in PARTS:
        msg = f"Unknown part {part!r}, expected one of {', '.join(PARTS)}"
        raise ValueError(msg)
    run_id = time.strftime("%Y%m%d-%H%M%S")
    logger.info(
        "VERSIONS duckdb %s, boto3 %s, psycopg2 %s, ducklake %s, run %s",
        duckdb.__version__,
        boto3.__version__,
        version("psycopg2-binary"),
        ducklake_extension_version(),
        run_id,
    )
    try:
        return PARTS[part](run_id)
    except Exception as err:  # noqa: BLE001 - a broken part is a spike result, logged without a secret
        emit(Result(part, part, "faalt", describe(err)))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
