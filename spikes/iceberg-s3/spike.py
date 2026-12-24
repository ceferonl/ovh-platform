# SPDX-License-Identifier: MPL-2.0
"""Iceberg on S3 spike (#369): Lakekeeper, DuckDB, PyIceberg, Trino and Flink on OVHcloud Object Storage.

Usage: ``python spike.py <part>``, with part ``tables``, ``layout`` or ``clean``.
Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import json
import logging
import sys
import time
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass
from importlib.metadata import version
from typing import TYPE_CHECKING

import boto3
import duckdb
import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError
from cases import (
    LAYOUTS,
    TABLE_NAMES,
    PolicyRound,
    ReadAttempt,
    Result,
    WrittenFiles,
    access_result,
    diff_listing,
    empty_refusal,
    is_refusal,
    key_of,
    other_read_result,
    own_read_result,
    policy_active,
    policy_result,
    reader_policy,
    rows_of,
    run_id_of,
    sql_values,
    table_properties,
    write_result,
)
from engines import (
    cancel_job,
    cluster_overview,
    create_warehouse,
    duckdb_connection,
    flink_session,
    job_failure,
    pyiceberg_catalog,
    referenced_keys,
    trino_query,
    wait_job,
)
from pyiceberg.exceptions import RESTError, TableAlreadyExistsError
from s3 import (
    count_access,
    delete_keys,
    describe,
    emit,
    env,
    error_code,
    install_redaction,
    list_keys,
    list_open_uploads,
    owner_key,
    reader_key,
    s3_client,
    spike_target,
)

if TYPE_CHECKING:
    from botocore.client import BaseClient
    from cases import Layout, Row, TableName, Writer
    from engines import FlinkSession
    from pyiceberg.catalog import Catalog
    from s3 import S3Target

logger = logging.getLogger(__name__)

NO_BUCKET = "NoSuchBucket"
POLICY_TIMEOUT = 480
FLINK_JOB_TIMEOUT = 120
FLINK_CANCEL_TIMEOUT = 60
TABLE_SCHEMA = pa.schema([("id", pa.int64()), ("org", pa.string()), ("name", pa.string()), ("scale", pa.int32())])


@dataclass(frozen=True)
class LayoutTable:
    """A table of one layout and its key prefix in the bucket."""

    layout: "Layout"
    name: "TableName"
    prefix: str

    @property
    def identifier(self) -> str:
        """The namespace and the name of the table."""
        return table_identifier(self.layout, self.name)


@dataclass(frozen=True)
class SqlWriter:
    """An engine that writes with SQL, and the name of the catalog in that engine."""

    name: "Writer"
    catalog: str
    run: Callable[[str], object]


def table_identifier(layout: "Layout", name: "TableName") -> str:
    """Return the namespace and the name of a table of a layout."""
    return f"layout_{layout}.{name}"


def written_by(client: "BaseClient", table: LayoutTable, bucket: str, write: Callable[[], object]) -> WrittenFiles:
    """Run a write to the table between two listings of the whole bucket and return the new keys."""
    before = list_keys(client, bucket, "")
    write()
    return WrittenFiles(table.name, table.prefix, diff_listing(before, list_keys(client, bucket, "")).added)


# ─── Part tables ──────────────────────────────────────────────────────────────


def try_data_path(catalog: "Catalog", target: "S3Target", run_id: str) -> None:
    """Log whether the catalog accepts a table with its data files outside the table prefix."""
    case = "write.data.path create"
    properties = {**table_properties("hash"), "write.data.path": f"s3://{target.bucket}/shared/{run_id}"}
    catalog.create_namespace("probe")
    try:
        catalog.create_table("probe.data_path", schema=TABLE_SCHEMA, properties=properties)
    except (RESTError, TableAlreadyExistsError) as err:
        # Lakekeeper refuses the property with HTTP 409, which PyIceberg takes for an existing table.
        emit(Result("layout", case, "faalt", describe(err)))
        return
    catalog.drop_table("probe.data_path")
    emit(Result("layout", case, "werkt", "the catalog accepts the property, table dropped"))


def part_tables(run_id: str) -> int:
    """Create the tables ``own`` and ``other`` of each layout, write them with PyIceberg and log the reader policies.

    Returns:
        0, because an error breaks off the part.
    """
    target = spike_target()
    create_warehouse(target, owner_key(), run_id)
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    client = s3_client(target, owner_key())
    try_data_path(catalog, target, run_id)
    policies: dict[str, dict[str, list[str]]] = {}
    for layout in LAYOUTS:
        catalog.create_namespace(f"layout_{layout}")
        for name in TABLE_NAMES:
            created = catalog.create_table(
                table_identifier(layout, name),
                schema=TABLE_SCHEMA,
                properties={"format-version": "2", **table_properties(layout)},
            )
            table = LayoutTable(layout, name, key_of(created.location(), target.bucket))
            columns = zip(*rows_of("pyiceberg", name), strict=True)
            rows = pa.table([list(column) for column in columns], schema=TABLE_SCHEMA)
            written = written_by(client, table, target.bucket, lambda table=created, rows=rows: table.append(rows))
            emit(write_result(layout, "pyiceberg", written))
            if name == "own":
                policies[layout] = reader_policy(table.prefix)
    logger.info("POLICY %s", json.dumps(policies))
    return 0


# ─── Part layout ──────────────────────────────────────────────────────────────


def run_flink_insert(session: "FlinkSession", statement: str) -> None:
    """Run an INSERT in Flink and wait until its job has committed.

    Raises:
        RuntimeError: The job does not finish. The message has its deepest cause and is not redacted.
        TimeoutError: The job does not end in time. It is cancelled first.
    """
    job_id = session.execute(statement)
    try:
        state = wait_job(job_id, FLINK_JOB_TIMEOUT)
    except TimeoutError:
        # A job that runs on can commit during a later step.
        cancel_job(job_id)
        wait_job(job_id, FLINK_CANCEL_TIMEOUT)
        raise
    if state != "FINISHED":
        msg = f"Flink job {state}: {job_failure(job_id)}"
        raise RuntimeError(msg)


def write_with(writer: SqlWriter, table: LayoutTable, client: "BaseClient", bucket: str) -> list["Row"]:
    """Add the rows of the writer to the table and log where the new files are.

    Returns:
        The rows that the writer added, or no rows when the write failed.
    """
    rows = rows_of(writer.name, table.name)
    statement = f"INSERT INTO {writer.catalog}.{table.identifier} VALUES {sql_values(rows)}"  # noqa: S608 - only constants of the spike
    try:
        written = written_by(client, table, bucket, lambda: writer.run(statement))
    except Exception as err:  # noqa: BLE001 - a failed write is a measurement
        emit(Result("layout", f"{table.layout} {writer.name} write", "faalt", f"{table.name}: {describe(err)}"))
        return []
    emit(write_result(table.layout, writer.name, written))
    return rows


def try_operations(target: "S3Target", layout: "Layout", key: str) -> dict[str, str]:
    """Try GET, HEAD and LIST on an object with the reader key of a layout, over a new connection.

    Returns:
        The redacted error text of each operation that fails.
    """
    errors: dict[str, str] = {}
    with closing(s3_client(target, reader_key(layout))) as reader:
        operations: dict[str, Callable[[], object]] = {
            "GET": lambda: reader.get_object(Bucket=target.bucket, Key=key),
            "HEAD": lambda: reader.head_object(Bucket=target.bucket, Key=key),
            "LIST": lambda: list_keys(reader, target.bucket, key),
        }
        for name, operation in operations.items():
            try:
                operation()
            except (BotoCoreError, ClientError) as err:
                errors[name] = describe(err)
    return errors


def wait_policy(target: "S3Target", layout: "Layout", key: str) -> list[PolicyRound]:
    """Try the read operations on an object of the own table until the policy of the reader is active.

    There is no pause between the rounds, because the number of connections counts, and not only the time.

    Returns:
        All rounds. The policy is not active when the rounds end at the time limit.
    """
    start = time.monotonic()
    rounds: list[PolicyRound] = []
    while not policy_active(rounds):
        waited = time.monotonic() - start
        if waited > POLICY_TIMEOUT:
            break
        rounds.append(PolicyRound(waited, try_operations(target, layout, key)))
    return rounds


def attempt_read(read: Callable[[], Collection[object]], expected: Collection[object]) -> ReadAttempt:
    """Read with a reader key and compare the result with what the owner wrote."""
    try:
        found = read()
    except Exception as err:  # noqa: BLE001 - the error is the measurement
        return ReadAttempt(found=0, complete=False, error=describe(err), refused=is_refusal(str(err)))
    complete = len(found) == len(expected) and set(found) == set(expected)
    return ReadAttempt(found=len(found), complete=complete, error=None, refused=False)


def judge_lists(own: LayoutTable, other: LayoutTable, client: "BaseClient", target: "S3Target") -> None:
    """List the own prefix, the other prefix and the whole bucket with the reader key and log the results.

    Args:
        own: The table of the reader.
        other: The table outside the policy of the reader.
        client: The client with the key of the owner, for the expected listing.
        target: The bucket.
    """
    reader = s3_client(target, reader_key(own.layout))
    own_prefix = f"{own.prefix}/"
    expected = list_keys(client, target.bucket, own_prefix)
    result = own_read_result(
        f"{own.layout} boto3 list own", attempt_read(lambda: list_keys(reader, target.bucket, own_prefix), expected)
    )
    emit(result)
    for scope, prefix in (("other", f"{other.prefix}/"), ("bucket", "")):
        attempt = attempt_read(lambda prefix=prefix: list_keys(reader, target.bucket, prefix), ())
        emit(other_read_result(f"{own.layout} boto3 list {scope}", attempt, own_readable=result.outcome == "werkt"))


def scan_pyiceberg(target: "S3Target", table: LayoutTable) -> list["Row"]:
    """Return all rows of a table, read by PyIceberg with the reader key of its layout."""
    catalog = pyiceberg_catalog(target, reader_key(table.layout), "pyarrow")
    rows = catalog.load_table(table.identifier).scan().to_arrow().to_pylist()
    return [(row["id"], row["org"], row["name"], row["scale"]) for row in rows]


def scan_duckdb(target: "S3Target", table: LayoutTable) -> list["Row"]:
    """Return all rows of a table, read by a new DuckDB connection with the reader key of its layout."""
    with closing(duckdb_connection(target, reader_key(table.layout))) as con:
        return con.execute(f"SELECT id, org, name, scale FROM lake.{table.identifier}").fetchall()  # noqa: S608 - only constants of the spike


def judge_reader(own: LayoutTable, other: LayoutTable, own_rows: list["Row"], target: "S3Target") -> None:
    """Read both tables of a layout with its reader key and log what the service allows.

    The cases run only after GET, HEAD and LIST on a metadata file of the own table are allowed.

    Args:
        own: The table of the reader.
        other: The table outside the policy of the reader.
        own_rows: The rows that the own table must have.
        target: The bucket.
    """
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    client = s3_client(target, owner_key())
    reader = s3_client(target, reader_key(own.layout))
    tables = {table: catalog.load_table(table.identifier) for table in (own, other)}
    rounds = wait_policy(target, own.layout, key_of(tables[own].metadata_location, target.bucket))
    emit(policy_result(own.layout, rounds))
    if not policy_active(rounds):
        return
    counts = {
        table: count_access(
            reader,
            target.bucket,
            list_keys(client, target.bucket, f"{table.prefix}/") | referenced_keys(loaded, target.bucket),
        )
        for table, loaded in tables.items()
    }
    emit(access_result(own.layout, "boto3", counts[own], counts[other]))
    judge_lists(own, other, client, target)
    for engine, scan in (("pyiceberg", scan_pyiceberg), ("duckdb", scan_duckdb)):
        case = f"{own.layout} {engine} reader"
        result = own_read_result(f"{case} own", attempt_read(lambda scan=scan: scan(target, own), own_rows))
        emit(result)
        attempt = attempt_read(lambda scan=scan: scan(target, other), ())
        emit(other_read_result(f"{case} other", attempt, own_readable=result.outcome == "werkt"))


def part_layout(run_id: str) -> int:  # noqa: ARG001 - the tables have the run id of the part tables
    """Write the tables of the part ``tables`` with DuckDB, Trino and Flink and read them with the reader keys.

    Returns:
        0, because a measured failure is a result.
    """
    target = spike_target()
    client = s3_client(target, owner_key())
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    tables = {
        (layout, name): LayoutTable(
            layout, name, key_of(catalog.load_table(table_identifier(layout, name)).location(), target.bucket)
        )
        for layout in LAYOUTS
        for name in TABLE_NAMES
    }
    logger.info("TABLES run %s", ", ".join(sorted({run_id_of(table.prefix) for table in tables.values()})))
    rows = {table: rows_of("pyiceberg", table.name) for table in tables.values()}
    with closing(duckdb_connection(target, owner_key())) as con:
        session = flink_session(target)
        writers = (
            SqlWriter("duckdb", "lake", con.execute),
            SqlWriter("trino", "iceberg", trino_query),
            SqlWriter("flink", "lake", lambda statement: run_flink_insert(session, statement)),
        )
        for table in tables.values():
            for writer in writers:
                rows[table].extend(write_with(writer, table, client, target.bucket))
    for layout in LAYOUTS:
        own = tables[layout, "own"]
        judge_reader(own, tables[layout, "other"], rows[own], target)
    return 0


# ─── Part clean ───────────────────────────────────────────────────────────────


def part_clean(run_id: str) -> int:  # noqa: ARG001 - every part takes the run id
    """Empty the spike bucket: abort every open upload and delete every object. A missing bucket counts as empty.

    Returns:
        1 when the bucket is not a spike bucket or when an abort or a delete failed, else 0.
    """
    target = spike_target()
    reason = empty_refusal(target.bucket)
    if reason is not None:
        logger.error("%s", reason)
        return 1
    client = s3_client(target, owner_key())
    try:
        uploads = list_open_uploads(client, target.bucket)
    except ClientError as err:
        if error_code(err) != NO_BUCKET:
            raise
        logger.info("CLEAN the bucket does not exist")
        return 0
    failed = 0
    for upload in uploads:
        try:
            client.abort_multipart_upload(Bucket=target.bucket, Key=upload.key, UploadId=upload.upload_id)
        except ClientError as err:
            failed += 1
            logger.error("Abort of an upload of %s failed: %s", upload.key, describe(err))  # noqa: TRY400 - a traceback is not redacted
    keys = list_keys(client, target.bucket, "")
    refused = delete_keys(client, target.bucket, keys)
    logger.info("CLEAN aborted=%d deleted=%d", len(uploads) - failed, len(keys) - refused)
    return 1 if failed or refused else 0


# ─── Entry point ──────────────────────────────────────────────────────────────

PARTS: dict[str, Callable[[str], int]] = {
    "tables": part_tables,
    "layout": part_layout,
    "clean": part_clean,
}


def duckdb_extensions() -> str:
    """Return the names and versions of the extensions that DuckDB loads for Iceberg on S3."""
    with closing(duckdb.connect()) as con:
        con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs")
        rows = con.execute(
            "SELECT extension_name, extension_version FROM duckdb_extensions() "
            "WHERE extension_name IN ('iceberg', 'httpfs') ORDER BY extension_name"
        ).fetchall()
    return ", ".join(f"{name} {extension_version}" for name, extension_version in rows)


def log_versions(run_id: str) -> None:
    """Log the version of every client and engine, the checksum mode and the run id."""
    logger.info(
        "VERSIONS duckdb %s (%s), pyiceberg %s, pyarrow %s, s3fs %s, boto3 %s, trino %s, flink %s, mode %s, run %s",
        duckdb.__version__,
        duckdb_extensions(),
        version("pyiceberg"),
        version("pyarrow"),
        version("s3fs"),
        boto3.__version__,
        trino_query("SELECT version()")[0][0],
        cluster_overview().version,
        env("ICEBERG_S3_SPIKE_MODE"),
        run_id,
    )


def main(part: str) -> int:
    """Run one part and log its results.

    Returns:
        The exit code of the part, or 1 when the part itself breaks off. A measured failure gives 0.

    Raises:
        ValueError: If the part is unknown.
    """
    install_redaction()
    if part not in PARTS:
        msg = f"Unknown part {part!r}, expected one of {', '.join(PARTS)}"
        raise ValueError(msg)
    run_id = time.strftime("%Y%m%d-%H%M%S")
    try:
        # The recipe starts no engine for clean.
        if part == "clean":
            logger.info("VERSIONS boto3 %s, run %s", boto3.__version__, run_id)
        else:
            log_versions(run_id)
        return PARTS[part](run_id)
    except Exception as err:  # noqa: BLE001 - a broken part is a spike result, logged without a secret
        emit(Result(part, part, "faalt", describe(err)))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
