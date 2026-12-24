# SPDX-License-Identifier: MPL-2.0
"""Unity Catalog spike (#249): DuckDB, deltalake and PyIceberg against Unity Catalog OSS on S3.

Logs one JSON line per result, prefixed with ``RESULT``. Usage:
``python spike.py zitadel-project`` prints the id of the Zitadel project of the spike;
``python spike.py run local`` or ``python spike.py run ovh`` runs every variant against a target.
"""

import base64
import json
import logging
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from importlib.metadata import version
from os import environ
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import duckdb
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake
from pyarrow import fs
from pyiceberg.catalog import load_catalog

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

ZITADEL_URL = "http://zitadel:8080"
ZITADEL_PROJECT = "unity-spike"
ZITADEL_PAT = Path("/zitadel-pat/admin.pat")
UC_API = "/api/2.1/unity-catalog"
UC_CONTROL = "/api/1.0/unity-control"
ERROR_LENGTH = 400
PREFIX = "unity-spike"
SCHEMA = "spike"
EMAIL_DOMAIN = "unity-spike.example"
TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"  # noqa: S105 - an OAuth URN, no secret
ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"  # noqa: S105 - an OAuth URN, no secret
# The servers without authorization accept any bearer token; DuckDB needs one in its secret.
NO_AUTH_TOKEN = "spike-auth-disabled"  # noqa: S105 - a placeholder, no secret

PERSON_SCHEMA = pa.schema(
    [("person_id", pa.int64()), ("org", pa.string()), ("name", pa.string()), ("scale", pa.int32())]
)
SEED = [
    {"person_id": 1, "org": "ORG-ICT", "name": "Ada", "scale": 10},
    {"person_id": 2, "org": "ORG-ICT", "name": "Bas", "scale": 11},
    {"person_id": 3, "org": "ORG-FIN", "name": "Cor", "scale": 9},
    {"person_id": 4, "org": "ORG-HRM", "name": "Dee", "scale": 12},
]
UC_COLUMNS = [
    ("person_id", "long", "LONG", "bigint"),
    ("org", "string", "STRING", "string"),
    ("name", "string", "STRING", "string"),
    ("scale", "integer", "INT", "int"),
]
SEED_SQL = "(1, 'ORG-ICT', 'Ada', 10), (2, 'ORG-ICT', 'Bas', 11), (3, 'ORG-FIN', 'Cor', 9), (4, 'ORG-HRM', 'Dee', 12)"
MERGE_SQL = "(3, 'ORG-FIN', 'Cor', 10), (5, 'ORG-HRM', 'Eef', 8)"
# Seed, then the merge (person 3 to scale 10, person 5 added), then the delete of person 2.
ICEBERG_END = (4, 40)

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
    path_style: bool


@dataclass(frozen=True)
class Variant:
    """How Unity Catalog reaches the storage and what it gives the engines."""

    name: str
    server: str
    role_arn: bool


@dataclass(frozen=True)
class Result:
    """Outcome of one operation in one variant."""

    target: str
    variant: str
    question: str
    operation: str
    status: Status
    detail: str


@dataclass(frozen=True)
class Lake:
    """The catalog, schema and storage prefix that one variant uses."""

    catalog: str
    root: str


VARIANTS = (
    Variant("endpoint-only", server="uc-endpoint", role_arn=False),
    Variant("static-key", server="uc-static", role_arn=False),
    Variant("sts", server="uc-endpoint", role_arn=True),
)


class Recorder:
    """Collects results of one variant and logs each one at once."""

    def __init__(self, target: str, variant: str) -> None:
        """Store the target and variant names."""
        self.target = target
        self.variant = variant

    def __call__(self, question: str, operation: str, status: Status, detail: str = "") -> None:
        """Log one result."""
        result = Result(self.target, self.variant, question, operation, status, short(detail))
        logger.info("RESULT %s", json.dumps(asdict(result), ensure_ascii=False))


def short(text: str) -> str:
    """Return the text on one line, cut to the error length."""
    return " ".join(str(text).split())[:ERROR_LENGTH]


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
            region="us-east-1",
            access_key_id=environ["UNITY_SPIKE_LOCAL_S3_ACCESS_KEY_ID"],
            secret_access_key=environ["UNITY_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY"],
            path_style=True,
        )
    if name == "ovh":
        return Target(
            name="ovh",
            bucket=environ["ICEBERG_SPIKE_S3_BUCKET"],
            endpoint=environ["ICEBERG_SPIKE_S3_ENDPOINT"],
            region=environ["ICEBERG_SPIKE_S3_REGION"],
            access_key_id=environ["ICEBERG_SPIKE_S3_ACCESS_KEY_ID"],
            secret_access_key=environ["ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY"],
            path_style=False,
        )
    msg = f"Unknown target {name!r}, expected 'local' or 'ovh'"
    raise ValueError(msg)


