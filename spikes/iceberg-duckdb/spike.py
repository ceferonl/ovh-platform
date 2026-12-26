# SPDX-License-Identifier: MPL-2.0
"""Iceberg spike (#94): DuckDB and PyIceberg against Lakekeeper on S3 without STS.

Runs every operation per variant and logs one JSON line per result. Usage:
``python spike.py local`` (local S3 store) or ``python spike.py ovh`` (OVHcloud bucket).
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Literal

import duckdb
import pyarrow as pa
from pyarrow import fs
from pyiceberg.catalog import load_catalog

logger = logging.getLogger(__name__)

PROJECT_ID = "00000000-0000-0000-0000-000000000000"
ERROR_LENGTH = 400
HTTP_OK_LIMIT = 300
SEED_ROWS = "(1, 'HHS-ICT', 'Ada', 10), (2, 'HHS-ICT', 'Bas', 11), (3, 'HHS-FIN', 'Cor', 9), (4, 'HHS-HRM', 'Dee', 12)"
MERGE_ROWS = "(3, 'HHS-FIN', 'Cor', 10), (5, 'HHS-HRM', 'Eef', 8)"
# After the merge and the delete of person 2: persons 1, 3, 4 and 5.
EXPECTED_COUNT = 4
EXPECTED_SCALE_SUM = 10 + 10 + 12 + 8
END_STATE = [
    {"person_id": 1, "org": "HHS-ICT", "name": "Ada", "scale": 10},
    {"person_id": 3, "org": "HHS-FIN", "name": "Cor", "scale": 10},
    {"person_id": 4, "org": "HHS-HRM", "name": "Dee", "scale": 12},
    {"person_id": 5, "org": "HHS-HRM", "name": "Eef", "scale": 8},
]

Status = Literal["werkt", "werkt met omweg", "faalt"]


@dataclass(frozen=True)
class Target:
    """S3 location and keys of one storage target."""

    name: str
    bucket: str
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str
    path_style: bool


@dataclass(frozen=True)
class Variant:
    """How the warehouse is set up and how DuckDB reaches the data."""

    name: str
    sts_enabled: bool
    duckdb_delegation: Literal["vended_credentials", "none"]


@dataclass(frozen=True)
class Result:
    """Outcome of one operation in one variant."""

    target: str
    variant: str
    operation: str
    status: Status
    detail: str


VARIANTS = (
    Variant("remote-signing", sts_enabled=False, duckdb_delegation="vended_credentials"),
    Variant("eigen-sleutels", sts_enabled=False, duckdb_delegation="none"),
    Variant("sts", sts_enabled=True, duckdb_delegation="vended_credentials"),
)


def read_target(name: str) -> Target:
    """Read the storage target from the environment.

    Args:
        name: ``local`` or ``ovh``.

    Returns:
        The target.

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
            path_style=True,
        )
    if name == "ovh":
        return Target(
            name="ovh",
            bucket=os.environ["ICEBERG_SPIKE_S3_BUCKET"],
            endpoint=os.environ["ICEBERG_SPIKE_S3_ENDPOINT"],
            region=os.environ["ICEBERG_SPIKE_S3_REGION"],
            access_key_id=os.environ["ICEBERG_SPIKE_S3_ACCESS_KEY_ID"],
            secret_access_key=os.environ["ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY"],
            path_style=False,
        )
    msg = f"Unknown target {name!r}, expected 'local' or 'ovh'"
    raise ValueError(msg)


def post_json(url: str, body: dict[str, object]) -> tuple[int, str]:
    """POST a JSON body and return the status and the response text."""
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def short(text: str) -> str:
    """Return the text on one line, cut to the error length."""
    return " ".join(text.split())[:ERROR_LENGTH]


def ensure_local_bucket(target: Target) -> None:
    """Create the bucket of the local target."""
    s3 = fs.S3FileSystem(
        access_key=target.access_key_id,
        secret_key=target.secret_access_key,
        endpoint_override=target.endpoint,
        region=target.region,
        force_virtual_addressing=False,
        allow_bucket_creation=True,
    )
    s3.create_dir(target.bucket)


