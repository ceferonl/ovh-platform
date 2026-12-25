# SPDX-License-Identifier: MPL-2.0
"""Spike #226: Cube on Trino, with the HR tables as Iceberg in Lakekeeper."""

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple, cast

import duckdb
import polars as pl
import psycopg2
import pytest
from pyarrow import fs
from pydantic import BaseModel, SecretStr
from tests.spikes.test_cube_core import (
    SQL_API_DATABASE,
    SQL_API_PORT,
    TOTAL_KEY,
    TOTAL_QUERY,
    WORKFORCE_QUERY,
    SpikeTables,
    UnitFigures,
    build_tables,
    compare_figures,
    cube_rows,
    to_fte,
)

from etl.platinum import build_fte_per_ou

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "spikes" / "trino-cube" / "compose.yml"
SECRETS_DIR = Path.home() / ".config" / "platform"
SECRETS_FILE = SECRETS_DIR / "trino-spike.secrets"
OVH_SECRETS_FILE = SECRETS_DIR / "iceberg-spike.secrets"
OVH_TFSTATE_FILE = SECRETS_DIR / "ovhcloud-iceberg-spike.tfstate"
DOCKER = shutil.which("docker")
LOOPBACK = "127.0.0.1"
MASK = "***"
DEFAULT_TRINO_IMAGE = "dhi.io/trino:484-compat@sha256:31919c97029e3910368d3dd1f3818de545659ecfb3ffad69c6e946a6d77c4a6e"
TRINO_IMAGE_BEFORE = (
    "docker.io/trinodb/trino:479@sha256:6af989b0846d5cc48d8b4aa4e46036cd0d766910b671e076bf756e19ff6fcd58"
)
LOCAL = "local"
OVH = "ovh"
TARGETS = frozenset({LOCAL, OVH})
LOCAL_BUCKET = "trino-spike"
LOCAL_ENDPOINT_IN_STACK = "http://silo:9000"
LOCAL_REGION = "local-01"
SILO_PORT = 9000
WAREHOUSE_PREFIX = "trino-spike"
# Suffix of ICEBERG_SPIKE_S3_<suffix> in the secret file of #94, and the tfstate output of the same key.
OVH_KEYS: dict[str, str] = {
    "BUCKET": "bucket",
    "ENDPOINT": "s3_endpoint",
    "REGION": "s3_region",
    "ACCESS_KEY_ID": "access_key_id",
    "SECRET_ACCESS_KEY": "secret_access_key",
}
TARGET_SECRET_KEYS = ("TRINO_SPIKE_S3_ACCESS_KEY_ID", "TRINO_SPIKE_S3_SECRET_ACCESS_KEY")
LAKEKEEPER_PORT = 8181
LAKEKEEPER_PROJECT_ID = "00000000-0000-0000-0000-000000000000"
HTTP_TIMEOUT_SECONDS = 60
HISTORY_DATE = date(2026, 6, 1)
# The closed earlier version of a row starts this long before the history moment.
HISTORY_LEAD = timedelta(days=30)
EARLIER_NAME_SUFFIX = " (oud)"
FTE_WORK_TYPE = pl.Decimal(38, 9)
COMMIT_GAP_SECONDS = 1
CATALOG = "lake"
GOLD_SCHEMA = "gold"
PLATINUM_SCHEMA = "platinum"


class Target(NamedTuple):
    """S3 location and keys of one storage target."""

    name: str
    endpoint_in_stack: str
    endpoint_on_host: str
    region: str
    bucket: str
    access_key_id: SecretStr
    secret_access_key: SecretStr


class TfOutput(BaseModel):
    """One output of an OpenTofu state file."""

    value: str


class TfState(BaseModel):
    """The outputs of an OpenTofu state file."""

    outputs: dict[str, TfOutput] = {}


