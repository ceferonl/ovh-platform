# SPDX-License-Identifier: MPL-2.0
"""Iceberg on S3 spike (#369): Lakekeeper, DuckDB, PyIceberg, Trino and Flink on OVHcloud Object Storage.

Usage: ``python spike.py <part>``, with part ``tables``, ``layout``, ``checksums``, ``maintenance``, ``race`` or ``clean``.
Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import json
import logging
import sys
import time
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version
from typing import TYPE_CHECKING, Literal

import boto3
import duckdb
import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError
from cases import (
    JOB_CANCELED,
    LAYOUTS,
    NO_UNCOMMITTED,
    OWNER_OPERATIONS,
    READER_OPERATIONS,
    TABLE_NAMES,
    WRITE_STEPS,
    PolicyRound,
    RaceEnd,
    ReadAttempt,
    Result,
    StepKeys,
    TableView,
    WrittenFiles,
    access_result,
    cancel_and_wait,
    checksum_case,
    checksum_clients,
    control_error,
    data_files,
    delete_result,
    diff_listing,
    drop_error,
    empty_refusal,
    expire_error,
    failed_result,
    is_refusal,
    key_of,
    lost_keys,
    maintenance_result,
    multipart_result,
    objects_line,
    orphan_keys,
    orphans_line,
    other_read_result,
    overreach_error,
    own_read_result,
    policy_active,
    policy_result,
    race_files,
    race_result,
    read_result,
    reader_policy,
    rewrite_error,
    rows_of,
    run_id_of,
    small_result,
    sql_values,
    step_evidence,
    table_properties,
    uncommitted_files,
    wait_or_stop,
    write_result,
)
from engines import (
    JOB_END,
    cancel_job,
    cluster_overview,
    create_warehouse,
    delete_file_keys,
    duckdb_connection,
    flink_session,
    job_failure,
    job_state,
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
    short,
    spike_target,
    stored_objects,
)

if TYPE_CHECKING:
    from botocore.client import BaseClient
    from cases import ChecksumClient, ChecksumStep, Layout, Row, StoredObject, TableName, Writer
    from engines import FlinkSession
    from pyiceberg.catalog import Catalog
    from pyiceberg.table import Table
    from s3 import S3Target

logger = logging.getLogger(__name__)

NO_BUCKET = "NoSuchBucket"
POLICY_TIMEOUT = 480
PROBE_PREFIX = "probe/owner-policy"
# This object exists after the policy of the owner was active for a full stretch on this bucket.
OWNER_MARKER = f"{PROBE_PREFIX}/active"
FLINK_JOB_TIMEOUT = 120
FLINK_CANCEL_TIMEOUT = 60
CANCEL_PAUSE = 2
TABLE_SCHEMA = pa.schema([("id", pa.int64()), ("org", pa.string()), ("name", pa.string()), ("scale", pa.int32())])
CHECKSUM_SCHEMA = pa.schema([("id", pa.int64()), ("payload", pa.string())])
SMALL_ROWS = 2
UUID_LENGTH = 36
UUID_ROWS = 2_000_000
TRINO_ROWS = 1_000_000
FLINK_ROWS = 400_000
# With two UUIDs per row, the file is larger than one upload part of s3fs, which is 50 MB.
PYICEBERG_UUIDS = 2
FLINK_TEXT_LENGTH = 100
MAINTAINED_INSERTS = 10
NEIGHBOUR_INSERTS = 2
# The seconds between the last write and a cleanup with 0 s of retention.
# LastModified has a resolution of 1 s, and the clocks of the runner, Trino and S3 can differ.
RETENTION_PAUSE = 5
WATCH_INTERVAL = 5
PURGE_TIMEOUT = 180
# The seconds during which the spike watches the table directory after a drop without purge.
DROP_WATCH = 60
RACE_RETENTIONS = ("0s", "1h")
# Flink closes a data file at this size, also between two checkpoints.
RACE_PROPERTIES = {"write.target-file-size-bytes": "1048576", "write.parquet.row-group-size-bytes": "262144"}
RACE_ROWS_PER_SECOND = 5000
RACE_TEXT_LENGTH = 200
RACE_CHECKPOINT_INTERVAL = "30s"
MIN_UNCOMMITTED = 3
UNCOMMITTED_TIMEOUT = 180
NEW_SNAPSHOTS = 2
COMMIT_TIMEOUT = 180
RACE_INTERVAL = 1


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


# ─── Policy ───────────────────────────────────────────────────────────────────


def failed_operations(operations: dict[str, Callable[[], object]]) -> dict[str, str]:
    """Run every operation and return the redacted error text of each one that fails."""
    errors: dict[str, str] = {}
    for name, operation in operations.items():
        try:
            operation()
        except (BotoCoreError, ClientError) as err:
            errors[name] = describe(err)
    return errors


def try_reader(target: "S3Target", layout: "Layout", key: str) -> dict[str, str]:
    """Try ``READER_OPERATIONS`` on an object with the reader key of a layout, over a new connection.

    Returns:
        The redacted error text of each operation that fails.
    """
    with closing(s3_client(target, reader_key(layout))) as reader:
        return failed_operations(
            {
                "GET": lambda: reader.get_object(Bucket=target.bucket, Key=key),
                "HEAD": lambda: reader.head_object(Bucket=target.bucket, Key=key),
                "LIST": lambda: list_keys(reader, target.bucket, key),
            }
        )


def try_owner(target: "S3Target") -> dict[str, str]:
    """Try ``OWNER_OPERATIONS`` with the key of the owner, over a new connection.

    PUT writes two objects. GET, HEAD and LIST use the first one, and DELETE removes the second one.

    Returns:
        The redacted error text of each operation that fails.
    """
    kept, scratch = f"{PROBE_PREFIX}/kept", f"{PROBE_PREFIX}/scratch"
    with closing(s3_client(target, owner_key())) as owner:

        def put() -> None:
            for key in (kept, scratch):
                owner.put_object(Bucket=target.bucket, Key=key, Body=b"probe")

        return failed_operations(
            {
                "PUT": put,
                "GET": lambda: owner.get_object(Bucket=target.bucket, Key=kept),
                "HEAD": lambda: owner.head_object(Bucket=target.bucket, Key=kept),
                "LIST": lambda: list_keys(owner, target.bucket, kept),
                "DELETE": lambda: owner.delete_object(Bucket=target.bucket, Key=scratch),
            }
        )


def wait_policy(try_round: Callable[[], dict[str, str]], *, proven: bool = False) -> list[PolicyRound]:
    """Try the operations of a key, without a pause between the rounds, until its policy is active.

    Args:
        try_round: Tries every operation and returns the redacted error text of each one that fails.
        proven: Whether the same policy was active before.

    Returns:
        All rounds. The policy is not active when the rounds end at the time limit.
    """
    start = time.monotonic()
    rounds: list[PolicyRound] = []
    while not policy_active(rounds, proven=proven):
        waited = time.monotonic() - start
        if waited > POLICY_TIMEOUT:
            break
        rounds.append(PolicyRound(waited, try_round()))
    return rounds


def owner_ready(target: "S3Target") -> bool:
    """Wait until the policy of the owner is active and log the result.

    The first full stretch on a bucket leaves ``OWNER_MARKER``. With that object, one allowed round is enough.

    Returns:
        Whether the policy is active.
    """
    with closing(s3_client(target, owner_key())) as owner:
        try:
            proven = OWNER_MARKER in list_keys(owner, target.bucket, OWNER_MARKER)
        except (BotoCoreError, ClientError):
            proven = False
        rounds = wait_policy(lambda: try_owner(target), proven=proven)
        emit(policy_result("owner", OWNER_OPERATIONS, rounds, proven=proven))
        active = policy_active(rounds, proven=proven)
        if active and not proven:
            owner.put_object(Bucket=target.bucket, Key=OWNER_MARKER, Body=b"active")
    return active


# ─── Part tables ──────────────────────────────────────────────────────────────


def try_data_path(catalog: "Catalog", target: "S3Target", run_id: str) -> None:
    """Log whether the catalog accepts a table with its data files outside the table prefix."""
    case = "write.data.path create"
    properties = {**table_properties("hash"), "write.data.path": f"s3://{target.bucket}/shared/{run_id}"}
    catalog.create_namespace("probe")
    try:
        catalog.create_table("probe.data_path", schema=TABLE_SCHEMA, properties=properties)
    except (RESTError, TableAlreadyExistsError) as err:
        # PyIceberg reports the refusal of Lakekeeper as TableAlreadyExistsError.
        emit(Result("layout", case, "faalt", describe(err)))
        return
    catalog.drop_table("probe.data_path")
    emit(Result("layout", case, "werkt", "the catalog accepts the property, table dropped"))


def part_tables(run_id: str) -> int:
    """Create the tables ``own`` and ``other`` of each layout, write them with PyIceberg and log the reader policies.

    Returns:
        1 when the policy of the owner does not become active, else 0. Another error breaks off the part.
    """
    target = spike_target()
    if not owner_ready(target):
        logger.info("NOT RUN tables: the policy of the owner is not active")
        return 1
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


def stop_job(job_id: str) -> str:
    """Cancel a Flink job and wait until it ends. Each error, also that of a job that has already ended, is only logged.

    Returns:
        The final state, or ``UNKNOWN`` when the JobManager does not tell it.
    """
    return cancel_and_wait(
        lambda: cancel_job(job_id),
        lambda: wait_job(job_id, FLINK_CANCEL_TIMEOUT),
        pause=lambda: time.sleep(CANCEL_PAUSE),
        report=lambda err: logger.error("Stop of the Flink job, failed request: %s", describe(err)),
    )


def run_flink_insert(session: "FlinkSession", statement: str) -> None:
    """Run an INSERT in Flink and wait until its job has committed.

    Raises:
        RuntimeError: The job does not finish. The message has its deepest cause and is not redacted.
        TimeoutError: The job does not end in time. As after every error of the wait, the job is cancelled first.
    """
    job_id = session.execute(statement)
    state = wait_or_stop(lambda: wait_job(job_id, FLINK_JOB_TIMEOUT), lambda: stop_job(job_id))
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
    metadata_key = key_of(tables[own].metadata_location, target.bucket)
    rounds = wait_policy(lambda: try_reader(target, own.layout, metadata_key))
    emit(policy_result(own.layout, READER_OPERATIONS, rounds))
    if not policy_active(rounds):
        logger.info("NOT RUN %s, every read with the reader key: its policy is not active", own.layout)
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


# ─── Part checksums ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ChecksumTable:
    """The table of one client, its key prefix and the checksum mode of the run."""

    client: "ChecksumClient"
    mode: str
    prefix: str

    @property
    def identifier(self) -> str:
        """The namespace and the name of the table, valid without quotes in every engine."""
        return checksum_identifier(self.client)


@dataclass(frozen=True)
class ChecksumActions:
    """What one client does in each step.

    ``rows`` is the number of rows of the large write, and ``width`` the length of the text in every row.
    ``count`` gives the number of rows, and ``scan`` the number of characters in the text column.
    ``delete`` deletes the ``orphans`` planted objects by their keys. It is None when the spike sends no delete.
    """

    rows: int
    width: int
    write_small: Callable[[], object]
    write_large: Callable[[], object]
    count: Callable[[], object]
    scan: Callable[[], object]
    delete: Callable[[set[str]], object] | None = None
    orphans: int = 0


@dataclass(frozen=True)
class SqlEngine:
    """An engine that measures with SQL: how it writes, how it queries and its function for the length of a text."""

    catalog: str
    write: Callable[[str], object]
    query: Callable[[str], list[tuple[object, ...]]]
    length: str


def checksum_identifier(client: "ChecksumClient") -> str:
    """Return the namespace and the name of the table of a client."""
    return f"checksums.{client.replace('-', '_')}"


def small_rows(width: int) -> list[tuple[int, str]]:
    """Return the rows of the small write, with a text of ``width`` characters."""
    return [(row_id, "x" * width) for row_id in range(SMALL_ROWS)]


def plant_objects(client: "BaseClient", bucket: str, table: ChecksumTable, count: int) -> set[str]:
    """Put objects in the data directory of the table that no metadata refers to and return their keys."""
    keys = {f"{table.prefix}/data/orphan-{number}.parquet" for number in range(count)}
    for key in keys:
        client.put_object(Bucket=bucket, Key=key, Body=b"orphan")
    return keys


def stored_since(
    client: "BaseClient", bucket: str, table: ChecksumTable, before: set[str]
) -> "list[StoredObject] | None":
    """Return the data files of the table that are not in the earlier listing, or None when the lookup fails."""
    try:
        return stored_objects(client, bucket, data_files(list_keys(client, bucket, f"{table.prefix}/") - before))
    except (BotoCoreError, ClientError) as err:
        logger.error("Lookup of the stored files failed: %s", describe(err))  # noqa: TRY400 - a traceback is not redacted
        return None


def measure_client(target: "S3Target", table: ChecksumTable, actions: ChecksumActions) -> None:
    """Run the steps of one client and log the result of each. The first error ends the client.

    The control requests go through boto3, which sends the same headers in every mode.
    """
    client = s3_client(target, owner_key())

    def listing() -> set[str]:
        return list_keys(client, target.bucket, f"{table.prefix}/")

    def small(case: str, before: set[str]) -> Result:
        actions.write_small()
        return small_result(case, listing() - before)

    def multipart(case: str, before: set[str]) -> Result:
        actions.write_large()
        return multipart_result(case, stored_objects(client, target.bucket, data_files(listing() - before)))

    def read(case: str, before: set[str]) -> Result:  # noqa: ARG001 - every step takes the listing
        rows = SMALL_ROWS + actions.rows
        return read_result(case, (actions.count(), actions.scan()), (rows, rows * actions.width))

    def delete(case: str, before: set[str], request: Callable[[set[str]], object]) -> Result:
        planted = plant_objects(client, target.bucket, table, actions.orphans)
        request(planted)
        return delete_result(case, planted, diff_listing(before | planted, listing()))

    steps: dict[ChecksumStep, Callable[[str, set[str]], Result]] = {
        "small": small,
        "multipart": multipart,
        "read": read,
    }
    if actions.delete is not None:
        steps["delete"] = partial(delete, request=actions.delete)
    else:
        logger.info("NOT RUN %s mode=%s: delete, this spike sends no delete from this engine", table.client, table.mode)
    waiting = list(steps)
    for step, run in steps.items():
        waiting.remove(step)
        case = checksum_case(table.client, step, table.mode)
        before = listing()
        try:
            result = run(case, before)
        except Exception as err:  # noqa: BLE001 - the error is the measurement
            error = describe(err)
            stored = stored_since(client, target.bucket, table, before) if step in WRITE_STEPS else ()
            emit(failed_result(case, error, stored))
            if waiting:
                logger.info("NOT RUN %s mode=%s: %s", table.client, table.mode, ", ".join(waiting))
            return
        emit(result)


def sql_actions(engine: SqlEngine, table: ChecksumTable, large: str, size: tuple[int, int]) -> ChecksumActions:
    """Return the actions of an engine that writes and reads with SQL, without a delete.

    Args:
        engine: The engine.
        table: The table of the engine.
        large: The SELECT that gives the rows of the large write.
        size: The number of rows of the large write and the length of the text in every row.
    """
    rows, width = size
    name = f"{engine.catalog}.{table.identifier}"
    values = ", ".join(f"({row_id}, '{payload}')" for row_id, payload in small_rows(width))

    def single(statement: str) -> object:
        ((value,),) = engine.query(statement)
        return value

    return ChecksumActions(
        rows=rows,
        width=width,
        write_small=lambda: engine.write(f"INSERT INTO {name} VALUES {values}"),  # noqa: S608 - only constants of the spike
        write_large=lambda: engine.write(f"INSERT INTO {name} {large}"),
        count=lambda: single(f"SELECT count(*) FROM {name}"),  # noqa: S608 - only constants of the spike
        scan=lambda: single(f"SELECT sum({engine.length}(payload)) FROM {name}"),  # noqa: S608 - only constants of the spike
    )


def measure_duckdb(target: "S3Target", table: ChecksumTable) -> None:
    """Measure DuckDB."""
    with closing(duckdb_connection(target, owner_key())) as con:
        engine = SqlEngine("lake", con.execute, lambda statement: con.execute(statement).fetchall(), "length")
        large = f"SELECT range, uuid()::VARCHAR FROM range({UUID_ROWS})"  # noqa: S608 - only constants of the spike
        measure_client(target, table, sql_actions(engine, table, large, (UUID_ROWS, UUID_LENGTH)))


def measure_trino(target: "S3Target", table: ChecksumTable) -> None:
    """Measure Trino, which deletes the planted objects as orphan files in one batch, after ``RETENTION_PAUSE``."""
    engine = SqlEngine("iceberg", trino_query, trino_query, "length")
    large = f"SELECT sequential_number, CAST(uuid() AS varchar) FROM TABLE(sequence(1, {TRINO_ROWS}))"  # noqa: S608 - only constants of the spike
    actions = sql_actions(engine, table, large, (TRINO_ROWS, UUID_LENGTH))
    remove = f"ALTER TABLE iceberg.{table.identifier} EXECUTE remove_orphan_files(retention_threshold => '0s')"

    def delete(planted: set[str]) -> None:  # noqa: ARG001 - the procedure finds the objects itself
        time.sleep(RETENTION_PAUSE)
        trino_query(remove)

    measure_client(target, table, replace(actions, delete=delete, orphans=2))


def measure_flink(target: "S3Target", table: ChecksumTable) -> None:
    """Measure Flink, which writes with a bounded datagen job and reads in batch mode."""
    session = flink_session(target)
    session.execute("SET 'execution.checkpointing.interval' = '60s'")
    session.execute(f"""
        CREATE TEMPORARY TABLE generated (id BIGINT, payload STRING) WITH (
            'connector' = 'datagen',
            'number-of-rows' = '{FLINK_ROWS}',
            'fields.payload.length' = '{FLINK_TEXT_LENGTH}'
        )""")
    engine = SqlEngine("lake", lambda statement: run_flink_insert(session, statement), session.query, "CHAR_LENGTH")
    size = (FLINK_ROWS, FLINK_TEXT_LENGTH)
    measure_client(target, table, sql_actions(engine, table, "SELECT id, payload FROM generated", size))


def measure_pyiceberg(target: "S3Target", table: ChecksumTable, file_io: Literal["pyarrow", "fsspec"]) -> None:
    """Measure PyIceberg with one of its file systems, which deletes the planted object by its location."""
    width = PYICEBERG_UUIDS * UUID_LENGTH
    payload = " || ".join(["uuid()::VARCHAR"] * PYICEBERG_UUIDS)

    def load() -> "Table":
        return pyiceberg_catalog(target, owner_key(), file_io).load_table(table.identifier)

    def write_small() -> None:
        ids, payloads = zip(*small_rows(width), strict=True)
        load().append(pa.table([list(ids), list(payloads)], schema=CHECKSUM_SCHEMA))

    def write_large() -> None:
        with closing(duckdb.connect()) as con:
            rows = con.sql(f"SELECT range AS id, {payload} AS payload FROM range({UUID_ROWS})")  # noqa: S608 - only constants of the spike
            load().append(rows.to_arrow_table().cast(CHECKSUM_SCHEMA))

    def scan() -> object:
        rows = load().scan(selected_fields=("payload",)).to_arrow()
        with closing(duckdb.connect()) as con:
            ((characters,),) = con.from_arrow(rows).aggregate("sum(length(payload))").fetchall()
        return characters

    def delete(planted: set[str]) -> None:
        for key in planted:
            load().io.delete(f"s3://{target.bucket}/{key}")

    actions = ChecksumActions(
        rows=UUID_ROWS,
        width=width,
        write_small=write_small,
        write_large=write_large,
        count=lambda: load().scan().count(),
        scan=scan,
        delete=delete,
        orphans=1,
    )
    measure_client(target, table, actions)


CHECKSUM_MEASURES: dict["ChecksumClient", Callable[["S3Target", ChecksumTable], None]] = {
    "duckdb": measure_duckdb,
    "pyiceberg-pyarrow": lambda target, table: measure_pyiceberg(target, table, "pyarrow"),
    "pyiceberg-fsspec": lambda target, table: measure_pyiceberg(target, table, "fsspec"),
    "trino": measure_trino,
    "flink": measure_flink,
}


def part_checksums(run_id: str) -> int:
    """Write, read and delete with each client of the checksum mode, each on its own table.

    An error outside the steps, such as a failed connection, ends only that client.

    Returns:
        1 when such an error ended a client, else 0. A measured failure is a result and gives 0.
    """
    target = spike_target()
    mode = env("ICEBERG_S3_SPIKE_MODE")
    create_warehouse(target, owner_key(), run_id)
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    catalog.create_namespace("checksums")
    broken = 0
    for client in checksum_clients(mode):
        try:
            created = catalog.create_table(
                checksum_identifier(client), schema=CHECKSUM_SCHEMA, properties={"format-version": "2"}
            )
            table = ChecksumTable(client, mode, key_of(created.location(), target.bucket))
            CHECKSUM_MEASURES[client](target, table)
        except Exception as err:  # noqa: BLE001 - the other clients must still run
            broken += 1
            logger.info("NOT RUN %s mode=%s: %s", client, mode, describe(err))
    return 1 if broken else 0


# ─── Part maintenance ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class MaintenanceTable:
    """A table of the part maintenance, its key prefix, and the row count and scanned characters of its rows.

    ``delete_files`` has the keys of its delete files. No maintenance action adds one.
    """

    layout: "Layout"
    name: Literal["by_trino", "by_pyiceberg", "neighbour"]
    prefix: str
    expected: tuple[int, int]
    delete_files: frozenset[str]

    @property
    def identifier(self) -> str:
        """The namespace and the name of the table."""
        return f"maintenance_{self.layout}.{self.name}"


@dataclass(frozen=True)
class MaintenanceRun:
    """The clients of the part maintenance, the prefix that it lists and the table that no step may touch."""

    bucket: str
    catalog: "Catalog"
    client: "BaseClient"
    listed_prefix: str
    neighbour: MaintenanceTable


@dataclass(frozen=True)
class TableState:
    """The keys to which a table refers and the ids of its snapshots, none for a table that is gone."""

    keys: frozenset[str] = frozenset()
    snapshots: frozenset[int] = frozenset()


@dataclass(frozen=True)
class MaintenanceStep:
    """One maintenance action on a table.

    ``kind`` tells which proof the action needs besides the keys. ``due`` has the keys that the action must remove.
    With ``lost_is_due`` these are the keys to which the table no longer refers after the action.
    """

    case: str
    kind: Literal["rewrite", "expire", "orphans", "drop"]
    table: MaintenanceTable
    run: Callable[[], object]
    expect_removed: bool
    due: frozenset[str] = frozenset()
    lost_is_due: bool = False


def create_maintained(
    catalog: "Catalog", bucket: str, layout: "Layout", name: Literal["by_trino", "by_pyiceberg", "neighbour"]
) -> MaintenanceTable:
    """Create a table and fill it with Trino, one row per INSERT. Tables under maintenance also get an UPDATE and a DELETE."""
    identifier = f"maintenance_{layout}.{name}"
    created = catalog.create_table(
        identifier, schema=TABLE_SCHEMA, properties={"format-version": "2", **table_properties(layout)}
    )
    names = {
        row_id: f"row-{row_id}"
        for row_id in range(1, 1 + (NEIGHBOUR_INSERTS if name == "neighbour" else MAINTAINED_INSERTS))
    }
    for row_id, text in names.items():
        trino_query(f"INSERT INTO iceberg.{identifier} VALUES {sql_values([(row_id, name, text, row_id)])}")  # noqa: S608 - only constants of the spike
    if name != "neighbour":
        names[1] = "updated"
        trino_query(f"UPDATE iceberg.{identifier} SET name = '{names[1]}' WHERE id = 1")  # noqa: S608 - only constants of the spike
        del names[2]
        trino_query(f"DELETE FROM iceberg.{identifier} WHERE id = 2")  # noqa: S608 - only constants of the spike
    expected = (len(names), sum(len(text) for text in names.values()))
    delete_files = frozenset(delete_file_keys(catalog.load_table(identifier), bucket))
    return MaintenanceTable(layout, name, key_of(created.location(), bucket), expected, delete_files)


def check_rows(table: MaintenanceTable) -> str | None:
    """Return why Trino does not read the expected rows, or None.

    The scan of a column reads the data files. ``count(*)`` in Trino reads only the metadata.
    """
    ((count,),) = trino_query(f"SELECT count(*) FROM iceberg.{table.identifier}")  # noqa: S608 - only constants of the spike
    ((scanned,),) = trino_query(f"SELECT sum(length(name)) FROM iceberg.{table.identifier}")  # noqa: S608 - only constants of the spike
    return control_error(table.name, (count, scanned), table.expected)


def read_state(run: MaintenanceRun, table: MaintenanceTable) -> TableState:
    """Load a table and return its state. This reads every manifest."""
    loaded = run.catalog.load_table(table.identifier)
    snapshots = frozenset(snapshot.snapshot_id for snapshot in loaded.metadata.snapshots)
    return TableState(frozenset(referenced_keys(loaded, run.bucket)), snapshots)


def action_error(run: MaintenanceRun, step: MaintenanceStep, old: TableState, new: TableState) -> str | None:
    """Return why the catalog or the metadata shows that the action is not complete, or None."""
    table = step.table
    if step.kind == "drop":
        return drop_error(table.name, exists=run.catalog.table_exists(table.identifier))
    if step.kind == "expire":
        return expire_error(table.name, new.snapshots)
    if step.kind == "rewrite":
        return rewrite_error(table.name, old.snapshots, new.snapshots)
    return None


def measure_step(run: MaintenanceRun, step: MaintenanceStep) -> frozenset[str] | None:
    """Run one maintenance action between two listings and log its result and the kinds of the objects.

    An error of the action or of a check does not break off the layout.

    Returns:
        The keys to which the table no longer refers after the action. None when a read of the references failed, and
        for a dropped table.
    """

    def listing() -> frozenset[str]:
        return frozenset(list_keys(run.client, run.bucket, run.listed_prefix))

    errors: list[str] = []
    old: TableState | None = None
    new: TableState | None = None
    neighbour = TableState()
    dropped = step.kind == "drop"
    if not dropped:
        try:
            old = read_state(run, step.table)
        except Exception as err:  # noqa: BLE001 - an earlier action can have removed a manifest
            errors.append(describe(err))
    before = listing()
    try:
        step.run()
    except Exception as err:  # noqa: BLE001 - a failed action is a measurement
        errors.append(describe(err))
    after = listing()
    found = [overreach_error(before - after, step.table.prefix)]
    try:
        if not dropped:
            new = read_state(run, step.table)
        found.append(action_error(run, step, old or TableState(), new or TableState()))
        neighbour = read_state(run, run.neighbour)
        found.extend(check_rows(table) for table in ((run.neighbour,) if dropped else (step.table, run.neighbour)))
    except Exception as err:  # noqa: BLE001 - a table that is no longer readable is a measurement
        errors.append(describe(err))
    errors.extend(short(error) for error in found if error is not None)
    lost = lost_keys(None if old is None else old.keys, None if new is None else new.keys)
    due = (lost or frozenset()) if step.lost_is_due else step.due
    own = frozenset() if new is None else new.keys
    keys = StepKeys(before, after, due, own, neighbour.keys, step.table.delete_files)
    evidence = step_evidence(keys, "; ".join(errors) or None)
    emit(maintenance_result(step.case, evidence, expect_removed=step.expect_removed))
    logger.info("%s", objects_line(step.case, keys, step.table.prefix))
    return lost


def watch_directory(run: MaintenanceRun, case: str, table: MaintenanceTable, limit: float) -> None:
    """List the directory of a table until it is empty or the limit in seconds has passed, and log the time."""
    start = time.monotonic()
    while True:
        left = len(list_keys(run.client, run.bucket, f"{table.prefix}/"))
        waited = time.monotonic() - start
        if left == 0 or waited >= limit:
            break
        time.sleep(WATCH_INTERVAL)
    logger.info("WATCH %s waited=%.1f s left=%d", case, waited, left)


def execute_in_trino(table: MaintenanceTable, command: str) -> None:
    """Run a table procedure of Trino."""
    trino_query(f"ALTER TABLE iceberg.{table.identifier} EXECUTE {command}")


def execute_without_retention(table: MaintenanceTable, command: str) -> None:
    """Wait until every object is older than the clock differences, then run a table procedure with 0 s of retention."""
    time.sleep(RETENTION_PAUSE)
    execute_in_trino(table, f"{command}(retention_threshold => '0s')")


def expire_with_pyiceberg(run: MaintenanceRun, table: MaintenanceTable) -> None:
    """Wait as for Trino, then expire every snapshot except the current one with PyIceberg."""
    time.sleep(RETENTION_PAUSE)
    loaded = run.catalog.load_table(table.identifier)
    loaded.maintenance.expire_snapshots().older_than(datetime.now(UTC)).commit()


def plant_orphans(run: MaintenanceRun, table: MaintenanceTable) -> frozenset[str]:
    """Put two objects in the table directory that no metadata refers to and return their keys."""
    keys = orphan_keys(table.prefix)
    for key in keys:
        run.client.put_object(Bucket=run.bucket, Key=key, Body=b"orphan")
    return frozenset(keys)


def drop_step(run: MaintenanceRun, table: MaintenanceTable, *, purge: bool) -> MaintenanceStep:
    """Return the step that drops a table through the catalog and watches its directory.

    With a purge, every object that is in the table directory now must go.
    """
    case = f"{table.layout} lakekeeper {'purge_table' if purge else 'drop_table'}"

    def drop() -> None:
        if purge:
            run.catalog.purge_table(table.identifier)
        else:
            run.catalog.drop_table(table.identifier)
        watch_directory(run, case, table, PURGE_TIMEOUT if purge else DROP_WATCH)

    due = frozenset(list_keys(run.client, run.bucket, f"{table.prefix}/")) if purge else frozenset()
    return MaintenanceStep(case, "drop", table, drop, expect_removed=purge, due=due)


def maintain_layout(target: "S3Target", catalog: "Catalog", layout: "Layout", run_id: str) -> None:
    """Make the three tables of a layout and run every maintenance action on them.

    Raises:
        RuntimeError: Trino does not read the expected rows before the first action.
    """
    catalog.create_namespace(f"maintenance_{layout}")
    by_trino = create_maintained(catalog, target.bucket, layout, "by_trino")
    by_pyiceberg = create_maintained(catalog, target.bucket, layout, "by_pyiceberg")
    neighbour = create_maintained(catalog, target.bucket, layout, "neighbour")
    for table in (by_trino, by_pyiceberg, neighbour):
        error = check_rows(table)
        if error is not None:
            raise RuntimeError(error)
    run = MaintenanceRun(target.bucket, catalog, s3_client(target, owner_key()), f"w/{run_id}/", neighbour)

    measure_step(
        run,
        MaintenanceStep(
            f"{layout} trino rewrite_data_files",
            "rewrite",
            by_trino,
            lambda: execute_in_trino(by_trino, "optimize"),
            expect_removed=False,
        ),
    )
    measure_step(
        run,
        MaintenanceStep(
            f"{layout} trino rewrite_manifests",
            "rewrite",
            by_trino,
            lambda: execute_in_trino(by_trino, "optimize_manifests"),
            expect_removed=False,
        ),
    )
    measure_step(
        run,
        MaintenanceStep(
            f"{layout} trino expire_snapshots",
            "expire",
            by_trino,
            lambda: execute_without_retention(by_trino, "expire_snapshots"),
            expect_removed=True,
            lost_is_due=True,
        ),
    )
    orphans = plant_orphans(run, by_trino)
    case = f"{layout} trino remove_orphan_files"
    measure_step(
        run,
        MaintenanceStep(
            case,
            "orphans",
            by_trino,
            lambda: execute_without_retention(by_trino, "remove_orphan_files"),
            expect_removed=True,
            due=orphans,
        ),
    )
    left = list_keys(run.client, run.bucket, f"{by_trino.prefix}/")
    logger.info("%s", orphans_line(case, orphans, left, by_trino.prefix))
    lost = measure_step(
        run,
        MaintenanceStep(
            f"{layout} pyiceberg expire_snapshots",
            "expire",
            by_pyiceberg,
            lambda: expire_with_pyiceberg(run, by_pyiceberg),
            expect_removed=False,
        ),
    )
    case = f"{layout} trino remove_orphan_files after pyiceberg"
    if lost is None:
        logger.info("NOT RUN %s: the files that the expire left behind are unknown", case)
    else:
        measure_step(
            run,
            MaintenanceStep(
                case,
                "orphans",
                by_pyiceberg,
                lambda: execute_without_retention(by_pyiceberg, "remove_orphan_files"),
                expect_removed=True,
                due=lost,
            ),
        )
    measure_step(run, drop_step(run, by_trino, purge=True))
    measure_step(run, drop_step(run, by_pyiceberg, purge=False))


def part_maintenance(run_id: str) -> int:
    """Run every maintenance action on the tables of each layout, with a listing before and after.

    An error outside the actions, such as a failed INSERT, ends only that layout.

    Returns:
        1 when such an error ended a layout, else 0. A measured failure is a result and gives 0.
    """
    target = spike_target()
    create_warehouse(target, owner_key(), run_id)
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    broken = 0
    for layout in LAYOUTS:
        try:
            maintain_layout(target, catalog, layout, run_id)
        except Exception as err:  # noqa: BLE001 - the other layout must still run
            broken += 1
            logger.info("NOT RUN %s, rest of the layout: %s", layout, describe(err))
    return 1 if broken else 0


# ─── Part race ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RaceRun:
    """A table that one Flink job writes, and the clients that watch the table."""

    case: str
    bucket: str
    catalog: "Catalog"
    client: "BaseClient"
    identifier: str
    prefix: str
    job_id: str


def race_listing(run: RaceRun) -> frozenset[str]:
    """Return the keys under the table."""
    return frozenset(list_keys(run.client, run.bucket, f"{run.prefix}/"))


def race_state(run: RaceRun) -> TableState:
    """Load the table and return its state. A manifest that is gone does not raise, but its key is in the state."""
    loaded = run.catalog.load_table(run.identifier)
    snapshots = frozenset(snapshot.snapshot_id for snapshot in loaded.metadata.snapshots)
    return TableState(frozenset(referenced_keys(loaded, run.bucket, skip_missing=True)), snapshots)


def wait_uncommitted(run: RaceRun) -> TableView | None:
    """Wait until the table has a snapshot and enough data files that are not committed.

    Returns:
        The table at that moment, or None when the job ends or the time limit passes first.
    """
    deadline = time.monotonic() + UNCOMMITTED_TIMEOUT
    while time.monotonic() < deadline and job_state(run.job_id) not in JOB_END:
        # The listing comes first, because a file that is committed between the two is then not taken for uncommitted.
        listed = race_listing(run)
        state = race_state(run)
        view = TableView(listed, state.keys)
        if state.snapshots and len(uncommitted_files(view)) >= MIN_UNCOMMITTED:
            return view
        time.sleep(RACE_INTERVAL)
    return None


def watch_commits(run: RaceRun, known: frozenset[int]) -> str | None:
    """Wait for new snapshots of the job, or for its end, and log after each commit how many references are broken.

    Args:
        run: The table and its job.
        known: The ids of the snapshots that are not new.

    Returns:
        Why the wait ended too early, or None. The end of the job is no reason here.
    """
    deadline = time.monotonic() + COMMIT_TIMEOUT
    seen = 0
    while seen < NEW_SNAPSHOTS:
        job = job_state(run.job_id)
        state = race_state(run)
        new = len(state.snapshots - known)
        if new > seen:
            seen = new
            logger.info(
                "COMMIT %s new_snapshots=%d dangling=%d job=%s", run.case, new, len(state.keys - race_listing(run)), job
            )
        elif job in JOB_END:
            return None
        elif time.monotonic() > deadline:
            return f"{seen} of {NEW_SNAPSHOTS} new snapshots after {COMMIT_TIMEOUT} s"
        time.sleep(RACE_INTERVAL)
    return None


def clean_during_writes(run: RaceRun, retention: str, before: TableView) -> tuple[TableView, list[str]]:
    """Remove the orphan files with Trino while the job writes, and wait for the next commits of the job.

    Args:
        run: The table and its job.
        retention: The minimum age of a file that Trino removes.
        before: The table before the cleanup.

    Returns:
        The table right after the cleanup, and the redacted errors of the cleanup and of the wait.
    """
    errors: list[str] = []
    try:
        trino_query(
            f"ALTER TABLE iceberg.{run.identifier} EXECUTE remove_orphan_files(retention_threshold => '{retention}')"
        )
    except Exception as err:  # noqa: BLE001 - a failed cleanup is a measurement and can have removed files
        errors.append(f"cleanup: {describe(err)}")
    listed = race_listing(run)
    state = race_state(run)
    after = TableView(listed, state.keys)
    # The listing for the log comes after the state, so a file that the job commits in between is not shown as missing.
    log_objects(f"{run.case} at the cleanup", run, before.listed, TableView(race_listing(run), state.keys))
    try:
        early = watch_commits(run, state.snapshots)
    except Exception as err:  # noqa: BLE001 - the end state still tells what is broken
        early = describe(err)
    if early is not None:
        errors.append(f"wait: {early}")
    return after, errors


def log_objects(case: str, run: RaceRun, before: frozenset[str], after: TableView) -> None:
    """Log the number of objects per kind that came and went, and the broken references."""
    nothing: frozenset[str] = frozenset()
    keys = StepKeys(before, after.listed, due=nothing, own=after.referenced, neighbour=nothing, delete_files=nothing)
    logger.info("%s", objects_line(case, keys, run.prefix))


def scan_error(run: RaceRun) -> str | None:
    """Scan the whole table with Trino and return why it does not give the rows that the metadata counts, or None."""
    try:
        snapshot = run.catalog.load_table(run.identifier).current_snapshot()
        rows = int(snapshot.summary["total-records"])
        (found,) = trino_query(f"SELECT count(*), sum(length(payload)) FROM iceberg.{run.identifier}")  # noqa: S608 - only constants of the spike
    except Exception as err:  # noqa: BLE001 - a table that is no longer readable is a measurement
        return describe(err)
    return control_error("scan", (found[0], found[1]), (rows, rows * RACE_TEXT_LENGTH))


def job_errors(job_id: str, state: str) -> list[str]:
    """Return the redacted reason why a job ended before the spike cancelled it, or nothing for a cancelled job."""
    if state == JOB_CANCELED:
        return []
    try:
        reason = short(job_failure(job_id))
    except Exception as err:  # noqa: BLE001 - the state of the job is already known
        reason = describe(err)
    return [f"job {state}: {reason}"]


def start_endless_job(target: "S3Target", identifier: str) -> str:
    """Start a Flink job that writes generated rows to a table until it is cancelled.

    Returns:
        The job id.
    """
    session = flink_session(target)
    session.execute(f"SET 'execution.checkpointing.interval' = '{RACE_CHECKPOINT_INTERVAL}'")
    session.execute(f"""
        CREATE TEMPORARY TABLE generated (id BIGINT, payload STRING) WITH (
            'connector' = 'datagen',
            'rows-per-second' = '{RACE_ROWS_PER_SECOND}',
            'fields.payload.length' = '{RACE_TEXT_LENGTH}'
        )""")
    return session.execute(f"INSERT INTO lake.{identifier} SELECT id, payload FROM generated")  # noqa: S608 - only constants of the spike


def race_retention(target: "S3Target", catalog: "Catalog", retention: str) -> None:
    """Remove the orphan files of a new table with one retention while Flink writes to it, and log the result."""
    identifier = f"race.retention_{retention}"
    created = catalog.create_table(
        identifier,
        schema=CHECKSUM_SCHEMA,
        properties={"format-version": "2", **table_properties("default"), **RACE_PROPERTIES},
    )
    run = RaceRun(
        case=f"remove_orphan_files retention={retention}",
        bucket=target.bucket,
        catalog=catalog,
        client=s3_client(target, owner_key()),
        identifier=identifier,
        prefix=key_of(created.location(), target.bucket),
        job_id=start_endless_job(target, identifier),
    )
    try:
        before = wait_uncommitted(run)
        after, errors = (None, []) if before is None else clean_during_writes(run, retention, before)
    finally:
        job = stop_job(run.job_id)
    errors.extend(job_errors(run.job_id, job))
    if before is None or after is None:
        emit(Result("race", run.case, "faalt", "; ".join([NO_UNCOMMITTED, *errors])))
        return
    end = TableView(referenced=race_state(run).keys, listed=race_listing(run))
    log_objects(f"{run.case} at the end", run, after.listed, end)
    emit(race_result(run.case, race_files(before, after, end), RaceEnd(job, scan_error(run), tuple(errors))))


def part_race(run_id: str) -> int:
    """Remove orphan files with each retention while a Flink job has files that it did not commit yet.

    An error outside the cleanup, such as a job that does not start, ends only that retention.

    Returns:
        1 when such an error ended a retention, else 0. A measured failure is a result and gives 0.
    """
    target = spike_target()
    create_warehouse(target, owner_key(), run_id)
    catalog = pyiceberg_catalog(target, owner_key(), "pyarrow")
    catalog.create_namespace("race")
    broken = 0
    for retention in RACE_RETENTIONS:
        try:
            race_retention(target, catalog, retention)
        except Exception as err:  # noqa: BLE001 - the other retention must still run
            broken += 1
            logger.info("NOT RUN retention=%s: %s", retention, describe(err))
    return 1 if broken else 0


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
    "checksums": part_checksums,
    "maintenance": part_maintenance,
    "race": part_race,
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
        "VERSIONS duckdb %s (%s), pyiceberg %s, pyarrow %s, s3fs %s, aiobotocore %s, botocore %s, boto3 %s, trino %s, flink %s, mode %s, run %s",
        duckdb.__version__,
        duckdb_extensions(),
        version("pyiceberg"),
        version("pyarrow"),
        version("s3fs"),
        version("aiobotocore"),
        version("botocore"),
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
