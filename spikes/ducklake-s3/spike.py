# SPDX-License-Identifier: MPL-2.0
"""DuckLake on S3 spike (#368): a Postgres catalog and its data on OVHcloud Object Storage.

Usage: ``python spike.py <part>``, with part ``maintenance``, ``concurrency``, ``multipart``, ``multipart-check``, ``restore``, ``clients`` or ``clean``.
Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import logging
import multiprocessing
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from itertools import batched
from pathlib import Path
from queue import Empty
from typing import TYPE_CHECKING

import boto3
import duckdb
import psycopg2
from botocore.config import Config
from botocore.exceptions import ClientError
from cases import (
    CLIENT_MATRIX,
    RETRIED_PREFIX,
    ClientRow,
    ListingDiff,
    Result,
    clip,
    concurrency_result,
    dangling,
    diff_listing,
    empty_refusal,
    maintenance_result,
    orphans,
    redact,
    restore_result,
    result_line,
    uv_args,
    without_path_entry,
)
from psycopg2 import sql

if TYPE_CHECKING:
    from multiprocessing.process import BaseProcess
    from multiprocessing.queues import Queue

    from botocore.client import BaseClient
    from cases import Outcome
    from psycopg2.extensions import connection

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
WRITERS = (1, 2)
WRITER_INSERTS = 100
WRITER_UPDATES = 20
WRITER_TIMEOUT = 300
JOIN_TIMEOUT = 30
INSERT_SQL = "INSERT INTO lake.events VALUES (?, ?)"
UPDATE_SQL = "UPDATE lake.events SET n = n + 1 WHERE writer = 1"
RETRY_OPTION = "ducklake_max_retry_count"
LIFECYCLE_RULE_ID = "abort-incomplete-multipart"
LIFECYCLE_PREFIX = "multipart/"
LIFECYCLE_DAYS = 1
# A rule of one day starts at midnight UTC after one day, and the store runs rules in a daily window.
LIFECYCLE_GRACE = timedelta(hours=72)
# A part is about 5 MB at this size, where the DuckDB 2.0.0 default of 80GB over 10000 parts gives about 8 MB.
UPLOADER_MAX_FILESIZE = "50GB"
UPLOADER_OPTIONS = ("s3_uploader_max_filesize", "s3_uploader_max_parts_per_file")
MIN_PARTS = 2
POLL_TIMEOUT = 300
POLL_INTERVAL = 1
BIG_INSERT = (
    "INSERT INTO lake.big "
    "SELECT range AS id, md5(range::VARCHAR) || md5((range + 1)::VARCHAR) AS pad FROM range(20_000_000)"
)
Statement = tuple[str, list[int]]
CATALOG_DB = "ducklake"
ADMIN_DB = "postgres"
PG_HOST = "db"
PG_USER = "spike"
RESTORE_TABLE = "lake.people"
# Rows of the restore timeline: T1 is the seed plus one row, T2 is a new set after a delete of all rows.
T1_EXTRA_ROW = "(5, 'HHS-ICT', 'Eef', 8)"
T1_ROWS = 5
T2_ROWS_SQL = "(6, 'HHS-FIN', 'Fay', 7), (7, 'HHS-HRM', 'Gus', 6), (8, 'HHS-ICT', 'Hal', 5)"
T2_ROWS = 3
LATER_ROW = "(9, 'HHS-ICT', 'Ian', 4)"
DELETE_BATCH = 1000
CLIENT_TIMEOUT = 600
CLIENT_CACHE_DIR = "/root/.cache/uv"
CLIENT_LINE_LENGTH = 4000
CHECKSUM_VARIABLES = ("AWS_REQUEST_CHECKSUM_CALCULATION", "AWS_RESPONSE_CHECKSUM_VALIDATION")
SPIKE_CWD = "/spike"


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


def install_redaction() -> None:
    """Log to stdout through a ``RedactFilter``, in this process only (a spawned child starts without it)."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    redact_filter = RedactFilter(secret_values())
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact_filter)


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
        result = maintenance_result(function, diff, expect_removed=expect_removed, error=error)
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


