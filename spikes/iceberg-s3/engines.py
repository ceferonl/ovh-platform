# SPDX-License-Identifier: MPL-2.0
"""Drivers for Lakekeeper, PyIceberg, DuckDB, Trino and Flink of the Iceberg on S3 spike (#369)."""

import json
import time
import urllib.error
import urllib.request
from contextlib import closing, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import duckdb
import trino
from cases import key_of, root_cause
from pydantic import BaseModel, Field
from pyiceberg.catalog import load_catalog
from pyiceberg.manifest import ManifestContent
from trino.exceptions import TrinoQueryError

if TYPE_CHECKING:
    from pyiceberg.catalog import Catalog
    from pyiceberg.table import Table
    from s3 import S3Key, S3Target

LAKEKEEPER_URL = "http://lakekeeper:8181"
CATALOG_URL = f"{LAKEKEEPER_URL}/catalog"
LAKEKEEPER_PROJECT_ID = "00000000-0000-0000-0000-000000000000"
WAREHOUSE = "spike"
TRINO_HOST = "trino"
TRINO_PORT = 8080
JOBMANAGER_URL = "http://jobmanager:8081"
GATEWAY_URL = "http://sql-gateway:8083"
HTTP_TIMEOUT = 60
POLL_SECONDS = 0.5
SLOT_TIMEOUT = 120
OPERATION_TIMEOUT = 300
FLINK_PART_SIZE = 5_242_880
OPERATION_END = {"FINISHED", "ERROR", "CANCELED", "CLOSED", "TIMEOUT"}
JOB_END = {"FINISHED", "FAILED", "CANCELED"}
FILE_IO = {
    "pyarrow": "pyiceberg.io.pyarrow.PyArrowFileIO",
    "fsspec": "pyiceberg.io.fsspec.FsspecFileIO",
}


# ─── HTTP ─────────────────────────────────────────────────────────────────────


def call_json(method: Literal["GET", "POST", "PATCH"], url: str, body: dict[str, object] | None = None) -> str:
    """Send a request with an optional JSON body to a service of the spike network.

    Returns:
        The text of the response.

    Raises:
        RuntimeError: The service answers with an error. The message has the status and the error text, or the
            deepest cause when the text holds a Java stack trace. The message is not redacted.
    """
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        url,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            return response.read().decode()
    except urllib.error.HTTPError as err:
        msg = f"HTTP {err.code}: {root_cause(err.read().decode())}"
        raise RuntimeError(msg) from err


# ─── Lakekeeper ───────────────────────────────────────────────────────────────


def create_warehouse(target: "S3Target", key: "S3Key", run_id: str) -> None:
    """Bootstrap Lakekeeper and create the warehouse ``spike`` under the key prefix ``w/<run_id>``.

    Raises:
        RuntimeError: Lakekeeper refuses the bootstrap or the warehouse.
    """
    call_json("POST", f"{LAKEKEEPER_URL}/management/v1/bootstrap", {"accept-terms-of-use": True})
    body: dict[str, object] = {
        "warehouse-name": WAREHOUSE,
        "project-id": LAKEKEEPER_PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": target.bucket,
            "key-prefix": f"w/{run_id}",
            "endpoint": target.endpoint,
            "region": target.region,
            "path-style-access": True,
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": False,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": key.access_key_id,
            "aws-secret-access-key": key.secret_access_key,
        },
        "delete-profile": {"type": "hard"},
    }
    call_json("POST", f"{LAKEKEEPER_URL}/management/v1/warehouse", body)


# ─── PyIceberg ────────────────────────────────────────────────────────────────


def pyiceberg_catalog(target: "S3Target", key: "S3Key", file_io: Literal["pyarrow", "fsspec"]) -> "Catalog":
    """Return the catalog in PyIceberg, which reads and writes the files with the given key only."""
    return load_catalog(
        "lake",
        **{
            "type": "rest",
            "uri": CATALOG_URL,
            "warehouse": WAREHOUSE,
            "py-io-impl": FILE_IO[file_io],
            "s3.endpoint": target.endpoint,
            "s3.region": target.region,
            "s3.access-key-id": key.access_key_id,
            "s3.secret-access-key": key.secret_access_key,
            "s3.force-virtual-addressing": "false",
            # An empty header asks the catalog for no credentials.
            "header.X-Iceberg-Access-Delegation": "",
        },
    )