def http(
    method: str,
    url: str,
    body: dict[str, object] | None = None,
    token: str | None = None,
    form: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Send one HTTP request and return the status and the response text."""
    headers: dict[str, str] = {}
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 - spike network
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def ok(status: int) -> bool:
    """Return whether an HTTP status is a success."""
    return status < 300  # noqa: PLR2004 - HTTP status class


def s3_filesystem(target: Target) -> fs.S3FileSystem:
    """Return a PyArrow S3 file system with the own key of the target."""
    return fs.S3FileSystem(
        access_key=target.access_key_id,
        secret_key=target.secret_access_key,
        endpoint_override=target.endpoint,
        region=target.region,
        force_virtual_addressing=not target.path_style,
        allow_bucket_creation=True,
    )


def delta_endpoint_options(target: Target) -> dict[str, str]:
    """Return the deltalake storage options for the endpoint, without keys."""
    options = {
        "AWS_ENDPOINT_URL": target.endpoint,
        "AWS_REGION": target.region,
        "aws_conditional_put": "etag",
        # object_store wants the bucket in a virtual-hosted endpoint; path style works on both targets.
        "aws_virtual_hosted_style_request": "false",
    }
    if target.endpoint.startswith("http://"):
        options["AWS_ALLOW_HTTP"] = "true"
    return options


def delta_own_key_options(target: Target) -> dict[str, str]:
    """Return the deltalake storage options with the own key of the target."""
    return delta_endpoint_options(target) | {
        "AWS_ACCESS_KEY_ID": target.access_key_id,
        "AWS_SECRET_ACCESS_KEY": target.secret_access_key,
    }


def duckdb_endpoint_settings(con: duckdb.DuckDBPyConnection, target: Target) -> None:
    """Set the S3 endpoint as a DuckDB setting, so vended keys without an endpoint reach the target.

    Delta tables in DuckDB go through delta-kernel, whose object store wants path style
    for an endpoint without the bucket in it, as deltalake does.
    """
    host = target.endpoint.split("://", 1)[1]
    con.execute("SET s3_endpoint = ?", [host])
    con.execute("SET s3_region = ?", [target.region])
    con.execute("SET s3_url_style = ?", ["path"])
    con.execute("SET s3_use_ssl = ?", [target.endpoint.startswith("https://")])


def duckdb_own_secret(
    con: duckdb.DuckDBPyConnection, target: Target, scope: str | None = None, *, path_style: bool = True
) -> None:
    """Create a DuckDB S3 secret with the own key of the target, scoped to the bucket or a given path."""
    host = target.endpoint.split("://", 1)[1]
    con.execute(
        "CREATE SECRET own_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?, SCOPE ?)",
        [
            target.access_key_id,
            target.secret_access_key,
            target.region,
            host,
            "path" if path_style else "vhost",
            target.endpoint.startswith("https://"),
            scope or f"s3://{target.bucket}/",
        ],
    )


def uc_connection(
    base_url: str, token: str, target: Target, lake: Lake, *, read_only: bool = False
) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with the catalog of the variant attached as ``uc``."""
    con = duckdb.connect()
    con.execute("INSTALL unity_catalog; LOAD unity_catalog; INSTALL httpfs; LOAD httpfs;")
    con.execute(
        "CREATE SECRET uc (TYPE unity_catalog, TOKEN ?, ENDPOINT ?, AWS_REGION ?)", [token, base_url, target.region]
    )
    con.execute(
        f"ATTACH '{lake.catalog}' AS uc (TYPE unity_catalog, SECRET uc, DEFAULT_SCHEMA '{SCHEMA}', READ_ONLY {str(read_only).lower()})"
    )
    return con


def count_and_sum(con: duckdb.DuckDBPyConnection, table: str) -> tuple[int, int]:
    """Return the row count and the sum of ``scale`` of a table in DuckDB."""
    row = con.execute(f"SELECT count(*), sum(scale) FROM {table}").fetchone()  # noqa: S608 - fixed spike names
    if row is None:
        msg = f"No row from {table}"
        raise RuntimeError(msg)
    return int(row[0]), int(row[1] or 0)


def arrow_count_and_sum(table: pa.Table) -> tuple[int, int]:
    """Return the row count and the sum of ``scale`` of an Arrow table."""
    return table.num_rows, sum(v or 0 for v in table.column("scale").to_pylist())


def setup_lake(base_url: str, token: str, target: Target, variant: Variant, run_id: str) -> tuple[Lake | None, str]:
    """Create the credential, external location, catalog and schema of a variant.

    Returns:
        The lake, or None and the error of the first call that failed.
    """
    name = f"{target.name}_{variant.name.replace('-', '_')}_{run_id}"
    root = f"s3://{target.bucket}/{PREFIX}/{run_id}/{variant.name}"
    key: dict[str, object] = {
        "access_key_id": target.access_key_id,
        "secret_access_key": target.secret_access_key,
    }
    if variant.role_arn:
        key["role_arn"] = "arn:aws:iam:::role/uc-tables"
    calls: list[tuple[str, dict[str, object]]] = [
        ("credentials", {"name": f"cred_{name}", "purpose": "STORAGE", "s3_compatible_access_key": key}),
        (
            "external-locations",
            {
                "name": f"loc_{name}",
                "url": root,
                "credential_name": f"cred_{name}",
                "endpoint": target.endpoint,
                "path_style_access": target.path_style,
            },
        ),
        ("catalogs", {"name": name, "storage_root": f"{root}/managed"}),
        ("schemas", {"name": SCHEMA, "catalog_name": name}),
    ]
    for path, body in calls:
        status, text = http("POST", f"{base_url}{UC_API}/{path}", body, token)
        if not ok(status):
            return None, f"POST {path}: HTTP {status} {text}"
    return Lake(catalog=name, root=root), ""


def write_seed(target: Target, location: str) -> None:
    """Write the seed rows as a new Delta table with the own key, partitioned by org."""
    write_deltalake(
        location,
        pa.Table.from_pylist(SEED, schema=PERSON_SCHEMA),
        partition_by=["org"],
        storage_options=delta_own_key_options(target),
    )


def register_table(base_url: str, token: str, lake: Lake, table: str, location: str) -> tuple[int, str]:
    """Register an existing Delta table as an external table in Unity Catalog."""
    columns = [
        {
            "name": name,
            "type_text": text,
            "type_name": type_name,
            "type_json": json.dumps({"name": name, "type": spark, "nullable": True, "metadata": {}}),
            "position": position,
            "nullable": True,
            "partition_index": 0 if name == "org" else None,
        }
        for position, (name, spark, type_name, text) in enumerate(UC_COLUMNS)
    ]
    body: dict[str, object] = {
        "name": table,
        "catalog_name": lake.catalog,
        "schema_name": SCHEMA,
        "table_type": "EXTERNAL",
        "data_source_format": "DELTA",
        "columns": columns,
        "storage_location": location,
    }
    return http("POST", f"{base_url}{UC_API}/tables", body, token)


def describe_vend(base_url: str, token: str, full_name: str, operation: str, target: Target) -> tuple[int, str]:
    """Ask temporary table credentials and describe them without any secret value."""
    status, text = http("GET", f"{base_url}{UC_API}/tables/{full_name}", token=token)
    if not ok(status):
        return status, f"GET table: HTTP {status} {text}"
    table_id = json.loads(text)["table_id"]
    body: dict[str, object] = {"table_id": table_id, "operation": operation}
    status, text = http("POST", f"{base_url}{UC_API}/temporary-table-credentials", body, token)
    if not ok(status):
        return status, f"HTTP {status} {text}"
    vend = json.loads(text)
    aws = vend.get("aws_temp_credentials") or {}
    settings = (vend.get("external_location_settings") or {}).get("s3_compatible") or {}
    expires = vend.get("expiration_time")
    lifetime = round((expires / 1000 - time.time()) / 60) if expires else None
    description = {
        "keys": bool(aws.get("access_key_id")),
        "same_key_as_storage": aws.get("access_key_id") == target.access_key_id,
        "session_token": bool(aws.get("session_token")),
        "endpoint": settings.get("endpoint"),
        "path_style": settings.get("path_style_access"),
        "minutes_valid": lifetime,
    }
    if aws.get("access_key_id") and operation == "READ":
        description |= probe_scope(target, aws, vend.get("url") or "")
    return status, json.dumps(description)


def probe_scope(target: Target, aws: dict[str, str], table_url: str) -> dict[str, str]:
    """Try the vended READ keys outside the table and for a write inside it."""
    s3 = fs.S3FileSystem(
        access_key=aws["access_key_id"],
        secret_key=aws["secret_access_key"],
        session_token=aws.get("session_token") or None,
        endpoint_override=target.endpoint,
        region=target.region,
        force_virtual_addressing=not target.path_style,
    )
    table_path = table_url.removeprefix("s3://").rstrip("/")
    outside = f"{target.bucket}/{PREFIX}/"
    result: dict[str, str] = {}
    try:
        s3.get_file_info(fs.FileSelector(outside, recursive=False))
        result["list_outside_table"] = "toegestaan"
    except OSError as err:
        result["list_outside_table"] = f"geweigerd: {short(str(err))[:120]}"
    try:
        with s3.open_output_stream(f"{table_path}/probe-read-key.txt") as stream:
            stream.write(b"probe")
        result["write_with_read_key"] = "toegestaan"
    except OSError as err:
        result["write_with_read_key"] = f"geweigerd: {short(str(err))[:120]}"
    return result


def run_duckdb_delta(base_url: str, token: str, target: Target, lake: Lake, record: Recorder) -> None:
    """Read and insert the Delta table through the catalog in DuckDB, first without and then with an own key."""
    question = "1 Delta"
    # The vended secret is scoped to the table location; a scope one character longer wins from it.
    modes = (
        ("alleen catalogus", None),
        ("eigen sleutel", f"s3://{target.bucket}/"),
        ("eigen sleutel op het tabelpad", f"{lake.root}/person/"),
    )
    for mode, scope in modes:
        try:
            con = uc_connection(base_url, token, target, lake)
            duckdb_endpoint_settings(con, target)
            if scope is not None:
                duckdb_own_secret(con, target, scope)
            before = count_and_sum(con, f"uc.{SCHEMA}.person")
            record(question, f"DuckDB lezen ({mode})", "werkt", f"count, sum = {before}")
            con.execute(f"INSERT INTO uc.{SCHEMA}.person VALUES (6, 'ORG-FIN', 'Fee', 7)")  # noqa: S608 - fixed spike names
            after = count_and_sum(con, f"uc.{SCHEMA}.person")
            record(question, f"DuckDB INSERT ({mode})", "werkt", f"count, sum = {after}")
        except duckdb.Error as err:
            record(question, f"DuckDB ({mode})", "faalt", str(err))
            continue
        for operation, sql in (
            ("DuckDB DELETE", f"DELETE FROM uc.{SCHEMA}.person WHERE person_id = 6"),  # noqa: S608 - fixed spike names
            (
                "DuckDB CREATE TABLE AS (managed)",
                f"CREATE TABLE uc.{SCHEMA}.person_managed AS SELECT * FROM uc.{SCHEMA}.person",  # noqa: S608 - fixed spike names
            ),
        ):
            try:
                con.execute(sql)
                detail = ""
                if "managed" in operation:
                    detail = f"count, sum = {count_and_sum(con, f'uc.{SCHEMA}.person_managed')}"
                record(question, f"{operation} ({mode})", "werkt", detail)
            except duckdb.Error as err:
                record(question, f"{operation} ({mode})", "faalt", str(err))
        return


def run_deltalake_uc(base_url: str, token: str, target: Target, lake: Lake, record: Recorder) -> None:
    """Read, append, merge and delete the Delta table through ``uc://`` in deltalake."""
    question = "1 Delta"
    options = {
        "unity_workspace_url": base_url,
        "unity_access_token": token,
        "unity_allow_http_url": "true",
    } | delta_endpoint_options(target)
    uri = f"uc://{lake.catalog}.{SCHEMA}.person"
    try:
        table = DeltaTable(uri, storage_options=options)
        record(
            question,
            "deltalake lezen (uc://)",
            "werkt",
            f"count, sum = {arrow_count_and_sum(table.to_pyarrow_table())}",
        )
        write_deltalake(
            table,
            pa.Table.from_pylist([{"person_id": 7, "org": "ORG-ICT", "name": "Gus", "scale": 6}], schema=PERSON_SCHEMA),
            mode="append",
        )
        table = DeltaTable(uri, storage_options=options)
        record(
            question,
            "deltalake append (uc://)",
            "werkt",
            f"count, sum = {arrow_count_and_sum(table.to_pyarrow_table())}",
        )
        source = pa.Table.from_pylist(
            [{"person_id": 3, "org": "ORG-FIN", "name": "Cor", "scale": 10}], schema=PERSON_SCHEMA
        )
        (
            table.merge(source, predicate="t.person_id = s.person_id", source_alias="s", target_alias="t")
            .when_matched_update({"scale": "s.scale"})
            .when_not_matched_insert_all()
            .execute()
        )
        table.delete("person_id = 2")
        table = DeltaTable(uri, storage_options=options)
        record(
            question,
            "deltalake MERGE en DELETE (uc://)",
            "werkt",
            f"count, sum = {arrow_count_and_sum(table.to_pyarrow_table())}, versie {table.version()}",
        )
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the engine
        record(question, "deltalake (uc://)", "faalt", f"{type(err).__name__}: {err}")


def run_iceberg(base_url: str, target: Target, lake: Lake, record: Recorder, variant: Variant) -> None:
    """Load the Delta table through the Iceberg REST API, then write a native Iceberg table."""
    token = NO_AUTH_TOKEN
    question = "2 Iceberg REST"
    iceberg = f"{base_url}{UC_API}/iceberg"
    status, text = http("GET", f"{iceberg}/v1/catalogs/{lake.catalog}/namespaces/{SCHEMA}/tables/person", token=token)
    record(question, "Delta-tabel laden via Iceberg REST", "werkt" if ok(status) else "faalt", f"HTTP {status} {text}")
    delegation = "none" if variant.name == "endpoint-only" else "vended_credentials"
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    if delegation == "none":
        duckdb_own_secret(con, target, path_style=target.path_style)
    steps = (
        (
            "attach",
            (
                f"ATTACH '{lake.catalog}' AS ice (TYPE iceberg, ENDPOINT '{iceberg}', TOKEN '{token}', "
                f"ACCESS_DELEGATION_MODE '{delegation}')"
            ),
        ),
        (
            "create table",
            f"CREATE TABLE ice.{SCHEMA}.person_ice (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER)",
        ),
        ("insert", f"INSERT INTO ice.{SCHEMA}.person_ice VALUES {SEED_SQL}"),  # noqa: S608 - fixed spike values
        (
            "merge into",
            (
                f"MERGE INTO ice.{SCHEMA}.person_ice AS t USING (VALUES {MERGE_SQL}) AS s(person_id, org, name, scale) "
                "ON t.person_id = s.person_id WHEN MATCHED THEN UPDATE SET scale = s.scale "
                "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
            ),
        ),
        ("delete", f"DELETE FROM ice.{SCHEMA}.person_ice WHERE person_id = 2"),  # noqa: S608 - fixed spike names
    )
    label = "eigen sleutel" if delegation == "none" else "vended credentials"
    for operation, sql in steps:
        try:
            con.execute(sql)
        except duckdb.Error as err:
            record(question, f"DuckDB iceberg {operation} ({label})", "faalt", str(err))
            return
        record(question, f"DuckDB iceberg {operation} ({label})", "werkt")
    try:
        result = count_and_sum(con, f"ice.{SCHEMA}.person_ice")
        record(
            question, "DuckDB iceberg lezen", "werkt" if result == ICEBERG_END else "faalt", f"count, sum = {result}"
        )
    except duckdb.Error as err:
        record(question, "DuckDB iceberg lezen", "faalt", str(err))
    properties: dict[str, str] = {"uri": iceberg, "warehouse": lake.catalog, "token": token}
    properties["py-io-impl"] = "pyiceberg.io.pyarrow.PyArrowFileIO"
    if delegation == "none":
        properties |= {
            "s3.endpoint": target.endpoint,
            "s3.region": target.region,
            "s3.access-key-id": target.access_key_id,
            "s3.secret-access-key": target.secret_access_key,
            "s3.force-virtual-addressing": str(not target.path_style).lower(),
        }
    try:
        table = load_catalog("uc", **properties).load_table(f"{SCHEMA}.person_ice")
        result = arrow_count_and_sum(table.scan().to_arrow())
        status_text: Status = "werkt" if result == ICEBERG_END else "faalt"
        record(
            question,
            f"PyIceberg lezen ({label})",
            status_text,
            f"count, sum = {result}, snapshots = {len(table.snapshots())}",
        )
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the second engine
        record(question, f"PyIceberg lezen ({label})", "faalt", f"{type(err).__name__}: {err}")


def run_variant(target: Target, variant: Variant, run_id: str) -> None:
    """Run questions 1, 2 and 4 for one variant."""
    record = Recorder(target.name, variant.name)
    base_url = f"http://{variant.server}:8080"
    token = NO_AUTH_TOKEN
    lake, error = setup_lake(base_url, token, target, variant, run_id)
    if lake is None:
        record("1 Delta", "catalogus, credential en external location", "faalt", error)
        return
    record("1 Delta", "catalogus, credential en external location", "werkt")
    location = f"{lake.root}/person"
    try:
        write_seed(target, location)
        record("1 Delta", "deltalake schrijft seed (eigen sleutel)", "werkt", "4 rijen, partitie org")
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the engine
        record("1 Delta", "deltalake schrijft seed (eigen sleutel)", "faalt", f"{type(err).__name__}: {err}")
        return
    status, text = register_table(base_url, token, lake, "person", location)
    record(
        "1 Delta",
        "Delta-tabel registreren",
        "werkt" if ok(status) else "faalt",
        f"HTTP {status} {'' if ok(status) else text}",
    )
    if not ok(status):
        return
    for operation in ("READ", "READ_WRITE"):
        status, detail = describe_vend(base_url, token, f"{lake.catalog}.{SCHEMA}.person", operation, target)
        record("4 tijdelijke toegang", f"credentials {operation}", "info" if ok(status) else "faalt", detail)
    run_duckdb_delta(base_url, token, target, lake, record)
    run_deltalake_uc(base_url, token, target, lake, record)
    run_iceberg(base_url, target, lake, record, variant)


def zitadel_admin(method: str, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, object]]:
    """Call the Zitadel management API with the PAT of the spike admin."""
    status, text = http(method, f"{ZITADEL_URL}{path}", body, ZITADEL_PAT.read_text().strip())
    return status, json.loads(text) if text else {}