def create_warehouse(base_url: str, target: Target, variant: Variant, run_id: str) -> tuple[str, Result]:
    """Create a Lakekeeper warehouse for the variant.

    Returns:
        The warehouse name and the result of the create call.
    """
    name = f"{target.name}-{variant.name}-{run_id}"
    body: dict[str, object] = {
        "warehouse-name": name,
        "project-id": PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": target.bucket,
            "key-prefix": name,
            "endpoint": target.endpoint,
            "region": target.region,
            "path-style-access": target.path_style,
            "flavor": "s3-compat",
            "sts-enabled": variant.sts_enabled,
            "remote-signing-enabled": True,
            "allow-object-tagging": True,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": target.access_key_id,
            "aws-secret-access-key": target.secret_access_key,
        },
        "delete-profile": {"type": "hard"},
    }
    status, text = post_json(f"{base_url}/management/v1/warehouse", body)
    ok = status < HTTP_OK_LIMIT
    detail = f"HTTP {status}" if ok else f"HTTP {status} {short(text)}"
    return name, Result(target.name, variant.name, "warehouse", "werkt" if ok else "faalt", detail)


def duckdb_endpoint(target: Target) -> tuple[str, bool]:
    """Return the DuckDB S3 endpoint without scheme, and whether it uses TLS."""
    use_ssl = target.endpoint.startswith("https://")
    return target.endpoint.split("://", 1)[1], use_ssl


def run_duckdb(base_url: str, target: Target, variant: Variant, warehouse: str) -> list[Result]:
    """Run CREATE, INSERT, MERGE INTO, DELETE and a read in DuckDB."""
    results: list[Result] = []

    def record(operation: str, status: Status, detail: str) -> None:
        results.append(Result(target.name, variant.name, operation, status, detail))

    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    if variant.duckdb_delegation == "none":
        endpoint, use_ssl = duckdb_endpoint(target)
        con.execute(
            "CREATE SECRET spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?)",
            [
                target.access_key_id,
                target.secret_access_key,
                target.region,
                endpoint,
                "path" if target.path_style else "vhost",
                use_ssl,
            ],
        )
    attach_options = f"TYPE iceberg, ENDPOINT '{base_url}/catalog', AUTHORIZATION_TYPE 'none'"
    attach_options += f", ACCESS_DELEGATION_MODE '{variant.duckdb_delegation}'"
    steps = (
        ("attach", f"ATTACH '{warehouse}' AS lake ({attach_options})"),
        ("create schema", "CREATE SCHEMA IF NOT EXISTS lake.spike"),
        (
            "create table (partitioned)",
            (
                "CREATE TABLE lake.spike.person (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER) "
                "PARTITIONED BY (org)"
            ),
        ),
        ("insert", f"INSERT INTO lake.spike.person VALUES {SEED_ROWS}"),  # noqa: S608 - fixed spike values
        (
            "merge into",
            (
                f"MERGE INTO lake.spike.person AS t USING (VALUES {MERGE_ROWS}) AS s(person_id, org, name, scale) "
                "ON t.person_id = s.person_id "
                "WHEN MATCHED THEN UPDATE SET scale = s.scale "
                "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
            ),
        ),
        ("delete", "DELETE FROM lake.spike.person WHERE person_id = 2"),
    )
    for operation, sql in steps:
        try:
            con.execute(sql)
        except duckdb.Error as err:
            record(operation, "faalt", short(str(err)))
            return results
        record(operation, "werkt", "")
    try:
        row = con.execute("SELECT count(*), sum(scale) FROM lake.spike.person").fetchone()
    except duckdb.Error as err:
        record("lezen (DuckDB)", "faalt", short(str(err)))
        return results
    expected = (EXPECTED_COUNT, EXPECTED_SCALE_SUM)
    status: Status = "werkt" if row == expected else "faalt"
    record("lezen (DuckDB)", status, f"count, sum = {row}, verwacht {expected}")
    return results