def referenced_keys(table: "Table", bucket: str, *, skip_missing: bool = False) -> set[str]:
    """Return the keys of all files that the loaded metadata of the table reaches.

    Args:
        table: The table. Load it again after a commit of another engine.
        bucket: The bucket of the table.
        skip_missing: Return the key of a manifest or manifest list that is gone without the files that it lists.

    Returns:
        The data and delete files, manifests and manifest lists of every snapshot, the statistics files, the
        current metadata file and the files of the metadata log.

    Raises:
        FileNotFoundError: A manifest or manifest list is gone, and ``skip_missing`` is not set.
    """
    skipped = (FileNotFoundError,) if skip_missing else ()
    metadata = table.metadata
    locations = {table.metadata_location}
    locations.update(entry.metadata_file for entry in metadata.metadata_log)
    locations.update(file.statistics_path for file in metadata.statistics)
    locations.update(file.statistics_path for file in metadata.partition_statistics)
    manifests = {}
    for snapshot in metadata.snapshots:
        locations.add(snapshot.manifest_list)
        with suppress(*skipped):
            manifests.update({manifest.manifest_path: manifest for manifest in snapshot.manifests(table.io)})
    locations.update(manifests)
    for manifest in manifests.values():
        with suppress(*skipped):
            locations.update(entry.data_file.file_path for entry in manifest.fetch_manifest_entry(table.io))
    return {key_of(location, bucket) for location in locations}


def delete_file_keys(table: "Table", bucket: str) -> set[str]:
    """Return the keys of the delete files in every snapshot of the loaded metadata.

    Args:
        table: The table. Load it again after a commit of another engine.
        bucket: The bucket of the table.
    """
    manifests = {
        manifest.manifest_path: manifest
        for snapshot in table.metadata.snapshots
        for manifest in snapshot.manifests(table.io)
        if manifest.content == ManifestContent.DELETES
    }
    return {
        key_of(entry.data_file.file_path, bucket)
        for manifest in manifests.values()
        for entry in manifest.fetch_manifest_entry(table.io)
    }


# ─── DuckDB ───────────────────────────────────────────────────────────────────