def zitadel_project() -> str:
    """Return the id of the spike project in Zitadel, and create it when it is missing."""
    _, found = zitadel_admin(
        "POST", "/management/v1/projects/_search", {"queries": [{"nameQuery": {"name": ZITADEL_PROJECT, "method": 0}}]}
    )
    projects = found.get("result") or []
    if isinstance(projects, list) and projects:
        return str(projects[0]["id"])
    status, created = zitadel_admin("POST", "/management/v1/projects", {"name": ZITADEL_PROJECT})
    if not ok(status):
        msg = f"Zitadel project: HTTP {status} {created}"
        raise RuntimeError(msg)
    return str(created["id"])


def zitadel_machine(username: str) -> tuple[str, str]:
    """Create a machine user with a JWT access token, and return its client id and a new secret."""
    body: dict[str, object] = {"userName": username, "name": username, "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
    status, created = zitadel_admin("POST", "/management/v1/users/machine", body)
    if ok(status):
        user_id = str(created["userId"])
    else:
        _, found = zitadel_admin(
            "POST",
            "/management/v1/users/_search",
            {"queries": [{"userNameQuery": {"userName": username, "method": 0}}]},
        )
        user_id = str(found["result"][0]["id"])  # type: ignore[index]
    status, secret = zitadel_admin("PUT", f"/management/v1/users/{user_id}/secret", {})
    if not ok(status):
        msg = f"Zitadel secret for {username}: HTTP {status}"
        raise RuntimeError(msg)
    return str(secret["clientId"]), str(secret["clientSecret"])


def zitadel_token(client_id: str, client_secret: str, scope: str) -> tuple[int, str]:
    """Get an access token with the client credentials grant."""
    basic = base64.b64encode(f"{urllib.parse.quote(client_id)}:{urllib.parse.quote(client_secret)}".encode()).decode()
    request = urllib.request.Request(  # noqa: S310 - spike network
        f"{ZITADEL_URL}/oauth/v2/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": scope}).encode(),
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, json.loads(response.read())["access_token"]
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def exchange(base_url: str, subject: str) -> tuple[int, str]:
    """Exchange a Zitadel access token for a Unity Catalog token."""
    form = {
        "grant_type": TOKEN_EXCHANGE,
        "requested_token_type": ACCESS_TOKEN_TYPE,
        "subject_token_type": ACCESS_TOKEN_TYPE,
        "subject_token": subject,
    }
    status, text = http("POST", f"{base_url}{UC_CONTROL}/auth/tokens", form=form)
    if ok(status):
        return status, str(json.loads(text)["access_token"])
    return status, text