def read_env_file(path: Path) -> dict[str, str]:
    """Read a file of KEY=value lines.

    Args:
        path: The file; a missing file gives no keys.

    Returns:
        Every key with its value.
    """
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def mask_secrets(text: str) -> str:
    """Replace every value of the spike secret file and the S3 keys of the active target by ***.

    The fixture ``stack`` puts the S3 keys of the active target in the environment.

    Args:
        text: Output that may contain a secret.

    Returns:
        The text without any secret value.
    """
    target_secrets = [os.environ.get(key, "") for key in TARGET_SECRET_KEYS]
    for value in sorted([*read_env_file(SECRETS_FILE).values(), *target_secrets], key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def read_ovh_keys() -> dict[str, str]:
    """Read the five S3 keys of the OVHcloud bucket of #94, from its secret file or else from its tfstate.

    Returns:
        Every key suffix with its value.

    Raises:
        LookupError: If a key is in neither file; the message names only the keys.
    """
    secrets = read_env_file(OVH_SECRETS_FILE)
    outputs = TfState.model_validate_json(OVH_TFSTATE_FILE.read_text()).outputs if OVH_TFSTATE_FILE.exists() else {}
    keys: dict[str, str] = {}
    for suffix, output in OVH_KEYS.items():
        fallback = outputs.get(output)
        keys[suffix] = secrets.get(f"ICEBERG_SPIKE_S3_{suffix}") or (fallback.value if fallback else "")
    missing = [f"ICEBERG_SPIKE_S3_{suffix}" for suffix, value in keys.items() if not value]
    if missing:
        msg = f"missing in {OVH_SECRETS_FILE} and {OVH_TFSTATE_FILE}: {', '.join(missing)}"
        raise LookupError(msg)
    return keys


def read_target(name: str) -> Target:
    """Read the storage target.

    The local target has no host endpoint yet; the fixture ``stack`` adds it after the start.

    Args:
        name: ``local`` (silo in the stack) or ``ovh`` (the bucket of #94).

    Returns:
        The target.

    Raises:
        ValueError: If the name is unknown.
    """
    if name == LOCAL:
        secrets = read_env_file(SECRETS_FILE)
        return Target(
            name=LOCAL,
            endpoint_in_stack=LOCAL_ENDPOINT_IN_STACK,
            endpoint_on_host="",
            region=LOCAL_REGION,
            bucket=LOCAL_BUCKET,
            access_key_id=SecretStr(secrets["TRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID"]),
            secret_access_key=SecretStr(secrets["TRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY"]),
        )
    if name == OVH:
        keys = read_ovh_keys()
        return Target(
            name=OVH,
            endpoint_in_stack=keys["ENDPOINT"],
            endpoint_on_host=keys["ENDPOINT"],
            region=keys["REGION"],
            bucket=keys["BUCKET"],
            access_key_id=SecretStr(keys["ACCESS_KEY_ID"]),
            secret_access_key=SecretStr(keys["SECRET_ACCESS_KEY"]),
        )
    msg = f"unknown target {name!r}, expected local or ovh"
    raise ValueError(msg)


def warehouse_name(target: Target) -> str:
    """Return the Lakekeeper warehouse of the target.

    Args:
        target: The storage target.

    Returns:
        ``trino-spike-<target>``.
    """
    return f"{WAREHOUSE_PREFIX}-{target.name}"


def target_env(target: Target) -> dict[str, str]:
    """Return the environment of the stack for the target.

    Args:
        target: The storage target.

    Returns:
        The five ``TRINO_SPIKE_S3_*`` variables and ``TRINO_SPIKE_WAREHOUSE``.
    """
    return {
        "TRINO_SPIKE_S3_BUCKET": target.bucket,
        "TRINO_SPIKE_S3_ENDPOINT": target.endpoint_in_stack,
        "TRINO_SPIKE_S3_REGION": target.region,
        "TRINO_SPIKE_S3_ACCESS_KEY_ID": target.access_key_id.get_secret_value(),
        "TRINO_SPIKE_S3_SECRET_ACCESS_KEY": target.secret_access_key.get_secret_value(),
        "TRINO_SPIKE_WAREHOUSE": warehouse_name(target),
    }


def run_compose(*args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run docker compose on the spike file and return the result, also on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        The finished process with its exit code, stdout and stderr.
    """
    full_env = {**os.environ, **read_env_file(SECRETS_FILE), **(env or {})}
    return subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), *args],
        capture_output=True, text=True, env=full_env, check=False,
    )  # fmt: skip


def compose(*args: str, env: Mapping[str, str] | None = None) -> str:
    """Run docker compose on the spike file and return stdout; fail the test on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        Standard output of the command.
    """
    result = run_compose(*args, env=env)
    if result.returncode != 0:
        detail = mask_secrets(result.stderr.strip())
        pytest.fail(f"docker compose {' '.join(args)} exited {result.returncode}: {detail}")
    return result.stdout


def published_port(service: str, port: int) -> int:
    """Return the host port of a published container port, which must be on loopback.

    Args:
        service: Compose service name.
        port: Container port.

    Returns:
        The host port number.
    """
    host, _, number = compose("port", service, str(port)).strip().rpartition(":")
    assert host == LOOPBACK, f"{service}:{port} is published on {host}, not on {LOOPBACK}"
    return int(number)


def trino_sql(query: str) -> list[list[str]]:
    """Run a query with the Trino CLI in the coordinator.

    Args:
        query: The SQL statement.

    Returns:
        Each output row, split on commas.

    Raises:
        AssertionError: If the CLI exits non-zero; the message holds the masked stderr.
    """
    result = run_compose("exec", "-T", "trino", "trino", "--output-format", "CSV_UNQUOTED", "--execute", query)
    if result.returncode != 0:
        msg = f"trino exited {result.returncode}: {mask_secrets(result.stderr.strip())}"
        raise AssertionError(msg)
    return [line.split(",") for line in result.stdout.splitlines()]


# Seconds to wait until the worker is active in the coordinator.
WORKER_WAIT_SECONDS = 120
WORKER_POLL_SECONDS = 1
TRINO_NODES = 2


def active_nodes() -> int:
    """Count the active Trino nodes that the coordinator sees.

    Returns:
        The number of active nodes, coordinator included.
    """
    return int(trino_sql("SELECT count(*) FROM system.runtime.nodes WHERE state = 'active'")[0][0])


def wait_for_worker(image: str) -> None:
    """Wait until the coordinator sees the worker as active.

    Args:
        image: The Trino image, for the failure message.

    Raises:
        AssertionError: The worker is not active within ``WORKER_WAIT_SECONDS``.
    """
    deadline = time.monotonic() + WORKER_WAIT_SECONDS
    while active_nodes() < TRINO_NODES:
        assert time.monotonic() < deadline, f"the worker is not active after {WORKER_WAIT_SECONDS} s on {image}"
        time.sleep(WORKER_POLL_SECONDS)


@pytest.fixture(scope="module")
def stack() -> Iterator[Target]:
    """Start the spike stack for the target in TRINO_SPIKE_TARGET and remove it afterwards; yield the target."""
    if os.environ.get("SRDP_SPIKE_TRINO") != "1":
        pytest.skip("set SRDP_SPIKE_TRINO=1, see just spike-trino-test")
    if DOCKER is None:
        pytest.skip("needs the docker CLI")
    if not SECRETS_FILE.exists():
        pytest.skip(f"needs {SECRETS_FILE}, see just spike-trino-test")
    name = os.environ.get("TRINO_SPIKE_TARGET", "")
    if name not in TARGETS:
        pytest.fail(f"set TRINO_SPIKE_TARGET to local or ovh, got {name!r}")
    target = read_target(name)
    profiles = ("--profile", LOCAL) if name == LOCAL else ()
    with pytest.MonkeyPatch.context() as patch:
        for key, value in target_env(target).items():
            patch.setenv(key, value)
        try:
            compose(*profiles, "up", "-d", "--wait")
            wait_for_worker(os.environ.get("TRINO_SPIKE_IMAGE", DEFAULT_TRINO_IMAGE))
            if name == LOCAL:
                endpoint_on_host = f"http://{LOOPBACK}:{published_port('silo', SILO_PORT)}"
                target = target._replace(endpoint_on_host=endpoint_on_host)
            yield target
        finally:
            logger.info("removing the spike stack")
            compose("--profile", LOCAL, "--profile", "clean", "down", "-v", "--remove-orphans")


class Snapshots(NamedTuple):
    """Moments in the snapshot history of the gold tables."""

    before_overwrite: datetime


def history_moment() -> datetime:
    """Return midnight UTC of HISTORY_DATE.

    Returns:
        The moment of the earlier reference date.
    """
    return datetime(HISTORY_DATE.year, HISTORY_DATE.month, HISTORY_DATE.day, tzinfo=UTC)


def with_history(frame: pl.DataFrame, moment: datetime) -> pl.DataFrame:
    """Add a closed earlier version for every row that starts after the moment.

    The earlier version starts HISTORY_LEAD before the moment and ends where the row starts.
    A contract keeps half its fte, a unit gets another name. The versions are synthetic.

    Args:
        frame: Gold contracts (with ``fte``) or gold organisations, one current version per key.
        moment: The moment the earlier versions cover.

    Returns:
        The rows of the frame plus the closed earlier versions.
    """
    if "fte" in frame.columns:
        changed = (pl.col("fte").cast(FTE_WORK_TYPE) / 2).cast(frame.schema["fte"]).alias("fte")
    else:
        changed = (pl.col("name") + EARLIER_NAME_SUFFIX).alias("name")
    closed = frame.filter(pl.col("valid_from") > moment).with_columns(
        changed,
        pl.lit(moment - HISTORY_LEAD).cast(frame.schema["valid_from"]).alias("valid_from"),
        pl.col("valid_from").alias("valid_to"),
        pl.lit(value=False).alias("is_current"),
    )
    return pl.concat([frame, closed])


def as_of(frame: pl.DataFrame, moment: datetime) -> pl.DataFrame:
    """Keep the versions that were valid at the moment, as if they were current.

    Args:
        frame: Versioned gold rows with ``valid_from``, ``valid_to`` and ``is_current``.
        moment: The moment to look at.

    Returns:
        The valid rows with ``is_current`` true and ``valid_to`` null.
    """
    valid = (pl.col("valid_from") <= moment) & (pl.col("valid_to").is_null() | (pl.col("valid_to") > moment))
    return frame.filter(valid).with_columns(
        pl.lit(value=True).alias("is_current"),
        pl.lit(None).cast(frame.schema["valid_to"]).alias("valid_to"),
    )


def post_lakekeeper(path: str, body: Mapping[str, object]) -> None:
    """Post a JSON body to the Lakekeeper management API; fail the test on an HTTP error.

    Args:
        path: Path of the endpoint, such as ``/management/v1/bootstrap``.
        body: The JSON body.
    """
    url = f"http://{LOOPBACK}:{published_port('lakekeeper', LAKEKEEPER_PORT)}{path}"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed http URL on loopback
            logger.info("POST %s: HTTP %s", path, response.status)
    except urllib.error.HTTPError as err:
        pytest.fail(f"POST {path} gave HTTP {err.code}: {mask_secrets(err.read().decode())}")


def path_style(target: Target) -> bool:
    """Return whether the target takes path-style S3 URLs, as in the spike of #94.

    Args:
        target: The storage target.

    Returns:
        True for the local store, False for OVHcloud.
    """
    return target.name == LOCAL


def create_local_bucket(target: Target) -> None:
    """Create the bucket of the local target in silo, through its port on the host.

    Args:
        target: The local target, with its host endpoint.
    """
    s3 = fs.S3FileSystem(
        access_key=target.access_key_id.get_secret_value(),
        secret_key=target.secret_access_key.get_secret_value(),
        endpoint_override=target.endpoint_on_host,
        region=target.region,
        force_virtual_addressing=False,
        allow_bucket_creation=True,
    )
    s3.create_dir(target.bucket)


def create_warehouse(target: Target) -> str:
    """Bootstrap Lakekeeper and create the warehouse of the target under ``trino-spike/<target>``.

    Args:
        target: The storage target; the local one needs its host endpoint.

    Returns:
        The warehouse name.
    """
    if target.name == LOCAL:
        create_local_bucket(target)
    post_lakekeeper("/management/v1/bootstrap", {"accept-terms-of-use": True})
    name = warehouse_name(target)
    body: dict[str, object] = {
        "warehouse-name": name,
        "project-id": LAKEKEEPER_PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": target.bucket,
            "key-prefix": f"{WAREHOUSE_PREFIX}/{target.name}",
            "endpoint": target.endpoint_in_stack,
            "region": target.region,
            "path-style-access": path_style(target),
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": True,
            "allow-object-tagging": True,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": target.access_key_id.get_secret_value(),
            "aws-secret-access-key": target.secret_access_key.get_secret_value(),
        },
        "delete-profile": {"type": "hard"},
    }
    post_lakekeeper("/management/v1/warehouse", body)
    return name


def connect_lake(target: Target, warehouse: str) -> duckdb.DuckDBPyConnection:
    """Open DuckDB with the warehouse attached as ``lake``, with the S3 keys of the target.

    Args:
        target: The storage target, with its host endpoint.
        warehouse: The Lakekeeper warehouse name.

    Returns:
        The open connection.
    """
    conn = duckdb.connect()
    conn.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    scheme, _, endpoint = target.endpoint_on_host.partition("://")
    conn.execute(
        "CREATE SECRET trino_spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?)",
        [
            target.access_key_id.get_secret_value(),
            target.secret_access_key.get_secret_value(),
            target.region,
            endpoint,
            "path" if path_style(target) else "vhost",
            scheme == "https",
        ],
    )
    catalog_url = f"http://{LOOPBACK}:{published_port('lakekeeper', LAKEKEEPER_PORT)}/catalog"
    conn.execute(
        f"ATTACH '{warehouse}' AS {CATALOG} (TYPE iceberg, ENDPOINT '{catalog_url}', "
        "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none')"
    )
    return conn


def create_table(conn: duckdb.DuckDBPyConnection, table: str, frame: pl.DataFrame) -> None:
    """Create an Iceberg table in ``lake`` with the rows of the frame.

    Args:
        conn: A connection from ``connect_lake``.
        table: ``<schema>.<table>``, a constant of this module.
        frame: The rows.
    """
    conn.register("frame", frame.to_arrow())
    try:
        conn.execute(f"CREATE TABLE {CATALOG}.{table} AS SELECT * FROM frame")
    finally:
        conn.unregister("frame")


def replace_rows(conn: duckdb.DuckDBPyConnection, table: str, frame: pl.DataFrame) -> None:
    """Replace every row of an Iceberg table in ``lake`` by the rows of the frame.

    Args:
        conn: A connection from ``connect_lake``.
        table: ``<schema>.<table>``, a constant of this module.
        frame: The new rows.
    """
    conn.register("frame", frame.to_arrow())
    try:
        conn.execute(f"DELETE FROM {CATALOG}.{table}")
        conn.execute(f"INSERT INTO {CATALOG}.{table} SELECT * FROM frame")
    finally:
        conn.unregister("frame")


def snapshot_log(name: str) -> list[list[str]]:
    """Read the snapshots of a gold table in Trino, oldest first.

    Args:
        name: Table name in the gold schema, a constant of this module.

    Returns:
        Per snapshot the commit time in epoch seconds, the commit time, the id and the operation.
    """
    return trino_sql(
        "SELECT to_unixtime(committed_at), CAST(committed_at AS varchar), snapshot_id, operation "
        f'FROM iceberg.{GOLD_SCHEMA}."{name}$snapshots" ORDER BY committed_at'
    )


@pytest.fixture(scope="module")
def lake(stack: Target) -> tuple[SpikeTables, Snapshots]:
    """Write the HR tables as Iceberg with DuckDB: first the history, then the current rows plus history.

    Returns:
        The written frames and the moment between the first and the second commit of the gold tables.
    """
    tables = build_tables()
    moment = history_moment()
    gold = {"hr_contract": tables.contracts, "hr_organisation": tables.organisations}
    conn = connect_lake(stack, create_warehouse(stack))
    try:
        conn.execute(f"CREATE SCHEMA {CATALOG}.{GOLD_SCHEMA}")
        conn.execute(f"CREATE SCHEMA {CATALOG}.{PLATINUM_SCHEMA}")
        for name, frame in gold.items():
            create_table(conn, f"{GOLD_SCHEMA}.{name}", as_of(with_history(frame, moment), moment))
        first_commit = max(float(snapshot_log(name)[-1][0]) for name in gold)
        time.sleep(COMMIT_GAP_SECONDS)
        before_overwrite = datetime.now(UTC)
        for name, frame in gold.items():
            replace_rows(conn, f"{GOLD_SCHEMA}.{name}", with_history(frame, moment))
        create_table(conn, f"{PLATINUM_SCHEMA}.fte_per_ou", tables.platinum)
    finally:
        conn.close()
    logger.info("before_overwrite %s", before_overwrite.isoformat())
    for name in gold:
        snapshots = snapshot_log(name)
        logger.info("snapshots of %s: %s", name, [row[1:] for row in snapshots])
        later = [float(row[0]) for row in snapshots if float(row[0]) > before_overwrite.timestamp()]
        assert later, f"no snapshot of {name} after {before_overwrite.isoformat()}"
    assert first_commit < before_overwrite.timestamp()
    return tables, Snapshots(before_overwrite)


def test_default_image_is_compose_default() -> None:
    """DEFAULT_TRINO_IMAGE is the default of TRINO_SPIKE_IMAGE in compose.yml."""
    assert f"${{TRINO_SPIKE_IMAGE:-{DEFAULT_TRINO_IMAGE}}}" in COMPOSE_FILE.read_text()


def test_ports_only_on_loopback(stack: Target) -> None:
    """Lakekeeper, Trino and the Cube SQL API publish only on 127.0.0.1."""
    for service, port in (("lakekeeper", 8181), ("trino", 8080), ("cube", 15432)):
        assert published_port(service, port) > 0


def test_as_of_keeps_closed_versions() -> None:
    """as_of on the history keeps closed versions that were valid at the moment."""
    history = with_history(build_tables().contracts, history_moment())
    assert history.filter(pl.col("valid_to").is_not_null()).height > 0
    earlier = as_of(history, history_moment())
    closed_ids = set(history.filter(~pl.col("is_current"))["contract_id"])
    assert closed_ids & set(earlier["contract_id"])
    assert earlier["is_current"].all()


def test_history_differs_from_now() -> None:
    """The figures on HISTORY_DATE differ from platinum in at least one unit."""
    tables = build_tables()
    moment = history_moment()
    earlier = build_fte_per_ou(
        as_of(with_history(tables.contracts, moment), moment),
        as_of(with_history(tables.organisations, moment), moment),
        HISTORY_DATE,
    )
    figures = ["org_unit_id", "active_employees", "total_fte"]
    assert not earlier.select(figures).equals(tables.platinum.select(figures))


@pytest.mark.parametrize(
    ("table", "rows"),
    [
        ("gold.hr_contract WHERE is_current", 212),
        ("gold.hr_organisation WHERE is_current", 21),
        ("platinum.fte_per_ou", 21),
    ],
)
def test_trino_reads_hr_tables(lake: tuple[SpikeTables, Snapshots], table: str, rows: int) -> None:
    """Trino counts the current rows that DuckDB wrote as Iceberg through Lakekeeper."""
    assert trino_sql(f"SELECT count(*) FROM iceberg.{table}") == [[str(rows)]]


def sql_api(query: str) -> list[tuple[object, ...]]:
    """Run a query on the Cube SQL API with psycopg2 from the host, as the SQL user of the spike.

    Args:
        query: SQL for the SQL API.

    Returns:
        All result rows.
    """
    secrets = read_env_file(SECRETS_FILE)
    conn = psycopg2.connect(
        host=LOOPBACK,
        port=published_port("cube", SQL_API_PORT),
        dbname=SQL_API_DATABASE,
        user=secrets["TRINO_SPIKE_SQL_USER"],
        password=secrets["TRINO_SPIKE_SQL_PASSWORD"],
    )
    with closing(conn):
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall()


def sql_unit_rows(query: str) -> list[tuple[str, int | None, float | Decimal | None]]:
    """Run a query on the Cube SQL API that gives unit, active employees and total FTE.

    Args:
        query: SQL for the SQL API.

    Returns:
        One tuple per result row.
    """
    return cast("list[tuple[str, int | None, float | Decimal | None]]", sql_api(query))


def sql_total_rows(query: str) -> list[tuple[int | None, float | Decimal | None]]:
    """Run a query on the Cube SQL API that gives active employees and total FTE without a unit.

    Args:
        query: SQL for the SQL API.

    Returns:
        One tuple per result row.
    """
    return cast("list[tuple[int | None, float | Decimal | None]]", sql_api(query))


def read_platinum_trino() -> dict[str, UnitFigures]:
    """Read platinum.fte_per_ou through Trino.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    rows = trino_sql(f"SELECT org_unit_id, active_employees, total_fte FROM iceberg.{PLATINUM_SCHEMA}.fte_per_ou")
    return {unit: UnitFigures(int(count), to_fte(Decimal(fte))) for unit, count, fte in rows}


def figures_text(figures: UnitFigures | None) -> str:
    """Return the figures of one unit as text for the log.

    Args:
        figures: The figures, or None when the side has no row for the unit.

    Returns:
        ``<employees> <fte>``, or ``-`` without figures.
    """
    return "-" if figures is None else f"{figures.active_employees} {figures.total_fte}"


def log_unit_table(expected: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> None:
    """Log one line per unit with the expected and the Cube figures.

    Args:
        expected: Figures per unit from platinum or from the Python reference.
        cube: Figures per unit from the Cube SQL API.
    """
    logger.info("unit | expected employees fte | Cube employees fte")
    for unit in sorted(set(expected) | set(cube)):
        logger.info("%s | %s | %s", unit, figures_text(expected.get(unit)), figures_text(cube.get(unit)))


def test_units_equal_platinum(lake: tuple[SpikeTables, Snapshots]) -> None:
    """MEASURE per unit through Trino gives the platinum figures for all 21 units."""
    platinum = read_platinum_trino()
    cube = cube_rows(sql_unit_rows(WORKFORCE_QUERY))
    log_unit_table(platinum, cube)
    assert len(platinum) == 21
    assert compare_figures(platinum, cube) == []


def test_total_equals_root(lake: tuple[SpikeTables, Snapshots]) -> None:
    """The query without a unit gives 186 employees and 143.2000 FTE."""
    total = cube_rows((TOTAL_KEY, count, fte) for count, fte in sql_total_rows(TOTAL_QUERY))
    assert total == {TOTAL_KEY: UnitFigures(186, Decimal("143.2000"))}


HISTORY_QUERY = (
    "SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce_history "
    "WHERE as_of = '2026-06-01' GROUP BY 1 ORDER BY 1"
)
SNAPSHOT_QUERY = (
    "SELECT org_unit_id, MEASURE(active_employees), MEASURE(total_fte) FROM workforce_snapshot GROUP BY 1 ORDER BY 1"
)
# Trino 484: No version history table gold."hr_contract" at or before 2026-06-01T00:00:00Z
TIME_TRAVEL_ERROR = "No version history table .+ at or before 2026-06-01"
# Trino 484: Value cannot be cast to date: 2026-06-01' OR 1=1
BAD_DATE_ERROR = "Value cannot be cast to date"


def expected_history(tables: SpikeTables) -> dict[str, UnitFigures]:
    """Compute the figures on HISTORY_DATE from the same closed versions that the fixture lake wrote.

    Args:
        tables: The frames of the fixture lake.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    moment = history_moment()
    earlier = build_fte_per_ou(
        as_of(with_history(tables.contracts, moment), moment),
        as_of(with_history(tables.organisations, moment), moment),
        HISTORY_DATE,
    )
    rows = earlier.select("org_unit_id", "active_employees", "total_fte").iter_rows()
    return {unit: UnitFigures(count, to_fte(fte)) for unit, count, fte in rows}


def recreate_cube(env: Mapping[str, str]) -> None:
    """Recreate the cube service with extra environment variables and wait until it is healthy.

    Args:
        env: Extra environment variables for the cube service.
    """
    compose("up", "-d", "--wait", "--force-recreate", "--no-deps", "cube", env=env)


def test_history_table_on_earlier_date(lake: tuple[SpikeTables, Snapshots]) -> None:
    """The validity filter on as_of gives the figures of HISTORY_DATE."""
    tables, _ = lake
    expected = expected_history(tables)
    cube = cube_rows(sql_unit_rows(HISTORY_QUERY))
    log_unit_table(expected, cube)
    assert compare_figures(expected, cube) == []


def test_time_travel_on_earlier_date(lake: tuple[SpikeTables, Snapshots]) -> None:
    """FOR TIMESTAMP AS OF the first commit gives the figures of HISTORY_DATE."""
    tables, snapshots = lake
    recreate_cube(
        {
            "TRINO_SPIKE_SNAPSHOT_AT": snapshots.before_overwrite.isoformat(sep=" "),
            "TRINO_SPIKE_HISTORY_DATE": HISTORY_DATE.isoformat(),
        }
    )
    expected = expected_history(tables)
    cube = cube_rows(sql_unit_rows(SNAPSHOT_QUERY))
    log_unit_table(expected, cube)
    assert compare_figures(expected, cube) == []


def test_time_travel_before_first_commit_fails(lake: tuple[SpikeTables, Snapshots]) -> None:
    """Trino refuses a moment before the first snapshot, because time travel follows load time."""
    with pytest.raises(AssertionError, match=TIME_TRAVEL_ERROR):
        trino_sql(
            "SELECT count(*) FROM iceberg.gold.hr_contract FOR TIMESTAMP AS OF TIMESTAMP '2026-06-01 00:00:00 UTC'"
        )


def test_history_rejects_bad_date(lake: tuple[SpikeTables, Snapshots]) -> None:
    """A filter value that is not YYYY-MM-DD gives an error and no rows."""
    with pytest.raises(psycopg2.Error, match=BAD_DATE_ERROR):
        sql_api(HISTORY_QUERY.replace("'2026-06-01'", "'2026-06-01'' OR 1=1'"))


MEASURED_SERVICES = ("trino", "trino-worker", "lakekeeper", "postgres", "cube")
CGROUP_DIR = "/sys/fs/cgroup"
REST_SECONDS = 60
LOAD_QUERIES = 100
CONCURRENT_QUERIES = 10
MEMORY_UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "kB": 1000, "MB": 1000**2, "GB": 1000**3}
MEMORY_SERVICES_RESTARTED = ("trino", "trino-worker", "cube")


def cgroup_value(service: str, name: str) -> int | None:
    """Read a cgroup file in a service container.

    Args:
        service: Compose service name.
        name: File name under the cgroup directory.

    Returns:
        The number in the file, or None when the image has no cat or the file is not a number.
    """
    result = run_compose("exec", "-T", service, "cat", f"{CGROUP_DIR}/{name}")
    text = result.stdout.strip()
    return int(text) if result.returncode == 0 and text.isdigit() else None


def memory_bytes(service: str) -> tuple[int, int] | None:
    """Read memory.current and memory.peak of a service container.

    Args:
        service: Compose service name.

    Returns:
        Current and peak bytes, or None when the image has no cat or a file is not readable.
    """
    current = cgroup_value(service, "memory.current")
    peak = cgroup_value(service, "memory.peak")
    if current is None or peak is None:
        return None
    return current, peak


def docker_stats_bytes(service: str) -> int:
    """Read the used memory of a service container from docker stats.

    Args:
        service: Compose service name.

    Returns:
        Used bytes, as docker stats reports them (without the page cache).
    """
    result = subprocess.run(  # noqa: S603
        [DOCKER or "docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", container_id(service)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        pytest.fail(mask_secrets(f"docker stats exited {result.returncode}: {result.stderr.strip()}"))
    used = result.stdout.split("/", 1)[0].strip()
    unit = used.lstrip("0123456789.")
    return int(float(used.removesuffix(unit)) * MEMORY_UNITS[unit])


def log_memory(moment: str) -> None:
    """Log memory.current, memory.peak and docker stats per service, as table rows.

    Args:
        moment: Name of the moment of the reading.
    """
    for service in MEASURED_SERVICES:
        cgroup = memory_bytes(service)
        stats = docker_stats_bytes(service)
        if cgroup is None:
            logger.info("memory | %s | %s | no cat in image | no cat in image | %s", moment, service, stats)
        else:
            logger.info("memory | %s | %s | %s | %s | %s", moment, service, cgroup[0], cgroup[1], stats)


def try_unit_rows(query: str) -> str | None:
    """Run a unit query on the Cube SQL API.

    Args:
        query: SQL for the SQL API.

    Returns:
        None when the query worked, else the first line of the database error.
    """
    try:
        sql_unit_rows(query)
    except psycopg2.Error as err:
        return str(err).splitlines()[0]
    return None


def log_pids(moment: str) -> None:
    """Log pids.current and pids.max per service, to show the process limit of each container.

    Args:
        moment: Name of the moment of the reading.
    """
    for service in MEASURED_SERVICES:
        logger.info(
            "pids | %s | %s | current %s | peak %s | max %s",
            moment, service, cgroup_value(service, "pids.current"),
            cgroup_value(service, "pids.peak"), cgroup_value(service, "pids.max"),
        )  # fmt: skip


def measure_load() -> None:
    """Restart Trino and Cube, then log memory at rest, after one query and after 100 + 10 queries."""
    compose("up", "-d", "--wait", "--force-recreate", "--no-deps", *MEMORY_SERVICES_RESTARTED)
    time.sleep(REST_SECONDS)
    log_memory("rest")
    sql_unit_rows(WORKFORCE_QUERY)
    log_memory("first query")
    for _ in range(LOAD_QUERIES):
        sql_unit_rows(uncached(WORKFORCE_QUERY))
    log_pids("after 100 sequential queries")
    with ThreadPoolExecutor(max_workers=CONCURRENT_QUERIES) as pool:
        outcomes = list(pool.map(try_unit_rows, (uncached(WORKFORCE_QUERY) for _ in range(CONCURRENT_QUERIES))))
    failures = [outcome for outcome in outcomes if outcome is not None]
    logger.info("concurrent queries: %s of %s failed: %s", len(failures), CONCURRENT_QUERIES, sorted(set(failures)))
    log_pids("after 10 concurrent queries")
    log_memory("after load")


def test_memory_is_readable(lake: tuple[SpikeTables, Snapshots]) -> None:
    """Each service reports memory.current and memory.peak, peak not below current."""
    for service in MEASURED_SERVICES:
        cgroup = memory_bytes(service)
        if cgroup is None:
            assert docker_stats_bytes(service) > 0
        else:
            current, peak = cgroup
            assert 0 < current <= peak
    measure_load()


CLEAN_TIMEOUT_SECONDS = 300


def prefix_objects(target: Target) -> int:
    """Count the objects under ``trino-spike/<target>/`` in the bucket of the target.

    Args:
        target: The storage target, with its host endpoint.

    Returns:
        The number of objects that DuckDB ``glob`` finds.
    """
    conn = duckdb.connect()
    conn.execute("INSTALL httpfs; LOAD httpfs;")
    scheme, _, endpoint = target.endpoint_on_host.partition("://")
    conn.execute(
        "CREATE SECRET trino_spike_count (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?)",
        [
            target.access_key_id.get_secret_value(),
            target.secret_access_key.get_secret_value(),
            target.region,
            endpoint,
            "path" if path_style(target) else "vhost",
            scheme == "https",
        ],
    )
    row = conn.execute(
        "SELECT count(*) FROM glob(?)", [f"s3://{target.bucket}/{WAREHOUSE_PREFIX}/{target.name}/**"]
    ).fetchone()
    assert row is not None
    count = int(row[0])
    logger.info("objects under %s/%s/: %s", WAREHOUSE_PREFIX, target.name, count)
    return count


GROUP_BY = " GROUP BY "
# The queries of Cube on Trino that read the model; the refresh key queries do not count.
CUBE_DATA_QUERIES = (
    "SELECT count(*) FROM system.runtime.queries WHERE \"user\" = 'cube' AND query NOT LIKE '%refresh_key%'"
)
GOLD_CONTRACTS = "hr_contract"
ICEBERG_FORMAT_V3 = 3


def upgrade_trino(image: str) -> None:
    """Recreate the Trino coordinator and worker on another image, and wait until both nodes are active.

    Compose leaves Cube and the other services running.

    Args:
        image: The Trino image, pinned by digest.
    """
    trino_env = {"TRINO_SPIKE_IMAGE": image}
    compose("up", "-d", "--wait", "--force-recreate", "--no-deps", "trino", "trino-worker", env=trino_env)
    wait_for_worker(image)
    nodes = trino_sql("SELECT node_id, node_version, coordinator, state FROM system.runtime.nodes")
    logger.info("Trino on %s: %s", image, nodes)


def container_id(service: str) -> str:
    """Return the ID of the running container of a service.

    Args:
        service: Compose service name.

    Returns:
        The container ID.
    """
    return compose("ps", "-q", service).strip()


def trino_version() -> str:
    """Return the version of the Trino nodes, which must all run the same version.

    Returns:
        The ``node_version`` of every node.
    """
    versions = trino_sql("SELECT DISTINCT node_version FROM system.runtime.nodes")
    assert len(versions) == 1, f"the Trino nodes run several versions: {versions}"
    return versions[0][0]


def cube_data_queries() -> int:
    """Count the queries that Cube ran on the model since the start of the Trino coordinator.

    Returns:
        The number of queries of the user ``cube`` without the refresh key queries.
    """
    return int(trino_sql(CUBE_DATA_QUERIES)[0][0])


def cube_queried_trino() -> bool:
    """Return whether Cube ran a query on the model on the current Trino coordinator.

    Returns:
        True if the coordinator lists such a query of the user ``cube``.
    """
    return cube_data_queries() > 0


def uncached(query: str) -> str:
    """Add a filter on the unit that keeps every row and that Cube has never seen, so its cache has no answer.

    Args:
        query: SQL for the SQL API on a view with ``org_unit_id``, with a GROUP BY and no WHERE.

    Returns:
        The query with ``WHERE org_unit_id <> '<random hex>'``.
    """
    assert GROUP_BY in query, f"no GROUP BY in {query}"
    head, _, tail = query.partition(GROUP_BY)
    return f"{head} WHERE org_unit_id <> 'none-{uuid.uuid4().hex}'{GROUP_BY}{tail}"


def trino_unit_rows(query: str) -> dict[str, UnitFigures]:
    """Run a unit query on the Cube SQL API with a filter that is new to Cube, and check that Cube ran it on Trino.

    Args:
        query: SQL for the SQL API that gives unit, active employees and total FTE.

    Returns:
        Figures per unit, from the run on Trino.
    """
    # Cube answers a query that it ran before from its cache for up to minutes, also after a restart of Trino.
    seen = cube_data_queries()
    rows = cube_rows(sql_unit_rows(uncached(query)))
    assert cube_data_queries() > seen, "Cube answered from its cache, without a query on Trino"
    return rows


def table_format_version(name: str) -> int:
    """Return the Iceberg format version of a gold table.

    Args:
        name: Table name in the gold schema, a constant of this module.

    Returns:
        The ``format-version`` property.
    """
    rows = trino_sql(f"SELECT value FROM iceberg.{GOLD_SCHEMA}.\"{name}$properties\" WHERE key = 'format-version'")
    return int(rows[0][0])


def test_cube_survives_trino_upgrade(lake: tuple[SpikeTables, Snapshots]) -> None:
    """The same Cube query gives the same rows on the old and the new Trino, without a Cube restart."""
    upgrade_trino(TRINO_IMAGE_BEFORE)
    cube_before = container_id("cube")
    version_before, rows_before = trino_version(), trino_unit_rows(WORKFORCE_QUERY)
    upgrade_trino(DEFAULT_TRINO_IMAGE)
    version_after, rows_after = trino_version(), trino_unit_rows(WORKFORCE_QUERY)
    logger.info("Trino %s before (left), %s after (right)", version_before, version_after)
    log_unit_table(rows_before, rows_after)
    assert version_before != version_after
    assert cube_queried_trino()
    assert container_id("cube") == cube_before
    assert compare_figures(rows_before, rows_after) == []


def test_format_v3_upgrade(lake: tuple[SpikeTables, Snapshots]) -> None:
    """Trino 484 upgrades hr_contract to Iceberg format 3, and Cube keeps the platinum figures."""
    platinum = read_platinum_trino()
    format_before = table_format_version(GOLD_CONTRACTS)
    trino_sql(f"ALTER TABLE iceberg.{GOLD_SCHEMA}.{GOLD_CONTRACTS} SET PROPERTIES format_version = {ICEBERG_FORMAT_V3}")
    format_after = table_format_version(GOLD_CONTRACTS)
    cube = trino_unit_rows(WORKFORCE_QUERY)
    logger.info("format version of %s: %s before, %s after", GOLD_CONTRACTS, format_before, format_after)
    log_unit_table(platinum, cube)
    assert format_before < ICEBERG_FORMAT_V3
    assert format_after == ICEBERG_FORMAT_V3
    assert compare_figures(platinum, cube) == []


@pytest.mark.skipif(
    os.environ.get("TRINO_SPIKE_TARGET") != OVH or os.environ.get("SRDP_SPIKE_TRINO_CLEAN") != "1",
    reason="set TRINO_SPIKE_TARGET=ovh and SRDP_SPIKE_TRINO_CLEAN=1 to delete the prefix, see just spike-trino-clean",
)
@pytest.mark.host_tools("docker")
def test_prefix_empty_after_clean() -> None:
    """After spike-trino-clean ovh the prefix trino-spike/ovh/ holds no objects."""
    target = read_target(OVH)
    before = prefix_objects(target)
    result = subprocess.run(  # noqa: S603
        ["just", "spike-trino-clean", OVH],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=CLEAN_TIMEOUT_SECONDS,
        check=False,
    )
    logger.info("clean output: %s", mask_secrets(result.stdout.strip()))
    assert result.returncode == 0, f"spike-trino-clean exited {result.returncode}: {mask_secrets(result.stderr)}"
    logger.info("objects before clean: %s", before)
    assert prefix_objects(target) == 0
