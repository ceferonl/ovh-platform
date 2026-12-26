# SPDX-License-Identifier: MPL-2.0
"""Delta Lake spike (#248): DuckDB, delta-rs, Polars and dlt on S3 without STS.

Runs every operation against one storage target and logs one JSON line per result.
Usage: ``python spike.py local`` (local S3 store), ``python spike.py ovh`` (OVHcloud bucket)
or ``python spike.py clean-ovh`` (removes the ``delta-spike/`` prefix from the OVHcloud bucket).
"""

import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import boto3
import botocore.exceptions
import deltalake
import dlt
import duckdb
import polars as pl
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake

logger = logging.getLogger(__name__)

PREFIX = "delta-spike"
ERROR_LENGTH = 400
PARALLEL_WRITERS = 6
SEED_ROWS = "(1, 'HHS-ICT', 'Ada', 10), (2, 'HHS-ICT', 'Bas', 11), (3, 'HHS-FIN', 'Cor', 9), (4, 'HHS-HRM', 'Dee', 12)"
MERGE_ROWS = "(3, 'HHS-FIN', 'Cor', 10), (5, 'HHS-HRM', 'Eef', 8)"
SEED = [
    {"person_id": 1, "org": "HHS-ICT", "name": "Ada", "scale": 10},
    {"person_id": 2, "org": "HHS-ICT", "name": "Bas", "scale": 11},
    {"person_id": 3, "org": "HHS-FIN", "name": "Cor", "scale": 9},
    {"person_id": 4, "org": "HHS-HRM", "name": "Dee", "scale": 12},
]
MERGE = [
    {"person_id": 3, "org": "HHS-FIN", "name": "Cor", "scale": 10},
    {"person_id": 5, "org": "HHS-HRM", "name": "Eef", "scale": 8},
]
SCHEMA = pa.schema([("person_id", pa.int64()), ("org", pa.string()), ("name", pa.string()), ("scale", pa.int32())])
# After the merge and the delete of person 2: persons 1, 3, 4 and 5.
EXPECTED = (4, 10 + 10 + 12 + 8)

Status = Literal["werkt", "werkt met omweg", "faalt", "info"]


@dataclass(frozen=True)
class Target:
    """S3 location and keys of one storage target."""

    name: str
    bucket: str
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str


@dataclass(frozen=True)
class Result:
    """Outcome of one check against one target."""

    target: str
    table: str
    operation: str
    status: Status
    detail: str


def read_target(name: str) -> Target:
    """Read the storage target from the environment.

    Raises:
        ValueError: If the name is unknown.
    """
    if name == "local":
        return Target(
            name="local",
            bucket="spike",
            endpoint="http://silo:9000",
            region="local-01",
            access_key_id=os.environ["ICEBERG_SPIKE_LOCAL_S3_ACCESS_KEY_ID"],
            secret_access_key=os.environ["ICEBERG_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY"],
        )
    if name == "ovh":
        return Target(
            name="ovh",
            bucket=os.environ["ICEBERG_SPIKE_S3_BUCKET"],
            endpoint=os.environ["ICEBERG_SPIKE_S3_ENDPOINT"],
            region=os.environ["ICEBERG_SPIKE_S3_REGION"],
            access_key_id=os.environ["ICEBERG_SPIKE_S3_ACCESS_KEY_ID"],
            secret_access_key=os.environ["ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY"],
        )
    msg = f"Unknown target {name!r}, expected 'local' or 'ovh'"
    raise ValueError(msg)


def short(text: object) -> str:
    """Return the text on one line, cut to the error length."""
    return " ".join(str(text).split())[:ERROR_LENGTH]


def failure(err: BaseException) -> str:
    """Return the type and the short message of an error."""
    return short(f"{type(err).__name__}: {err}")