def grant(base_url: str, admin: str, securable: str, full_name: str, change: tuple[str, list[str]]) -> tuple[int, str]:
    """Add privileges for one principal on one securable."""
    principal, privileges = change
    body: dict[str, object] = {"changes": [{"principal": principal, "add": privileges}]}
    return http("PATCH", f"{base_url}{UC_API}/permissions/{securable}/{full_name}", body, admin)


def try_duckdb(client: tuple[str, str], target: Target, lake: Lake, sql: str, *, read_only: bool = False) -> str:
    """Run one statement through the catalog with an own key, and return the outcome as text.

    Args:
        client: The base URL of the Unity Catalog server and the token of the caller.
        target: The storage target.
        lake: The catalog of the run.
        sql: The statement.
        read_only: Whether DuckDB attaches the catalog read-only.
    """
    base_url, token = client
    try:
        con = uc_connection(base_url, token, target, lake, read_only=read_only)
        duckdb_endpoint_settings(con, target)
        duckdb_own_secret(con, target)
        rows = con.execute(sql).fetchall()
    except duckdb.Error as err:
        return f"fout: {short(str(err))}"
    return f"ok: {rows}"


def run_auth(target: Target, run_id: str) -> None:
    """Question 3: login through Zitadel and privileges per table."""
    record = Recorder(target.name, "auth")
    question = "3 OIDC en rechten"
    base_url = "http://uc-auth:8080"
    admin = environ["UNITY_SPIKE_UC_ADMIN_TOKEN"]
    project = zitadel_project()
    reader_id, reader_secret = zitadel_machine("uc-reader")
    none_id, none_secret = zitadel_machine("uc-none")
    scope = f"openid urn:zitadel:iam:org:project:id:{project}:aud"
    status, reader_jwt = zitadel_token(reader_id, reader_secret, scope)
    record(question, "Zitadel-token (client credentials)", "werkt" if ok(status) else "faalt", f"HTTP {status}")
    if not ok(status):
        return
    claims = json.loads(base64.urlsafe_b64decode(reader_jwt.split(".")[1] + "=="))
    record(
        question,
        "claims Zitadel-token",
        "info",
        json.dumps({k: claims.get(k) for k in ("iss", "aud", "client_id", "azp", "email")}),
    )
    status, text = http("GET", f"{base_url}{UC_API}/catalogs", token=reader_jwt)
    record(question, "Zitadel-token direct op de API", "info", f"HTTP {status} {text}")
    status, text = exchange(base_url, reader_jwt)
    record(
        question,
        "token-exchange zonder UC-gebruiker",
        "info",
        f"HTTP {status} {text if not ok(status) else 'token uitgegeven'}",
    )
    for name, client_id in (("reader", reader_id), ("none", none_id)):
        body: dict[str, object] = {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": f"{name}@{EMAIL_DOMAIN}",
            "displayName": name,
            "emails": [{"value": f"{name}@{EMAIL_DOMAIN}", "primary": True}],
            "externalId": client_id,
            "active": True,
        }
        status, text = http("POST", f"{base_url}{UC_CONTROL}/scim2/Users", body, admin)
        record(
            question,
            f"SCIM-gebruiker {name} met externalId = client id",
            "werkt" if ok(status) else "faalt",
            f"HTTP {status} {'' if ok(status) else text}",
        )
    status, reader = exchange(base_url, reader_jwt)
    record(
        question,
        "token-exchange reader",
        "werkt" if ok(status) else "faalt",
        f"HTTP {status} {'' if ok(status) else reader}",
    )
    _, wrong_aud = zitadel_token(reader_id, reader_secret, "openid")
    status, text = exchange(base_url, wrong_aud)
    record(
        question,
        "token-exchange zonder audience van het project",
        "werkt" if not ok(status) else "faalt",
        f"HTTP {status} {text if not ok(status) else 'geaccepteerd'}",
    )
    _, none_jwt = zitadel_token(none_id, none_secret, scope)
    status, nobody = exchange(base_url, none_jwt)
    record(question, "token-exchange none", "werkt" if ok(status) else "faalt", f"HTTP {status}")
    if not ok(status):
        return
    lake, error = setup_lake(base_url, admin, target, Variant("auth", "uc-auth", role_arn=False), run_id)
    if lake is None:
        record(question, "catalogus als admin", "faalt", error)
        return
    for table in ("t_open", "t_closed"):
        location = f"{lake.root}/{table}"
        write_seed(target, location)
        status, text = register_table(base_url, admin, lake, table, location)
        record(
            question,
            f"registreren {table} als admin",
            "werkt" if ok(status) else "faalt",
            f"HTTP {status} {'' if ok(status) else text}",
        )
    principal = f"reader@{EMAIL_DOMAIN}"
    for securable, full_name, privileges in (
        ("catalog", lake.catalog, ["USE CATALOG"]),
        ("schema", f"{lake.catalog}.{SCHEMA}", ["USE SCHEMA"]),
        ("table", f"{lake.catalog}.{SCHEMA}.t_open", ["SELECT"]),
    ):
        status, text = grant(base_url, admin, securable, full_name, (principal, privileges))
        record(
            question,
            f"grant {privileges[0]} op {securable}",
            "werkt" if ok(status) else "faalt",
            f"HTTP {status} {'' if ok(status) else text}",
        )
    check_access(base_url, {"reader": reader, "none": nobody}, target, lake, record)