def pyiceberg_properties(base_url: str, target: Target, variant: Variant, warehouse: str) -> dict[str, str]:
    """Return the PyIceberg catalog properties of the variant.

    The remote-signing variant uses the fsspec FileIO with the signer of the catalog.
    The own-keys variant passes the keys of the target. The STS variant takes vended credentials.
    """
    properties: dict[str, str] = {"uri": f"{base_url}/catalog", "warehouse": warehouse}
    if variant.name == "remote-signing":
        properties["py-io-impl"] = "pyiceberg.io.fsspec.FsspecFileIO"
    elif variant.name == "eigen-sleutels":
        properties |= {
            "py-io-impl": "pyiceberg.io.pyarrow.PyArrowFileIO",
            "s3.endpoint": target.endpoint,
            "s3.region": target.region,
            "s3.access-key-id": target.access_key_id,
            "s3.secret-access-key": target.secret_access_key,
            "s3.force-virtual-addressing": str(not target.path_style).lower(),
            "header.X-Iceberg-Access-Delegation": "",
        }
    return properties


def run_pyiceberg(base_url: str, target: Target, variant: Variant, warehouse: str) -> list[Result]:
    """Read the table with PyIceberg, as the second engine.

    In the remote-signing variant PyIceberg first appends the expected end state,
    because DuckDB cannot write there. DuckDB then reads that snapshot once more.
    """
    results: list[Result] = []

    def record(operation: str, status: Status, detail: str) -> None:
        results.append(Result(target.name, variant.name, operation, status, detail))

    try:
        catalog = load_catalog("spike", **pyiceberg_properties(base_url, target, variant, warehouse))
        table = catalog.load_table("spike.person")
        if variant.name == "remote-signing":
            table.append(pa.Table.from_pylist(END_STATE, schema=table.schema().as_arrow()))
            record("schrijven (PyIceberg)", "werkt", "append van de eindstand")
            table = catalog.load_table("spike.person")
        arrow = table.scan().to_arrow()
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the second engine
        record("lezen (PyIceberg)", "faalt", short(f"{type(err).__name__}: {err}"))
        return results
    count = arrow.num_rows
    scale_sum = sum(arrow.column("scale").to_pylist())
    ok = (count, scale_sum) == (EXPECTED_COUNT, EXPECTED_SCALE_SUM)
    detail = f"count, sum = ({count}, {scale_sum}), snapshots = {len(table.snapshots())}"
    record("lezen (PyIceberg)", "werkt" if ok else "faalt", detail)
    return results


def read_with_duckdb(base_url: str, target: Target, warehouse: str) -> Result:
    """Read the table in DuckDB with vended credentials, after PyIceberg wrote it."""
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    try:
        con.execute(
            f"ATTACH '{warehouse}' AS lake (TYPE iceberg, ENDPOINT '{base_url}/catalog', AUTHORIZATION_TYPE 'none')"
        )
        row = con.execute("SELECT count(*), sum(scale) FROM lake.spike.person").fetchone()
    except duckdb.Error as err:
        return Result(target.name, "remote-signing", "lezen (DuckDB, na PyIceberg)", "faalt", short(str(err)))
    return Result(target.name, "remote-signing", "lezen (DuckDB, na PyIceberg)", "werkt", f"count, sum = {row}")


def main(target_name: str) -> int:
    """Run every variant against the target and log the results.

    Returns:
        0, also when an operation fails: a failure is a spike result.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    base_url = os.environ["LAKEKEEPER_URL"]
    target = read_target(target_name)
    run_id = time.strftime("%H%M%S")
    logger.info("duckdb %s", duckdb.__version__)
    if target.name == "local":
        ensure_local_bucket(target)
    status, text = post_json(f"{base_url}/management/v1/bootstrap", {"accept-terms-of-use": True})
    logger.info("bootstrap HTTP %s %s", status, short(text))
    for variant in VARIANTS:
        warehouse, created = create_warehouse(base_url, target, variant, run_id)
        results = [created]
        if created.status == "werkt":
            results += run_duckdb(base_url, target, variant, warehouse)
            results += run_pyiceberg(base_url, target, variant, warehouse)
            if variant.name == "remote-signing":
                results.append(read_with_duckdb(base_url, target, warehouse))
        for result in results:
            logger.info("RESULT %s", json.dumps(asdict(result), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