def duckdb_connection(target: "S3Target", key: "S3Key") -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with the catalog attached as ``lake`` and the given key as its only S3 secret."""
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs")
    con.execute(
        "CREATE SECRET spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'path', USE_SSL ?)",
        [
            key.access_key_id,
            key.secret_access_key,
            target.region,
            target.endpoint.split("://", 1)[1],
            target.endpoint.startswith("https://"),
        ],
    )
    con.execute(
        f"ATTACH '{WAREHOUSE}' AS lake (TYPE iceberg, ENDPOINT '{CATALOG_URL}', AUTHORIZATION_TYPE 'none', "
        "ACCESS_DELEGATION_MODE 'none')"
    )
    return con


# ─── Trino ────────────────────────────────────────────────────────────────────


def trino_cause(err: TrinoQueryError) -> str:
    """Return the type and message of the deepest cause of a Trino error, or an empty string without a cause."""
    cause = ""
    info = (err.failure_info or {}).get("cause")
    while info:
        cause = f"{info.get('type')}: {info.get('message')}"
        info = info.get("cause")
    return cause


def trino_query(sql: str) -> list[tuple[object, ...]]:
    """Run one statement in Trino, with ``iceberg`` as the default catalog, and wait until it ends.

    Returns:
        All rows of the result.

    Raises:
        RuntimeError: Trino reports an error. The message has the error name, the deepest cause and the message of
            Trino, in that order. It is not redacted.
    """
    with closing(trino.dbapi.connect(host=TRINO_HOST, port=TRINO_PORT, user="spike", catalog="iceberg")) as con:
        cursor = con.cursor()
        try:
            cursor.execute(sql)
            return [tuple(row) for row in cursor.fetchall()]
        except TrinoQueryError as err:
            # The cause comes before the message, because the log cuts long texts and the message can hold a long path.
            msg = "; ".join(part for part in (err.error_name, trino_cause(err), err.message) if part)
            raise RuntimeError(msg) from err


# ─── Flink ────────────────────────────────────────────────────────────────────


class ClusterOverview(BaseModel):
    """The part of ``GET /overview`` of the JobManager that the spike reads."""

    slots: int = Field(alias="slots-total")
    version: str = Field(alias="flink-version")


class JobStatus(BaseModel):
    """The part of ``GET /jobs/<id>`` of the JobManager that the spike reads."""

    state: str


class JobException(BaseModel):
    """One failure of a job."""

    stacktrace: str


class JobExceptionHistory(BaseModel):
    """The failures of a job, the last one first."""

    entries: list[JobException]


class JobExceptions(BaseModel):
    """The part of ``GET /jobs/<id>/exceptions`` of the JobManager that the spike reads."""

    history: JobExceptionHistory = Field(alias="exceptionHistory")


class SessionHandle(BaseModel):
    """The answer of the SQL Gateway to a new session."""

    handle: str = Field(alias="sessionHandle")


class OperationHandle(BaseModel):
    """The answer of the SQL Gateway to a statement."""

    handle: str = Field(alias="operationHandle")


class OperationStatus(BaseModel):
    """The status of an operation of the SQL Gateway."""

    status: str


class ResultRow(BaseModel):
    """One row of a result page."""

    fields: list[object]


class ResultData(BaseModel):
    """The rows of a result page."""

    data: list[ResultRow]


class ResultPage(BaseModel):
    """One page of the result of an operation of the SQL Gateway."""

    kind: Literal["NOT_READY", "PAYLOAD", "EOS"] = Field(alias="resultType")
    next_uri: str | None = Field(default=None, alias="nextResultUri")
    job_id: str | None = Field(default=None, alias="jobID")
    results: ResultData | None = None


@dataclass(frozen=True)
class FlinkSession:
    """One session of the SQL Gateway, with the catalog ``lake``. Make it with ``flink_session``."""

    url: str

    def submit(self, statement: str, config: dict[str, str]) -> str:
        """Submit a statement and wait until the SQL Gateway has run it.

        Returns:
            The URL of the first result page.

        Raises:
            RuntimeError: The operation fails. The message has the deepest cause and is not redacted.
            TimeoutError: The operation does not end in time.
        """
        body: dict[str, object] = {"statement": statement, "executionConfig": config}
        answer = OperationHandle.model_validate_json(call_json("POST", f"{self.url}/statements", body))
        operation = f"{self.url}/operations/{answer.handle}"
        first_page = f"{operation}/result/0?rowFormat=JSON"
        deadline = time.monotonic() + OPERATION_TIMEOUT
        while True:
            status = OperationStatus.model_validate_json(call_json("GET", f"{operation}/status")).status
            if status in OPERATION_END:
                break
            if time.monotonic() > deadline:
                msg = f"Flink operation still {status} after {OPERATION_TIMEOUT} s"
                raise TimeoutError(msg)
            time.sleep(POLL_SECONDS)
        if status != "FINISHED":
            # The result of a failed operation is an HTTP error with the stack trace.
            call_json("GET", first_page)
            msg = f"Flink operation ended as {status}"
            raise RuntimeError(msg)
        return first_page

    def execute(self, statement: str) -> str:
        """Run a statement. An INSERT only starts its job, so follow it with ``wait_job``.

        Returns:
            The job id of an INSERT, or an empty string for a statement without a job.
        """
        page = ResultPage.model_validate_json(call_json("GET", self.submit(statement, {})))
        return page.job_id or ""

    def query(self, statement: str) -> list[tuple[object, ...]]:
        """Run a SELECT in batch mode.

        Returns:
            All rows of the result.

        Raises:
            RuntimeError: The query fails, or a page that is not the last one has no next page.
            TimeoutError: The result is not complete in time.
        """
        url = self.submit(statement, {"execution.runtime-mode": "batch"})
        rows: list[tuple[object, ...]] = []
        deadline = time.monotonic() + OPERATION_TIMEOUT
        while True:
            page = ResultPage.model_validate_json(call_json("GET", url))
            if page.results is not None:
                rows.extend(tuple(row.fields) for row in page.results.data)
            if page.kind == "EOS":
                return rows
            if page.next_uri is None:
                msg = f"Flink result page {page.kind} has no next page after {len(rows)} rows"
                raise RuntimeError(msg)
            if time.monotonic() > deadline:
                msg = f"Flink result not complete after {OPERATION_TIMEOUT} s"
                raise TimeoutError(msg)
            if page.kind == "NOT_READY":
                time.sleep(POLL_SECONDS)
            url = f"{GATEWAY_URL}{page.next_uri}"


def cluster_overview() -> ClusterOverview:
    """Return the slots and the version of the Flink cluster."""
    return ClusterOverview.model_validate_json(call_json("GET", f"{JOBMANAGER_URL}/overview"))


def wait_slots() -> None:
    """Wait until a TaskManager has registered its slots.

    Raises:
        TimeoutError: No slot is registered in time.
    """
    deadline = time.monotonic() + SLOT_TIMEOUT
    while cluster_overview().slots == 0:
        if time.monotonic() > deadline:
            msg = f"no Flink slot after {SLOT_TIMEOUT} s"
            raise TimeoutError(msg)
        time.sleep(POLL_SECONDS)


def flink_session(target: "S3Target") -> FlinkSession:
    """Wait for the slots of the cluster and open a session with the catalog ``lake``.

    S3FileIO takes its key from the environment of the Flink containers.
    """
    wait_slots()
    # With checkpoints, Flink restarts a failed job forever by default, so it would never reach FAILED.
    properties: dict[str, object] = {"restart-strategy.type": "none"}
    answer = SessionHandle.model_validate_json(
        call_json("POST", f"{GATEWAY_URL}/v1/sessions", {"properties": properties})
    )
    session = FlinkSession(f"{GATEWAY_URL}/v1/sessions/{answer.handle}")
    session.execute(f"""
        CREATE CATALOG lake WITH (
            'type' = 'iceberg',
            'catalog-type' = 'rest',
            'uri' = '{CATALOG_URL}',
            'warehouse' = '{WAREHOUSE}',
            'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO',
            's3.endpoint' = '{target.endpoint}',
            's3.path-style-access' = 'true',
            's3.multipart.part-size-bytes' = '{FLINK_PART_SIZE}',
            'client.region' = '{target.region}'
        )""")
    return session


def job_state(job_id: str) -> str:
    """Return the current state of a job."""
    return JobStatus.model_validate_json(call_json("GET", f"{JOBMANAGER_URL}/jobs/{job_id}")).state


def wait_job(job_id: str, timeout: float) -> str:
    """Wait until a job ends.

    Returns:
        The final state: ``FINISHED``, ``FAILED`` or ``CANCELED``.

    Raises:
        TimeoutError: The job does not end within ``timeout`` seconds.
    """
    deadline = time.monotonic() + timeout
    while (state := job_state(job_id)) not in JOB_END:
        if time.monotonic() > deadline:
            msg = f"Flink job still {state} after {timeout} s"
            raise TimeoutError(msg)
        time.sleep(POLL_SECONDS)
    return state


def job_failure(job_id: str) -> str:
    """Return the deepest cause of the last failure of a job, not redacted, or an empty string without a failure."""
    answer = JobExceptions.model_validate_json(call_json("GET", f"{JOBMANAGER_URL}/jobs/{job_id}/exceptions"))
    return root_cause(answer.history.entries[0].stacktrace) if answer.history.entries else ""


def cancel_job(job_id: str) -> None:
    """Ask the JobManager to cancel a job. Follow it with ``wait_job``."""
    call_json("PATCH", f"{JOBMANAGER_URL}/jobs/{job_id}?mode=cancel")