def check_access(base_url: str, tokens: dict[str, str], target: Target, lake: Lake, record: Recorder) -> None:
    """Try what each principal sees and may do on the two tables."""
    question = "3 OIDC en rechten"
    bypass = try_duckdb(
        (base_url, tokens["reader"]),
        target,
        lake,
        f"SELECT count(*) FROM delta_scan('{lake.root}/t_closed')",  # noqa: S608 - fixed spike path
        read_only=True,
    )
    record(question, "reader: eigen sleutel leest t_closed buiten de catalogus om", "info", bypass)
    for who, token in tokens.items():
        status, text = http(
            "GET", f"{base_url}{UC_API}/tables?catalog_name={lake.catalog}&schema_name={SCHEMA}", token=token
        )
        names = [t["name"] for t in json.loads(text).get("tables", [])] if ok(status) else text
        record(question, f"{who}: tabellen zien", "info", f"HTTP {status} {names}")
        for table in ("t_open", "t_closed"):
            for operation in ("READ", "READ_WRITE"):
                status, detail = describe_vend(base_url, token, f"{lake.catalog}.{SCHEMA}.{table}", operation, target)
                record(question, f"{who}: credentials {operation} {table}", "info", f"HTTP {status} {detail}")
            for read_only in (False, True):
                sql = f"SELECT count(*) FROM uc.{SCHEMA}.{table}"  # noqa: S608 - fixed spike names
                result = try_duckdb((base_url, token), target, lake, sql, read_only=read_only)
                record(question, f"{who}: DuckDB SELECT {table} (READ_ONLY {read_only})", "info", result)
        insert = f"INSERT INTO uc.{SCHEMA}.t_open VALUES (9, 'ORG-ICT', 'Ivo', 5)"  # noqa: S608 - fixed spike names
        result = try_duckdb((base_url, token), target, lake, insert)
        record(question, f"{who}: DuckDB INSERT t_open", "info", result)