def catalog_check(run: MaintenanceRun, part: str, case: str) -> Result:
    """Compare the listing with the catalog and the files that wait for cleanup.

    Args:
        run: The run with the connection, the S3 client and the listing prefix.
        part: The part of the result.
        case: The case of the result.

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
    return Result(part, case, outcome, detail)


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
        emit(catalog_check(run, "maintenance", "final-check"))
    finally:
        con.close()
    return 0


# ─── Part concurrency ─────────────────────────────────────────────────────────


def run_statement(con: duckdb.DuckDBPyConnection, statement: Statement, errors: list[str]) -> None:
    """Run one statement, try it one more time after a DuckDB error and record the error.

    Args:
        con: The connection with ``lake`` attached.
        statement: The SQL and its parameters, constants of the spike.
        errors: Receives ``retried: <message>`` when the retry worked and ``<message>`` when it failed too.
    """
    sql, params = statement
    try:
        con.execute(sql, params or None)
    except duckdb.Error as first:
        first_message = describe(first)
        try:
            con.execute(sql, params or None)
        except duckdb.Error as second:
            errors.append(describe(second))
        else:
            errors.append(f"{RETRIED_PREFIX}{first_message}")


def writer_process(data_path: str, statements: list[Statement], queue: "Queue[list[str]]") -> None:
    """Run the statements on an own connection and put the list of errors on the queue.

    This runs in a spawned child, so it installs the redaction itself.
    """
    install_redaction()
    errors: list[str] = []
    try:
        con = lake_connection(spike_target(), spike_key(), data_path)
        try:
            for statement in statements:
                run_statement(con, statement, errors)
        finally:
            con.close()
    except Exception as err:  # noqa: BLE001 - a broken writer is a spike result, logged without a secret
        errors.append(describe(err))
    queue.put(errors)


def run_writers(data_path: str, jobs: list[list[Statement]]) -> list[str]:
    """Run one writer process for each list of statements and wait for all of them.

    Returns:
        The errors of every writer, with ``timeout`` for a writer that sent nothing.
    """
    ctx = multiprocessing.get_context("spawn")
    queue: Queue[list[str]] = ctx.Queue()
    processes = [ctx.Process(target=writer_process, args=(data_path, job, queue)) for job in jobs]
    for process in processes:
        process.start()
    errors: list[str] = []
    try:
        for _ in processes:
            try:
                errors.extend(queue.get(timeout=WRITER_TIMEOUT))
            except Empty:
                errors.append("timeout: a writer sent no result")
    finally:
        for process in processes:
            process.join(timeout=JOIN_TIMEOUT)
            if process.is_alive():
                process.kill()
                process.join()
    return errors


def scalar(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    """Return the integer of a query that gives one row with one column, a constant of the spike."""
    row = con.execute(sql).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def log_retry_option(con: duckdb.DuckDBPyConnection) -> None:
    """Log the DuckLake retry option, when this DuckDB has it."""
    try:
        row = con.execute(f"SELECT current_setting('{RETRY_OPTION}')").fetchone()
    except duckdb.Error as err:
        logger.info("%s does not exist: %s", RETRY_OPTION, describe(err))
        return
    logger.info("%s = %s", RETRY_OPTION, row[0] if row else None)


def part_concurrency(run_id: str) -> int:
    """Let two processes write to one lake under ``concurrency/<run_id>/`` and judge rows and catalog.

    Returns:
        0, also when a case fails: a failure is a spike result.
    """
    target, key = spike_target(), spike_key()
    prefix = f"concurrency/{run_id}/"
    data_path = f"s3://{target.bucket}/{prefix}data/"
    con = lake_connection(target, key, data_path)
    try:
        log_retry_option(con)
        con.execute("CREATE TABLE lake.events (writer INTEGER, n INTEGER)")
        inserts = [[(INSERT_SQL, [writer, 0])] * WRITER_INSERTS for writer in WRITERS]
        errors = run_writers(data_path, inserts)
        rows = scalar(con, "SELECT count(*) FROM lake.events")
        emit(concurrency_result("twee schrijvers insert", rows, WRITER_INSERTS * len(WRITERS), errors))

        updated_rows = scalar(con, "SELECT count(*) FROM lake.events WHERE writer = 1")
        updates = [[(UPDATE_SQL, [])] * WRITER_UPDATES for _ in WRITERS]
        errors = run_writers(data_path, updates)
        total = scalar(con, "SELECT sum(n) FROM lake.events")
        expected_sum = updated_rows * WRITER_UPDATES * len(WRITERS)
        emit(concurrency_result("twee schrijvers update", total, expected_sum, errors, rows_label="sum_n"))

        snapshots = scalar(con, "SELECT count(*) FROM lake.snapshots()")
        enable_immediate_cleanup(con)
        try:
            con.execute("CHECKPOINT lake")
        except duckdb.Error as err:
            emit(Result("concurrency", "catalogus", "faalt", f"CHECKPOINT: {describe(err)}"))
            return 0
        run = MaintenanceRun(con, s3_client(target, key), target.bucket, prefix)
        checked = catalog_check(run, "concurrency", "catalogus")
        emit(replace(checked, detail=f"snapshots={snapshots}; {checked.detail}"))
    finally:
        con.close()
    return 0


# ─── Part multipart ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OpenUpload:
    """A multipart upload that S3 lists as not completed."""

    key: str
    upload_id: str
    initiated: datetime


def open_uploads(client: "BaseClient", bucket: str, prefix: str) -> list[OpenUpload]:
    """Return every open multipart upload under the prefix, across all pages."""
    uploads: list[OpenUpload] = []
    for page in client.get_paginator("list_multipart_uploads").paginate(Bucket=bucket, Prefix=prefix):
        uploads.extend(OpenUpload(item["Key"], item["UploadId"], item["Initiated"]) for item in page.get("Uploads", []))
    return uploads


def count_parts(client: "BaseClient", bucket: str, upload: OpenUpload) -> int:
    """Return the number of parts of an upload, or 0 when the upload ended in the meantime."""
    try:
        return sum(
            len(page.get("Parts", []))
            for page in client.get_paginator("list_parts").paginate(
                Bucket=bucket, Key=upload.key, UploadId=upload.upload_id
            )
        )
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") == "NoSuchUpload":
            return 0
        raise


def lifecycle_result(client: "BaseClient", bucket: str) -> Result:
    """Put the abort rule on the bucket and read it back."""
    case = "lifecycle-regel"
    rule = {
        "ID": LIFECYCLE_RULE_ID,
        "Status": "Enabled",
        "Filter": {"Prefix": LIFECYCLE_PREFIX},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": LIFECYCLE_DAYS},
    }
    try:
        client.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": [rule]})
        rules = client.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules", [])
    except ClientError as err:
        return Result("multipart", case, "faalt", describe(err))
    if any(item.get("ID") == LIFECYCLE_RULE_ID for item in rules):
        return Result("multipart", case, "werkt", f"{LIFECYCLE_RULE_ID} on {LIFECYCLE_PREFIX}, {LIFECYCLE_DAYS} day")
    return Result("multipart", case, "faalt", f"rule put, but not returned: {rules}")


def big_writer(data_path: str) -> None:
    """Write a large file to the lake with small parts, until the parent kills this process.

    This runs in a spawned child, so it installs the redaction itself.
    """
    install_redaction()
    try:
        con = lake_connection(spike_target(), spike_key(), data_path)
        con.execute(f"SET s3_uploader_max_filesize = '{UPLOADER_MAX_FILESIZE}'")
        for option in UPLOADER_OPTIONS:
            row = con.execute(f"SELECT current_setting('{option}')").fetchone()
            logger.info("%s = %s", option, row[0] if row else None)
        con.execute(BIG_INSERT)
    except Exception as err:  # noqa: BLE001 - the parent reads the exit code; the message is logged without a secret
        logger.error("big writer failed: %s", describe(err))  # noqa: TRY400 - a traceback is not redacted
        sys.exit(1)


@dataclass(frozen=True)
class PollOutcome:
    """How the wait for a multipart upload with parts ended."""

    reason: str
    parts: int


def poll_parts(child: "BaseProcess", client: "BaseClient", bucket: str, prefix: str) -> PollOutcome:
    """Wait until an upload under the prefix has two parts, the child ends or the time is up."""
    deadline = time.monotonic() + POLL_TIMEOUT
    seen = 0
    while time.monotonic() < deadline:
        seen = max([seen, *(count_parts(client, bucket, upload) for upload in open_uploads(client, bucket, prefix))])
        if seen >= MIN_PARTS:
            return PollOutcome("parts", seen)
        if not child.is_alive():
            return PollOutcome("exited", seen)
        time.sleep(POLL_INTERVAL)
    return PollOutcome("timeout", seen)


def uploads_result(client: "BaseClient", bucket: str, prefix: str) -> tuple[Result, list[OpenUpload]]:
    """Count the open uploads and their parts under the prefix.

    Returns:
        A ``werkt`` result when ListMultipartUploads shows an upload, and the uploads.
    """
    uploads = open_uploads(client, bucket, prefix)
    parts = [count_parts(client, bucket, upload) for upload in uploads]
    outcome: Outcome = "werkt" if uploads else "faalt"
    return Result("multipart", "open uploads", outcome, f"uploads={len(uploads)} parts={parts}"), uploads


def orphan_cleanup_result(run: MaintenanceRun) -> Result:
    """Run ``ducklake_delete_orphaned_files`` and report which orphans are still on S3."""
    case = "ducklake_delete_orphaned_files"
    try:
        run.con.execute("CALL ducklake_delete_orphaned_files('lake', cleanup_all => true)")
    except duckdb.Error as err:
        return Result("multipart", case, "faalt", describe(err))
    left = orphans(run.keys(), cataloged_paths(run.con) | scheduled_paths(run.con))
    outcome: Outcome = "werkt" if not left else "faalt"
    return Result("multipart", case, outcome, f"orphans left={len(left)}")


def part_multipart(run_id: str) -> int:
    """Kill a large write in the middle of its multipart upload and measure what stays behind.

    Returns:
        0, also when a step fails: a failure is a spike result.
    """
    target, key = spike_target(), spike_key()
    client = s3_client(target, key)
    emit(lifecycle_result(client, target.bucket))
    prefix = f"{LIFECYCLE_PREFIX}{run_id}/"
    data_path = f"s3://{target.bucket}/{prefix}data/"
    con = lake_connection(target, key, data_path)
    child = multiprocessing.get_context("spawn").Process(target=big_writer, args=(data_path,))
    try:
        con.execute("CREATE TABLE lake.big (id BIGINT, pad VARCHAR)")
        child.start()
        polled = poll_parts(child, client, target.bucket, prefix)
        if polled.reason != "parts":
            detail = "timeout" if polled.reason == "timeout" else f"kind klaar vóór twee delen (exit {child.exitcode})"
            emit(Result("multipart", "open uploads", "faalt", f"{detail}; delen gezien: {polled.parts}"))
            return 0
        child.kill()
        child.join()
        result, uploads = uploads_result(client, target.bucket, prefix)
        emit(result)

        run = MaintenanceRun(con, client, target.bucket, prefix)
        rows = scalar(con, "SELECT count(*) FROM lake.big")
        lost = orphans(run.keys(), cataloged_paths(con) | scheduled_paths(con))
        outcome: Outcome = "werkt" if rows == 0 else "faalt"
        emit(Result("multipart", "catalogus", outcome, f"rows={rows} (expected 0) orphans={len(lost)}"))
        emit(orphan_cleanup_result(run))
        after = open_uploads(client, target.bucket, prefix)
        emit(Result("multipart", "uploads na cleanup", "werkt", f"before={len(uploads)} after={len(after)}"))
        now = datetime.now(UTC).isoformat()
        for upload in after:
            logger.info("MULTIPART_PENDING %s %s", upload.upload_id, now)
    finally:
        if child.is_alive():
            child.kill()
            child.join()
        con.close()
    return 0


def part_multipart_check(run_id: str) -> int:  # noqa: ARG001 - every part takes the run id
    """Check whether the lifecycle rule aborted the uploads of ``part_multipart``.

    Returns:
        0, also when an upload is too young to judge.
    """
    target, key = spike_target(), spike_key()
    now = datetime.now(UTC)
    logger.info("MULTIPART_CHECK at %s", now.isoformat())
    uploads = open_uploads(s3_client(target, key), target.bucket, LIFECYCLE_PREFIX)
    if not uploads:
        emit(Result("multipart", "lifecycle-check", "werkt", "no open uploads under multipart/"))
    for upload in uploads:
        earliest = upload.initiated + LIFECYCLE_GRACE
        if now > earliest:
            detail = f"lifecycle ruimde niet op: {upload.upload_id} initiated {upload.initiated.isoformat()}"
            emit(Result("multipart", "lifecycle-check", "faalt", detail))
        else:
            logger.info("MULTIPART_WAIT %s %s", upload.upload_id, earliest.isoformat())
    return 0


# ─── Part restore ─────────────────────────────────────────────────────────────


def delete_keys(client: "BaseClient", bucket: str, keys: set[str]) -> int:
    """Delete the keys in batches of 1000.

    Returns:
        The number of keys that S3 refused to delete.
    """
    failed = 0
    for batch in batched(sorted(keys), DELETE_BATCH, strict=False):
        response = client.delete_objects(
            Bucket=bucket, Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True}
        )
        failed += len(response.get("Errors", []))
    return failed


def admin_connection(password: str) -> "connection":
    """Return an autocommit connection to the ``postgres`` database, which CREATE and DROP DATABASE need."""
    con = psycopg2.connect(host=PG_HOST, user=PG_USER, password=password, dbname=ADMIN_DB)
    con.autocommit = True
    return con


class RestoreLab:
    """Backs up and restores the catalog database and the data prefix of one lake, under labels."""

    def __init__(self, target: S3Target, key: S3Key, client: "BaseClient", password: str) -> None:
        """Store the bucket, the key, the S3 client and the Postgres password."""
        self.target = target
        self.key = key
        self.client = client
        self.password = password

    def catalog_name(self, label: str) -> str:
        """Return the name of the backup database for a label, a constant of the spike."""
        return f"{CATALOG_DB}_backup_{label}"

    def keys(self, prefix: str) -> set[str]:
        """Return the keys under the prefix."""
        return list_keys(self.client, self.target.bucket, prefix)

    def copy_prefix(self, source: str, destination: str) -> int:
        """Copy every object under the source prefix to the same relative key under the destination prefix."""
        keys = self.keys(source)
        for source_key in keys:
            self.client.copy_object(
                Bucket=self.target.bucket,
                Key=f"{destination}{source_key[len(source) :]}",
                CopySource={"Bucket": self.target.bucket, "Key": source_key},
            )
        return len(keys)

    def run_admin(self, statement: sql.Composed) -> None:
        """Run one statement on the ``postgres`` database."""
        with closing(admin_connection(self.password)) as con, con.cursor() as cursor:
            cursor.execute(statement)

    def clone_database(self, source: str, name: str) -> None:
        """Create the database ``name`` as a copy of ``source``. No connection to ``source`` may be open."""
        self.run_admin(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(source)))

    def replace_database(self, source: str, name: str) -> None:
        """Drop the database ``name`` and create it again as a copy of ``source``."""
        self.run_admin(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        self.clone_database(source, name)

    def backup(self, label: str, prefix: str) -> None:
        """Back up the catalog database and the ``<prefix>data/`` prefix under the label."""
        self.clone_database(CATALOG_DB, self.catalog_name(label))
        self.copy_prefix(f"{prefix}data/", f"{prefix}backup-{label}/")

    def restore_catalog(self, label: str) -> None:
        """Restore the catalog database from the backup of the label."""
        self.replace_database(self.catalog_name(label), CATALOG_DB)

    def restore_bucket(self, label: str, prefix: str) -> None:
        """Empty the data prefix and copy the backup of the label back.

        Raises:
            RuntimeError: If S3 refuses to delete a key.
        """
        failed = delete_keys(self.client, self.target.bucket, self.keys(f"{prefix}data/"))
        if failed:
            msg = f"{failed} keys under {prefix}data/ could not be deleted"
            raise RuntimeError(msg)
        self.copy_prefix(f"{prefix}backup-{label}/", f"{prefix}data/")


def measure_restore(lab: RestoreLab, prefix: str, scenario: str, expected_rows: int) -> Result:
    """Open the restored lake and judge its rows, its dangling paths and its orphans.

    Args:
        lab: The lab with the S3 client and the target.
        prefix: The ``restore/<run_id>/`` prefix.
        scenario: The name of the scenario.
        expected_rows: The rows that the catalog moment had.

    Returns:
        The restore result. A failing read of the rows makes ``rows_ok`` false and shows the error.
    """
    data_prefix = f"{prefix}data/"
    con = lake_connection(lab.target, lab.key, f"s3://{lab.target.bucket}/{data_prefix}")
    error = ""
    rows_ok = False
    try:
        try:
            # count(*) comes from the catalog statistics, so read every row to open the data files.
            rows_ok = len(con.execute(f"SELECT * FROM {RESTORE_TABLE}").fetchall()) == expected_rows  # noqa: S608
        except duckdb.Error as err:
            error = f"; {describe(err)}"
        listed = lab.keys(data_prefix)
        cataloged = cataloged_paths(con)
        lost = orphans(listed, cataloged | scheduled_paths(con))
        missing = dangling(listed, cataloged)
    finally:
        con.close()
    result = restore_result(scenario, rows_ok=rows_ok, dangling_keys=missing, orphan_keys=lost)
    return replace(result, detail=f"{result.detail}{error}")


def write_timeline(lab: RestoreLab, prefix: str) -> None:
    """Write T0 and T1 of the restore timeline, back up both stores as T1, then write T2 and back up as T2.

    T2 deletes all rows, inserts new rows and runs ``CHECKPOINT`` with immediate cleanup, which removes the files of T0 and T1.
    """
    data_path = f"s3://{lab.target.bucket}/{prefix}data/"
    con = lake_connection(lab.target, lab.key, data_path)
    try:
        con.execute(f"CREATE TABLE {RESTORE_TABLE} (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER)")
        con.execute(f"INSERT INTO {RESTORE_TABLE} VALUES {SEED_ROWS}")  # noqa: S608
        con.execute(f"INSERT INTO {RESTORE_TABLE} VALUES {T1_EXTRA_ROW}")  # noqa: S608
    finally:
        con.close()
    t1_keys = lab.keys(f"{prefix}data/")
    lab.backup("t1", prefix)

    con = lake_connection(lab.target, lab.key, data_path)
    try:
        con.execute(f"DELETE FROM {RESTORE_TABLE}")  # noqa: S608
        con.execute(f"INSERT INTO {RESTORE_TABLE} VALUES {T2_ROWS_SQL}")  # noqa: S608
        enable_immediate_cleanup(con)
        con.execute("CHECKPOINT lake")
    finally:
        con.close()
    removed = t1_keys - lab.keys(f"{prefix}data/")
    if removed:
        emit(
            Result(
                "restore",
                "tijdlijn",
                "werkt",
                f"CHECKPOINT removed {len(removed)} of {len(t1_keys)} files of T0 and T1",
            )
        )
    else:
        emit(Result("restore", "tijdlijn", "faalt", "CHECKPOINT wiste niets"))
    lab.backup("t2", prefix)


def part_restore(run_id: str) -> int:
    """Restore the catalog and the bucket from different moments and measure what is left.

    Returns:
        0, also when a scenario fails: a failure is a spike result.
    """
    target, key = spike_target(), spike_key()
    prefix = f"restore/{run_id}/"
    lab = RestoreLab(target, key, s3_client(target, key), env("DUCKLAKE_S3_SPIKE_PG_PASSWORD"))
    write_timeline(lab, prefix)
    scenarios = (
        ("catalogus T1, bucket T1", "t1", "t1", T1_ROWS),
        ("catalogus T1, bucket T2", "t1", "t2", T1_ROWS),
        ("catalogus T2, bucket T1", "t2", "t1", T2_ROWS),
    )
    for scenario, catalog_label, bucket_label, expected_rows in scenarios:
        try:
            lab.restore_catalog(catalog_label)
            lab.restore_bucket(bucket_label, prefix)
            emit(measure_restore(lab, prefix, scenario, expected_rows))
        except (duckdb.Error, psycopg2.Error, ClientError, RuntimeError) as err:
            emit(Result("restore", scenario, "faalt", describe(err)))

    scenario = "catalogus T1, bucket T2 zonder cleanup tussen T1 en T2"
    try:
        lab.restore_catalog("t1")
        lab.restore_bucket("t1", prefix)
        con = lake_connection(target, key, f"s3://{target.bucket}/{prefix}data/")
        try:
            con.execute(f"INSERT INTO {RESTORE_TABLE} VALUES {LATER_ROW}")  # noqa: S608
        finally:
            con.close()
        lab.restore_catalog("t1")
        emit(measure_restore(lab, prefix, scenario, T1_ROWS))
    except (duckdb.Error, psycopg2.Error, ClientError, RuntimeError) as err:
        emit(Result("restore", scenario, "faalt", describe(err)))
    return 0


# ─── Part clients ─────────────────────────────────────────────────────────────


def as_text(output: str | bytes | None) -> str:
    """Return the output of a subprocess as text. A timeout gives bytes or None."""
    if output is None:
        return ""
    return output.decode(errors="replace") if isinstance(output, bytes) else output


def tail(text: str) -> str:
    """Return the last error-length characters of the text, redacted and on one line."""
    one_line = clip(text, secret_values(), len(text))
    return one_line[-ERROR_LENGTH:]


def client_env(row: ClientRow, run_id: str) -> dict[str, str]:
    """Return the environment of one ``clients.py`` run.

    ``VIRTUAL_ENV``, every ``UV_*`` variable and the Postgres password are left out, the ``bin`` directory
    of the runner's own environment (``sys.prefix``) is removed from ``PATH``, ``UV_CACHE_DIR`` is set
    to the client cache, and the checksum variables follow the row.
    """
    child = {
        name: value
        for name, value in os.environ.items()
        if name != "VIRTUAL_ENV" and not name.startswith("UV_") and not name.endswith("_PG_PASSWORD")
    }
    if "PATH" in child:
        child["PATH"] = without_path_entry(child["PATH"], str(Path(sys.prefix) / "bin"))
    child["UV_CACHE_DIR"] = CLIENT_CACHE_DIR
    child["DUCKLAKE_S3_SPIKE_CLIENT_LABEL"] = row.label
    child["DUCKLAKE_S3_SPIKE_RUN_ID"] = run_id
    for name in CHECKSUM_VARIABLES:
        if row.checksum_env:
            child[name] = "when_required"
        else:
            child.pop(name, None)
    return child


def run_client(row: ClientRow, run_id: str) -> None:
    """Run ``clients.py`` for one row, log its output and log a failure when it gave no result."""
    case = f"{row.client} {row.label}"
    detail = f"checksum_env={row.checksum_env}"
    stdout = stderr = ""
    problem: str | None = None
    try:
        done = subprocess.run(  # noqa: S603 - the arguments are constants of the spike
            uv_args(row),
            cwd=SPIKE_CWD,
            env=client_env(row, run_id),
            capture_output=True,
            text=True,
            timeout=CLIENT_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as err:
        stdout, stderr = as_text(err.stdout), as_text(err.stderr)
        problem = f"timeout after {CLIENT_TIMEOUT} s"
    else:
        stdout, stderr = done.stdout, done.stderr
        if done.returncode != 0:
            problem = f"exit {done.returncode}"
    results = 0
    for line in stdout.splitlines():
        logger.info("%s", clip(line, secret_values(), CLIENT_LINE_LENGTH))
        results += line.startswith("RESULT ")
    if problem and not results:
        emit(Result("clients", case, "faalt", f"{detail}; {problem}; {tail(stderr)}"))
    elif problem:
        logger.info("%s ended with %s after %d results", case, problem, results)


def part_clients(run_id: str) -> int:
    """Run every row of the client matrix in its own uv environment.

    Returns:
        0, also when a client fails: a failure is a spike result.
    """
    for row in CLIENT_MATRIX:
        run_client(row, run_id)
    return 0


# ─── Part clean ───────────────────────────────────────────────────────────────


def part_clean(run_id: str) -> int:  # noqa: ARG001 - every part takes the run id
    """Empty the spike bucket: remove the lifecycle rule, abort every open upload and delete every object.

    Returns:
        1 when the bucket is not a spike bucket or when an abort or a delete failed, else 0.
    """
    target, key = spike_target(), spike_key()
    reason = empty_refusal(target.bucket)
    if reason is not None:
        sys.stderr.write(f"{reason}\n")
        return 1
    client = s3_client(target, key)
    try:
        client.delete_bucket_lifecycle(Bucket=target.bucket)
    except ClientError as err:
        logger.warning("The lifecycle rule was not removed: %s", describe(err))
    aborted = 0
    failed = 0
    for upload in open_uploads(client, target.bucket, ""):
        try:
            client.abort_multipart_upload(Bucket=target.bucket, Key=upload.key, UploadId=upload.upload_id)
            aborted += 1
        except ClientError as err:
            failed += 1
            logger.error("Abort of %s failed: %s", upload.upload_id, describe(err))  # noqa: TRY400 - a traceback is not redacted
    keys = list_keys(client, target.bucket, "")
    refused = delete_keys(client, target.bucket, keys)
    logger.info("CLEAN aborted=%d deleted=%d", aborted, len(keys) - refused)
    return 1 if failed or refused else 0


# ─── Entry point ──────────────────────────────────────────────────────────────

PARTS: dict[str, Callable[[str], int]] = {
    "maintenance": part_maintenance,
    "concurrency": part_concurrency,
    "multipart": part_multipart,
    "multipart-check": part_multipart_check,
    "restore": part_restore,
    "clients": part_clients,
    "clean": part_clean,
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
    install_redaction()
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