def storage_options(target: Target, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return the object_store options for delta-rs and Polars."""
    options = {
        "AWS_ACCESS_KEY_ID": target.access_key_id,
        "AWS_SECRET_ACCESS_KEY": target.secret_access_key,
        "AWS_REGION": target.region,
        "AWS_ENDPOINT_URL": target.endpoint,
    }
    if target.endpoint.startswith("http://"):
        options["AWS_ALLOW_HTTP"] = "true"
    return options | (extra or {})


def s3_client(target: Target) -> "boto3.client":
    """Return a boto3 S3 client for the target."""
    return boto3.client(
        "s3",
        endpoint_url=target.endpoint,
        region_name=target.region,
        aws_access_key_id=target.access_key_id,
        aws_secret_access_key=target.secret_access_key,
    )


def duckdb_connection(target: Target, url_style: str = "path") -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with the delta extension and an S3 secret for the target."""
    con = duckdb.connect()
    con.execute("INSTALL delta; LOAD delta; INSTALL httpfs; LOAD httpfs;")
    endpoint = target.endpoint.split("://", 1)[1]
    con.execute(
        "CREATE SECRET spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?)",
        [
            target.access_key_id,
            target.secret_access_key,
            target.region,
            endpoint,
            url_style,
            target.endpoint.startswith("https://"),
        ],
    )
    return con


class Recorder:
    """Collects the results of one target and logs each one."""

    def __init__(self, target: Target) -> None:
        """Store the target name."""
        self.target = target.name
        self.results: list[Result] = []

    def add(self, table: str, operation: str, status: Status, detail: str = "") -> None:
        """Record and log one result."""
        result = Result(self.target, table, operation, status, detail)
        self.results.append(result)
        logger.info("RESULT %s", json.dumps(asdict(result), ensure_ascii=False))

    def attempt(self, table: str, operation: str, action: Callable[[], object], ok: Status = "werkt") -> bool:
        """Run the action, record werkt or faalt, and return whether it worked."""
        try:
            outcome = action()
        except Exception as err:  # noqa: BLE001 - the spike records every failure
            self.add(table, operation, "faalt", failure(err))
            return False
        self.add(table, operation, ok, "" if outcome is None else short(outcome))
        return True


def count_and_sum(arrow: pa.Table) -> tuple[int, int]:
    """Return the row count and the sum of the scale column."""
    return arrow.num_rows, sum(arrow.column("scale").to_pylist())


def check_state(rec: Recorder, table: str, operation: str, reader: Callable[[], tuple[int, int]]) -> None:
    """Read the table and record whether the read gives the expected end state."""
    try:
        actual = tuple(reader())
    except Exception as err:  # noqa: BLE001 - the spike records every failure
        rec.add(table, operation, "faalt", failure(err))
        return
    status: Status = "werkt" if actual == EXPECTED else "faalt"
    rec.add(table, operation, status, f"count, sum = {actual}, verwacht {EXPECTED}")


def duckdb_first(rec: Recorder, target: Target, uri: str) -> None:
    """Run CREATE, INSERT, MERGE INTO and DELETE in DuckDB, with delta-rs where DuckDB fails."""
    table = "person (DuckDB eerst)"
    con = duckdb_connection(target)
    con.execute(f"ATTACH '{uri}' AS person (TYPE delta)")
    create = (
        "CREATE TABLE person.person (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER) PARTITIONED BY (org)"
    )
    if not rec.attempt(table, "create table (partitioned), DuckDB", lambda: con.execute(create) and None):
        return
    rec.attempt(
        table,
        "partitiekolommen volgens delta-rs",
        lambda: DeltaTable(uri, storage_options=storage_options(target)).metadata().partition_columns,
        ok="info",
    )
    if not rec.attempt(table, "insert, DuckDB", lambda: con.execute(f"INSERT INTO person VALUES {SEED_ROWS}") and None):  # noqa: S608 - fixed spike values
        return
    merge = (
        f"MERGE INTO person AS t USING (VALUES {MERGE_ROWS}) AS s(person_id, org, name, scale) "
        "ON t.person_id = s.person_id "
        "WHEN MATCHED THEN UPDATE SET scale = s.scale "
        "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
    )
    if not rec.attempt(table, "merge into, DuckDB", lambda: con.execute(merge) and None):
        rec.attempt(table, "merge, delta-rs", lambda: merge_with_delta_rs(target, uri), ok="werkt met omweg")
    if not rec.attempt(table, "delete, DuckDB", lambda: con.execute("DELETE FROM person WHERE person_id = 2") and None):
        rec.attempt(
            table,
            "delete, delta-rs",
            lambda: DeltaTable(uri, storage_options=storage_options(target)).delete("person_id = 2")[
                "num_deleted_rows"
            ],
            ok="werkt met omweg",
        )
    rec.attempt(
        table, "update, DuckDB", lambda: con.execute("UPDATE person SET scale = 10 WHERE person_id = 1") and None
    )


def merge_with_delta_rs(target: Target, uri: str) -> str:
    """Upsert the merge rows with delta-rs and return the merge metrics."""
    metrics = (
        DeltaTable(uri, storage_options=storage_options(target))
        .merge(
            source=pa.Table.from_pylist(MERGE, schema=SCHEMA),
            predicate="t.person_id = s.person_id",
            source_alias="s",
            target_alias="t",
        )
        .when_matched_update(updates={"scale": "s.scale"})
        .when_not_matched_insert_all()
        .execute()
    )
    return f"updated {metrics['num_target_rows_updated']}, inserted {metrics['num_target_rows_inserted']}"


def delta_rs_only(rec: Recorder, target: Target, uri: str) -> None:
    """Run CREATE, INSERT, MERGE and DELETE with delta-rs alone."""
    table = "person_rs (alleen delta-rs)"
    options = storage_options(target)
    seed = pa.Table.from_pylist(SEED, schema=SCHEMA)
    create = lambda: write_deltalake(uri, seed.slice(0, 0), partition_by=["org"], storage_options=options)  # noqa: E731
    if not rec.attempt(table, "create table (partitioned), delta-rs", create):
        return
    rec.attempt(table, "insert, delta-rs", lambda: write_deltalake(uri, seed, mode="append", storage_options=options))
    rec.attempt(table, "merge, delta-rs", lambda: merge_with_delta_rs(target, uri))
    rec.attempt(
        table,
        "delete, delta-rs",
        lambda: DeltaTable(uri, storage_options=options).delete("person_id = 2")["num_deleted_rows"],
    )


def delta_classic(rec: Recorder, target: Target, uri: str) -> None:
    """Try MERGE INTO and DELETE through the community extension delta_classic."""
    table = "person_classic (delta_classic)"
    con = duckdb_connection(target)
    steps = (
        ("install delta_classic", "INSTALL delta_classic FROM community; LOAD delta_classic;"),
        ("attach, delta_classic", f"ATTACH '{uri}' AS lake (TYPE delta_classic, READ_ONLY false)"),
        ("create schema, delta_classic", "CREATE SCHEMA lake.spike"),
        (
            "create table, delta_classic",
            "CREATE TABLE lake.spike.person (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER)",
        ),
        ("insert, delta_classic", f"INSERT INTO lake.spike.person VALUES {SEED_ROWS}"),  # noqa: S608 - fixed spike values
        ("delete, delta_classic", "DELETE FROM lake.spike.person WHERE person_id = 2"),
    )
    for operation, sql in steps:
        if not rec.attempt(table, operation, lambda sql=sql: con.execute(sql) and None):
            return


def read_engines(rec: Recorder, target: Target, uri: str, table: str) -> None:
    """Read the end state with delta-rs, DuckDB and Polars."""
    options = storage_options(target)
    rec.attempt(table, "versie volgens delta-rs", lambda: DeltaTable(uri, storage_options=options).version(), ok="info")
    con = duckdb_connection(target)
    check_state(
        rec,
        table,
        "lezen, DuckDB delta_scan",
        lambda: con.execute(f"SELECT count(*), sum(scale) FROM delta_scan('{uri}')").fetchone(),  # noqa: S608 - fixed spike values
    )
    check_state(
        rec,
        table,
        "lezen, Polars scan_delta",
        lambda: pl.scan_delta(uri, storage_options=options).select(pl.len(), pl.col("scale").sum()).collect().row(0),
    )
    vhost = duckdb_connection(target, url_style="vhost")
    rec.attempt(
        table,
        "lezen, DuckDB delta_scan met URL_STYLE vhost",
        lambda: vhost.execute(f"SELECT count(*) FROM delta_scan('{uri}')").fetchone(),  # noqa: S608 - fixed spike values
    )


def dlt_round(rec: Recorder, target: Target, base: str) -> None:
    """Load the person rows with dlt as a Delta table and read them with dlt, DuckDB and Polars."""
    table = "person (dlt)"
    destination = dlt.destinations.filesystem(
        bucket_url=base,
        credentials={
            "aws_access_key_id": target.access_key_id,
            "aws_secret_access_key": target.secret_access_key,
            "region_name": target.region,
            "endpoint_url": target.endpoint,
        },
    )
    pipeline = dlt.pipeline(
        pipeline_name=f"delta_spike_{target.name}",
        pipelines_dir=str(Path("/tmp/dlt-pipelines")),  # noqa: S108 - throwaway runner container
        destination=destination,
        dataset_name="dlt",
    )

    def resource(rows: list[dict[str, object]]) -> object:
        return dlt.resource(
            rows,
            name="person",
            table_format="delta",
            primary_key="person_id",
            write_disposition={"disposition": "merge", "strategy": "upsert"},
            columns={"deleted": {"hard_delete": True, "data_type": "bool"}},
        )

    loads = (
        ("insert, dlt", [row | {"deleted": False} for row in SEED]),
        ("merge (upsert), dlt", [row | {"deleted": False} for row in MERGE]),
        ("delete (hard_delete), dlt", [SEED[1] | {"deleted": True}]),
    )
    for operation, rows in loads:
        if not rec.attempt(table, operation, lambda rows=rows: pipeline.run(resource(rows)) and None):
            return
    check_state(rec, table, "lezen, dlt dataset", lambda: count_and_sum(pipeline.dataset().table("person").arrow()))
    read_engines(rec, target, f"{base}/dlt/person", table)


def uniform(rec: Recorder, target: Target, base: str) -> None:
    """Try to create a table with the UniForm properties for Iceberg in delta-rs."""
    table = "person_uniform (delta-rs)"
    seed = pa.Table.from_pylist(SEED, schema=SCHEMA)
    properties = (
        ("delta.enableIcebergCompatV2", {"delta.enableIcebergCompatV2": "true", "delta.columnMapping.mode": "name"}),
        ("delta.universalFormat.enabledFormats", {"delta.universalFormat.enabledFormats": "iceberg"}),
    )
    for index, (name, configuration) in enumerate(properties):
        rec.attempt(
            table,
            f"create table met {name}",
            lambda index=index, configuration=configuration: write_deltalake(
                f"{base}/uniform_{index}", seed, configuration=configuration, storage_options=storage_options(target)
            ),
        )


def raw_conditional_put(rec: Recorder, target: Target, key: str) -> None:
    """Probe If-None-Match and If-Match on a plain S3 PUT."""
    table = "s3 (boto3)"
    s3 = s3_client(target)

    def put(**conditions: str) -> str:
        return s3.put_object(Bucket=target.bucket, Key=key, Body=b"spike", **conditions)["ETag"]

    def expect_412(**conditions: str) -> str:
        try:
            put(**conditions)
        except botocore.exceptions.ClientError as err:
            status = err.response["ResponseMetadata"]["HTTPStatusCode"]
            if status == 412:  # noqa: PLR2004 - HTTP Precondition Failed
                return f"HTTP 412 {err.response['Error'].get('Code')}"
            raise
        msg = "PUT succeeded, the store ignored the condition"
        raise RuntimeError(msg)

    etag = put(IfNoneMatch="*")
    rec.add(table, "PUT If-None-Match: * op nieuwe key", "werkt", "HTTP 200")
    rec.attempt(table, "PUT If-None-Match: * op bestaande key geeft 412", lambda: expect_412(IfNoneMatch="*"))
    rec.attempt(table, "PUT If-Match: verkeerde ETag geeft 412", lambda: expect_412(IfMatch='"0"'))
    rec.attempt(table, "PUT If-Match: juiste ETag", lambda: put(IfMatch=etag) and "HTTP 200")
    s3.delete_object(Bucket=target.bucket, Key=key)


def stale_writer(rec: Recorder, target: Target, uri: str) -> None:
    """Let two delta-rs writers delete the same row from the same version."""
    table = "concurrent_stale (delta-rs)"
    options = storage_options(target)
    write_deltalake(uri, pa.Table.from_pylist(SEED, schema=SCHEMA), storage_options=options)
    first = DeltaTable(uri, storage_options=options)
    second = DeltaTable(uri, storage_options=options)
    rec.attempt(table, "schrijver A: delete person 1 op versie 0", lambda: first.delete("person_id = 1") and None)
    rec.attempt(
        table, "schrijver B: delete person 1 op versie 0 (verouderd)", lambda: second.delete("person_id = 1") and None
    )
    history = [entry["operation"] for entry in DeltaTable(uri, storage_options=options).history()]
    rec.add(table, "commitlog na beide schrijvers", "info", f"history = {history}")


def parallel_appends(rec: Recorder, target: Target, uri: str, extra: dict[str, str] | None, label: str) -> None:
    """Start several delta-rs appends at the same moment and check that no commit is lost."""
    table = f"concurrent_append (delta-rs, {label})"
    options = storage_options(target, extra)
    if not rec.attempt(
        table,
        "create table",
        lambda: write_deltalake(uri, pa.Table.from_pylist(SEED[:1], schema=SCHEMA), storage_options=options),
    ):
        return
    barrier = threading.Barrier(PARALLEL_WRITERS)
    errors: list[str] = []

    def append(index: int) -> None:
        row = {"person_id": 100 + index, "org": "HHS-ICT", "name": f"W{index}", "scale": 1}
        barrier.wait()
        try:
            write_deltalake(uri, pa.Table.from_pylist([row], schema=SCHEMA), mode="append", storage_options=options)
        except Exception as err:  # noqa: BLE001 - the spike records every failure
            errors.append(failure(err))

    threads = [threading.Thread(target=append, args=(index,)) for index in range(PARALLEL_WRITERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    final = DeltaTable(uri, storage_options=options)
    rows = final.to_pyarrow_dataset().count_rows()
    detail = (
        f"versie {final.version()}, rijen {rows}, verwacht versie {PARALLEL_WRITERS} en rijen {PARALLEL_WRITERS + 1}"
    )
    if errors:
        detail += f", fouten: {errors[0]}"
    ok = not errors and rows == PARALLEL_WRITERS + 1 and final.version() == PARALLEL_WRITERS
    rec.add(table, f"{PARALLEL_WRITERS} gelijktijdige appends", "werkt" if ok else "faalt", detail)


def duckdb_concurrent_inserts(rec: Recorder, target: Target, uri: str) -> None:
    """Let two DuckDB connections insert into the same Delta version and commit after each other."""
    table = "concurrent_duckdb (DuckDB)"
    write_deltalake(uri, pa.Table.from_pylist(SEED[:1], schema=SCHEMA), storage_options=storage_options(target))
    first, second = duckdb_connection(target), duckdb_connection(target)
    for con in (first, second):
        con.execute(f"ATTACH '{uri}' AS t (TYPE delta)")
        con.execute("BEGIN")
    first.execute("INSERT INTO t VALUES (201, 'HHS-ICT', 'D1', 1)")
    second.execute("INSERT INTO t VALUES (202, 'HHS-ICT', 'D2', 1)")
    rec.attempt(table, "commit verbinding A", lambda: first.execute("COMMIT") and None)
    rec.attempt(table, "commit verbinding B op dezelfde versie", lambda: second.execute("COMMIT") and None)
    final = DeltaTable(uri, storage_options=storage_options(target))
    ids = sorted(final.to_pyarrow_dataset().to_table().column("person_id").to_pylist())
    rec.add(table, "stand na beide commits", "info", f"versie {final.version()}, person_id = {ids}")


def ensure_local_bucket(target: Target) -> None:
    """Create the bucket of the local target."""
    s3 = s3_client(target)
    try:
        s3.create_bucket(Bucket=target.bucket)
    except s3.exceptions.BucketAlreadyOwnedByYou:
        logger.info("bucket %s exists", target.bucket)


def clean(target: Target) -> int:
    """Delete every object under the spike prefix and return the count."""
    s3 = s3_client(target)
    deleted = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=target.bucket, Prefix=f"{PREFIX}/"):
        keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
        if keys:
            s3.delete_objects(Bucket=target.bucket, Delete={"Objects": keys})
            deleted += len(keys)
    return deleted


def main(argument: str) -> int:
    """Run every check against the target, or clean the OVHcloud prefix.

    Returns:
        0, also when a check fails: a failure is a spike result.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    if argument == "clean-ovh":
        logger.info("deleted %s objects under %s/", clean(read_target("ovh")), PREFIX)
        return 0
    target = read_target(argument)
    logger.info(
        "versions duckdb %s, deltalake %s, polars %s, dlt %s, pyarrow %s, boto3 %s",
        duckdb.__version__,
        deltalake.__version__,
        pl.__version__,
        dlt.__version__,
        pa.__version__,
        boto3.__version__,
    )
    if target.name == "local":
        ensure_local_bucket(target)
    extensions = duckdb_connection(target).execute(
        "SELECT extension_name, extension_version FROM duckdb_extensions() WHERE extension_name IN ('delta', 'httpfs')"
    )
    logger.info("duckdb extensions %s", extensions.fetchall())
    base = f"s3://{target.bucket}/{PREFIX}/{target.name}-{time.strftime('%Y%m%d-%H%M%S')}"
    logger.info("base %s", base)
    rec = Recorder(target)
    duckdb_first(rec, target, f"{base}/person")
    read_engines(rec, target, f"{base}/person", "person (DuckDB eerst)")
    delta_rs_only(rec, target, f"{base}/person_rs")
    read_engines(rec, target, f"{base}/person_rs", "person_rs (alleen delta-rs)")
    delta_classic(rec, target, f"{base}/classic")
    dlt_round(rec, target, base)
    uniform(rec, target, base)
    raw_conditional_put(rec, target, f"{base.split('/', 3)[3]}/probe")
    stale_writer(rec, target, f"{base}/concurrent_stale")
    parallel_appends(rec, target, f"{base}/concurrent_append", None, "standaard")
    parallel_appends(
        rec, target, f"{base}/concurrent_append_disabled", {"aws_conditional_put": "disabled"}, "conditional put uit"
    )
    duckdb_concurrent_inserts(rec, target, f"{base}/concurrent_duckdb")
    return 0


if __name__ == "__main__":
    code = main(sys.argv[1])
    sys.stdout.flush()
    # The Rust runtimes of delta-rs and DuckDB can hang at interpreter shutdown.
    os._exit(code)