def remove_prefix(target: Target, run_id: str) -> None:
    """Remove every object that this run wrote under its own prefix."""
    s3 = s3_filesystem(target)
    path = f"{target.bucket}/{PREFIX}/{run_id}"
    try:
        s3.delete_dir(path)
        logger.info("removed s3://%s", path)
    except OSError:
        logger.exception("could not remove s3://%s", path)


def run(target_name: str) -> int:
    """Run every variant and question 3 against the target.

    Returns:
        0, also when an operation fails: a failure is a spike result.
    """
    target = read_target(target_name)
    run_id = time.strftime("%Y%m%d%H%M%S")
    for package in ("duckdb", "deltalake", "pyiceberg", "pyarrow"):
        logger.info("version %s %s", package, version(package))
    status, _ = http("GET", f"http://uc-endpoint:8080{UC_API}/catalogs")
    logger.info("uc-endpoint catalogs HTTP %s", status)
    if target.name == "local":
        s3_filesystem(target).create_dir(target.bucket)
    steps: list[Callable[[], None]] = [lambda v=v: run_variant(target, v, run_id) for v in VARIANTS]
    steps.append(lambda: run_auth(target, run_id))
    try:
        for step in steps:
            step()
    finally:
        if environ.get("UNITY_SPIKE_KEEP") != "1":
            remove_prefix(target, run_id)
    return 0


def main(argv: list[str]) -> int:
    """Dispatch the command line."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    if argv[1:2] == ["zitadel-project"]:
        sys.stdout.write(zitadel_project() + "\n")
        return 0
    if argv[1:2] == ["run"] and len(argv) == 3:  # noqa: PLR2004 - command and target
        return run(argv[2])
    msg = f"Usage: spike.py zitadel-project | spike.py run <local|ovh>, got {argv[1:]}"
    raise SystemExit(msg)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
