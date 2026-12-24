# SPDX-License-Identifier: MPL-2.0
"""Storage access spike (#164): STS, remote signing, a key per layer and DuckLake on OVHcloud.

Usage: ``python spike.py <part>``, with part ``sts``, ``signing``, ``prefix``, ``ducklake``,
``revoked-check``, ``revoked`` or ``clean``. Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import functools
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import TYPE_CHECKING

import boto3
import duckdb
import pyarrow as pa
from botocore.config import Config
from botocore.exceptions import ClientError
from cases import (
    S3_FORBIDDEN,
    PrefixCase,
    Result,
    case_name,
    classify,
    classify_isolation,
    clip,
    empty_refusal,
    is_key_refusal,
    layer_policy_expectations,
    redact,
    result_line,
    revoke_clock,
)
from pyiceberg.catalog import load_catalog

if TYPE_CHECKING:
    from botocore.client import BaseClient
    from cases import Outcome

logger = logging.getLogger(__name__)

LAYERS = ["bronze", "silver", "gold"]
SPIKE_PREFIX = "storage-access-spike"
SESSION_NAME = "srdp-spike"
SESSION_SECONDS = 900
LAKEKEEPER_PROJECT_ID = "00000000-0000-0000-0000-000000000000"
ERROR_LENGTH = 400
HTTP_OK_LIMIT = 300
REVOKE_POLL_SECONDS = 5
DEFAULT_REVOKE_TIMEOUT = 120
DELETE_BATCH = 1000
# Shorter values are not real keys, and replacing them would garble every log line.
MIN_SECRET_LENGTH = 8
SEED_BODY = b"synthetic seed file of the storage access spike\n"
SEED_ROWS = "(1, 'ORG-ICT', 'Ada', 10), (2, 'ORG-ICT', 'Bas', 11), (3, 'ORG-FIN', 'Cor', 9), (4, 'ORG-HRM', 'Dee', 12)"
MERGE_ROWS = "(3, 'ORG-FIN', 'Cor', 10), (5, 'ORG-HRM', 'Eef', 8)"
# Iceberg after merge and the delete of person 2: persons 1, 3, 4 and 5.
ICEBERG_EXPECTED = (4, 10 + 10 + 12 + 8)
# DuckLake after the delete of person 2: persons 1, 3 and 4.
DUCKLAKE_EXPECTED = (3, 10 + 9 + 12)
END_STATE = [
    {"person_id": 1, "org": "ORG-ICT", "name": "Ada", "scale": 10},
    {"person_id": 3, "org": "ORG-FIN", "name": "Cor", "scale": 10},
    {"person_id": 4, "org": "ORG-HRM", "name": "Dee", "scale": 12},
    {"person_id": 5, "org": "ORG-HRM", "name": "Eef", "scale": 8},
]
# RoleArn templates. OVHcloud documents no STS and no RoleArn form, see the note of #164.
ROLE_ARN_FORMS = (
    ("project-role", "arn:aws:iam::{project}:role/{user}"),
    ("accountless-role", "arn:aws:iam:::role/{user}"),
)
NO_DATA_INLINING = "Unsupported option data_inlining_row_limit"
NO_REMOTE_SIGNING = "Unrecognized access mode"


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
    """Return every access key id and secret in the environment of the process."""
    return {
        value
        for name, value in os.environ.items()
        if len(value) >= MIN_SECRET_LENGTH and name.endswith(("_ACCESS_KEY_ID", "_SECRET_ACCESS_KEY"))
    }


def env(name: str) -> str:
    """Return a non-empty environment variable.

    Raises:
        KeyError: If the variable is missing or empty.
    """
    value = os.environ.get(name, "")
    if not value:
        msg = f"{name} is missing or empty, run the spike through just spike-access-run"
        raise KeyError(msg)
    return value


def iceberg_target() -> S3Target:
    """Return the bucket of the Iceberg spike (#94)."""
    return S3Target(env("ICEBERG_SPIKE_S3_BUCKET"), env("ICEBERG_SPIKE_S3_ENDPOINT"), env("ICEBERG_SPIKE_S3_REGION"))


def iceberg_key() -> S3Key:
    """Return the S3 key of the Iceberg spike (#94)."""
    return S3Key(env("ICEBERG_SPIKE_S3_ACCESS_KEY_ID"), env("ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY"))


def access_target() -> S3Target:
    """Return the bucket of this spike."""
    return S3Target(
        env("STORAGE_ACCESS_SPIKE_S3_BUCKET"),
        env("STORAGE_ACCESS_SPIKE_S3_ENDPOINT"),
        env("STORAGE_ACCESS_SPIKE_S3_REGION"),
    )


def access_key(owner: str) -> S3Key:
    """Return the key of ``SEED``, ``REVOKED`` or a layer, such as ``SILVER``."""
    prefix = f"STORAGE_ACCESS_SPIKE_{owner.upper()}"
    return S3Key(env(f"{prefix}_ACCESS_KEY_ID"), env(f"{prefix}_SECRET_ACCESS_KEY"))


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


def short(text: str) -> str:
    """Return the text redacted, on one line and cut to the error length."""
    return clip(text, secret_values(), ERROR_LENGTH)


def describe_client_error(err: ClientError) -> str:
    """Return the HTTP status, ``Error.Code`` and ``Error.Message`` of a boto3 error."""
    status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    error = err.response.get("Error", {})
    return short(f"HTTP {status} {error.get('Code', '')}: {error.get('Message', '')}")


def error_code(err: ClientError) -> str:
    """Return ``Error.Code`` of a boto3 error, or ``HTTP <status>`` when the body has none."""
    code = err.response.get("Error", {}).get("Code", "")
    status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code or f"HTTP {status}"


def describe(err: Exception) -> str:
    """Return the type and the message of any error on one line."""
    if isinstance(err, ClientError):
        return describe_client_error(err)
    return short(f"{type(err).__name__}: {err}")


def emit(result: Result) -> None:
    """Log one result line."""
    logger.info("%s", result_line(result))


def emit_call(part: str, case: str, call: Callable[[], object]) -> bool:
    """Run one call, log ``werkt`` or ``faalt`` with the error, and go on.

    The detail of ``werkt`` is the return value of the call when that is a string.

    Returns:
        True when the call succeeded.
    """
    try:
        value = call()
    except Exception as err:  # noqa: BLE001 - the spike records every failure of a case and goes on
        emit(Result(part, case, "faalt", describe(err)))
        return False
    emit(Result(part, case, "werkt", value if isinstance(value, str) else ""))
    return True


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


# ─── Part sts ─────────────────────────────────────────────────────────────────


def role_arns() -> list[tuple[str, str, str]]:
    """Return the RoleArn forms as (name, template, ARN), with the project and user of #94."""
    project = env("STORAGE_ACCESS_SPIKE_ICEBERG_PROJECT_ID")
    user = env("STORAGE_ACCESS_SPIKE_ICEBERG_USER_ID")
    return [(name, template, template.format(project=project, user=user)) for name, template in ROLE_ARN_FORMS]


def session_policy(bucket: str) -> str:
    """Return an inline session policy limited to the spike prefix of the bucket."""
    return json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["s3:GetObject", "s3:PutObject"],
                    "Resource": [f"arn:aws:s3:::{bucket}/{SPIKE_PREFIX}/*"],
                },
                {
                    "Effect": "Allow",
                    "Action": ["s3:ListBucket"],
                    "Resource": [f"arn:aws:s3:::{bucket}"],
                    "Condition": {"StringLike": {"s3:prefix": [f"{SPIKE_PREFIX}/*"]}},
                },
            ],
        }
    )


def status_of(call: Callable[[], dict[str, object]]) -> str:
    """Run an STS call and return the HTTP status of its response, without its credentials."""
    response = call()
    metadata = response.get("ResponseMetadata")
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
    received = "Credentials" in response
    return f"HTTP {status}" + (", tijdelijke sleutel ontvangen" if received else "")


def keep_raw_bodies(client: "BaseClient") -> list[bytes]:
    """Register a hook that keeps the raw body of every STS response of the client.

    Returns:
        The list that the hook appends each body to.
    """
    bodies: list[bytes] = []

    def keep(response_dict: dict[str, object], **_: object) -> None:
        body = response_dict.get("body")
        bodies.append(body if isinstance(body, bytes) else b"")

    client.meta.events.register("before-parse.sts", keep)
    return bodies


def part_sts(_run_id: str) -> int:
    """Call GetCallerIdentity, GetSessionToken and AssumeRole on the S3 endpoint of #94.

    Returns:
        0, also when a call fails: a failure is a spike result.
    """
    target = iceberg_target()
    key = iceberg_key()
    sts = boto3.client(
        "sts",
        endpoint_url=target.endpoint,
        region_name=target.region,
        aws_access_key_id=key.access_key_id,
        aws_secret_access_key=key.secret_access_key,
        config=Config(retries={"max_attempts": 1, "mode": "standard"}),
    )
    calls: list[tuple[str, Callable[[], dict[str, object]]]] = [
        ("get_caller_identity", sts.get_caller_identity),
        ("get_session_token", functools.partial(sts.get_session_token, DurationSeconds=SESSION_SECONDS)),
    ]
    base = {"RoleSessionName": SESSION_NAME, "DurationSeconds": SESSION_SECONDS}
    for name, template, arn in role_arns():
        calls.append(
            (
                f"assume_role zonder policy, {name} {template}",
                functools.partial(sts.assume_role, RoleArn=arn, **base),
            )
        )
        calls.append(
            (
                f"assume_role met policy op {SPIKE_PREFIX}/*, {name} {template}",
                functools.partial(sts.assume_role, RoleArn=arn, Policy=session_policy(target.bucket), **base),
            )
        )
    bodies = keep_raw_bodies(sts)
    for case, call in calls:
        bodies.clear()
        try:
            detail = status_of(call)
        except ClientError as err:
            # The S3 endpoint answers with an S3 error body, which the STS parser does not read.
            raw = bodies[-1].decode(errors="replace") if bodies else ""
            emit(Result("sts", case, "faalt", short(f"{describe_client_error(err)}; body: {raw}")))
            continue
        except Exception as err:  # noqa: BLE001 - the spike records every failure of a case and goes on
            emit(Result("sts", case, "faalt", describe(err)))
            continue
        emit(Result("sts", case, "werkt", detail))
    return 0


# ─── Part signing ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Variant:
    """How the Lakekeeper warehouse hands out storage access."""

    name: str
    sts_enabled: bool
    role_arn: str | None


def signing_variants() -> list[Variant]:
    """Return remote signing, STS without a role and STS with each RoleArn form."""
    variants = [
        Variant("remote-signing", sts_enabled=False, role_arn=None),
        Variant("sts", sts_enabled=True, role_arn=None),
    ]
    variants += [Variant(f"sts-{name}", sts_enabled=True, role_arn=arn) for name, _, arn in role_arns()]
    return variants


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


def create_warehouse(base_url: str, variant: Variant, run_id: str) -> str | None:
    """Create a warehouse for the variant under the spike prefix of the bucket of #94.

    Returns:
        The warehouse name, or None when Lakekeeper refuses it.
    """
    target = iceberg_target()
    key = iceberg_key()
    name = f"access-{variant.name}-{run_id}"
    profile: dict[str, object] = {
        "type": "s3",
        "bucket": target.bucket,
        "key-prefix": f"{SPIKE_PREFIX}/{run_id}/{variant.name}",
        "endpoint": target.endpoint,
        "region": target.region,
        "path-style-access": False,
        "flavor": "s3-compat",
        "sts-enabled": variant.sts_enabled,
        "remote-signing-enabled": True,
        "allow-object-tagging": True,
    }
    if variant.role_arn is not None:
        profile["sts-role-arn"] = variant.role_arn
    body: dict[str, object] = {
        "warehouse-name": name,
        "project-id": LAKEKEEPER_PROJECT_ID,
        "storage-profile": profile,
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": key.access_key_id,
            "aws-secret-access-key": key.secret_access_key,
        },
        "delete-profile": {"type": "hard"},
    }
    status, text = post_json(f"{base_url}/management/v1/warehouse", body)
    ok = status < HTTP_OK_LIMIT
    emit(Result("signing", f"{variant.name} warehouse", "werkt" if ok else "faalt", f"HTTP {status} {short(text)}"))
    return name if ok else None


def attach_iceberg(con: duckdb.DuckDBPyConnection, base_url: str, variant: Variant, warehouse: str) -> None:
    """Attach the warehouse; remote signing when DuckDB knows the mode, else vended credentials."""
    options = f"TYPE iceberg, ENDPOINT '{base_url}/catalog', AUTHORIZATION_TYPE 'none'"
    attach = f"ATTACH '{warehouse}' AS lake ({options}, ACCESS_DELEGATION_MODE '{{mode}}')"
    if variant.sts_enabled:
        con.execute(attach.format(mode="vended_credentials"))
        return
    try:
        con.execute(attach.format(mode="remote_signing"))
    except duckdb.InvalidInputException as err:
        if NO_REMOTE_SIGNING not in str(err):
            raise
        emit(Result("signing", f"{variant.name} duckdb remote_signing", "faalt", short(str(err))))
        con.execute(attach.format(mode="vended_credentials"))


def run_duckdb(base_url: str, variant: Variant, warehouse: str) -> None:
    """Run the DuckDB steps of #94 in the warehouse: CREATE, INSERT, MERGE INTO, DELETE and a read."""
    case = f"{variant.name} duckdb"
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    steps: list[tuple[str, Callable[[], object]]] = [
        ("attach", functools.partial(attach_iceberg, con, base_url, variant, warehouse)),
        ("create schema", functools.partial(con.execute, "CREATE SCHEMA IF NOT EXISTS lake.spike")),
        (
            "create table (partitioned)",
            functools.partial(
                con.execute,
                "CREATE TABLE lake.spike.person (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER) "
                "PARTITIONED BY (org)",
            ),
        ),
        # SEED_ROWS is a constant of synthetic rows, no input reaches the SQL.
        ("insert", functools.partial(con.execute, f"INSERT INTO lake.spike.person VALUES {SEED_ROWS}")),  # noqa: S608
        (
            "merge into",
            functools.partial(
                con.execute,
                f"MERGE INTO lake.spike.person AS t USING (VALUES {MERGE_ROWS}) AS s(person_id, org, name, scale) "
                "ON t.person_id = s.person_id "
                "WHEN MATCHED THEN UPDATE SET scale = s.scale "
                "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)",
            ),
        ),
        ("delete", functools.partial(con.execute, "DELETE FROM lake.spike.person WHERE person_id = 2")),
    ]
    for step, call in steps:
        if not emit_call("signing", f"{case} {step}", call):
            return
    try:
        row = con.execute("SELECT count(*), sum(scale) FROM lake.spike.person").fetchone()
    except duckdb.Error as err:
        emit(Result("signing", f"{case} lezen", "faalt", short(str(err))))
        return
    outcome: Outcome = "werkt" if row == ICEBERG_EXPECTED else "faalt"
    emit(Result("signing", f"{case} lezen", outcome, f"count, sum = {row}, verwacht {ICEBERG_EXPECTED}"))


def run_pyiceberg(base_url: str, variant: Variant, warehouse: str) -> None:
    """Read the table back with PyIceberg.

    In the remote-signing variant PyIceberg first appends the expected end state through the
    signer of Lakekeeper.
    """
    case = f"{variant.name} pyiceberg"
    properties = {"uri": f"{base_url}/catalog", "warehouse": warehouse}
    if not variant.sts_enabled:
        properties["py-io-impl"] = "pyiceberg.io.fsspec.FsspecFileIO"
    try:
        catalog = load_catalog("spike", **properties)
        table = catalog.load_table("spike.person")
        if not variant.sts_enabled:
            table.append(pa.Table.from_pylist(END_STATE, schema=table.schema().as_arrow()))
            emit(Result("signing", f"{case} schrijven", "werkt", "append van de eindstand"))
            table = catalog.load_table("spike.person")
        arrow = table.scan().to_arrow()
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the second engine
        emit(Result("signing", f"{case} lezen", "faalt", describe(err)))
        return
    found = (arrow.num_rows, sum(arrow.column("scale").to_pylist()))
    outcome: Outcome = "werkt" if found == ICEBERG_EXPECTED else "faalt"
    detail = f"count, sum = {found}, verwacht {ICEBERG_EXPECTED}, snapshots = {len(table.snapshots())}"
    emit(Result("signing", f"{case} lezen", outcome, detail))


def part_signing(run_id: str) -> int:
    """Create a warehouse per variant on the bucket of #94 and run DuckDB and PyIceberg in it.

    Returns:
        0, also when a step fails: a failure is a spike result.
    """
    base_url = env("LAKEKEEPER_URL")
    status, text = post_json(f"{base_url}/management/v1/bootstrap", {"accept-terms-of-use": True})
    logger.info("bootstrap HTTP %s %s", status, short(text))
    for variant in signing_variants():
        warehouse = create_warehouse(base_url, variant, run_id)
        if warehouse is not None:
            run_duckdb(base_url, variant, warehouse)
            run_pyiceberg(base_url, variant, warehouse)
    return 0


# ─── Part prefix ──────────────────────────────────────────────────────────────


def prefix_call(client: "BaseClient", bucket: str, case: PrefixCase, run_id: str) -> None:
    """Run the S3 call of one prefix case; a ClientError tells the case was refused."""
    if case.operation == "get":
        client.get_object(Bucket=bucket, Key=f"{case.target_layer}/seed.txt")["Body"].read()
    elif case.operation == "put":
        probe = f"{case.target_layer}/probe-{run_id}-{case.key_layer}.txt"
        client.put_object(Bucket=bucket, Key=probe, Body=SEED_BODY)
        client.delete_object(Bucket=bucket, Key=probe)
    elif case.target_layer:
        client.list_objects_v2(Bucket=bucket, Prefix=f"{case.target_layer}/")
    else:
        client.list_objects_v2(Bucket=bucket)


def run_prefix_case(client: "BaseClient", bucket: str, case: PrefixCase, run_id: str) -> None:
    """Run one prefix case and log its outcome against the expectation."""
    try:
        prefix_call(client, bucket, case, run_id)
    except ClientError as err:
        result = classify(case, error_code(err))
        emit(Result(result.part, result.case, result.outcome, f"{result.detail}; {describe_client_error(err)}"))
        return
    except Exception as err:  # noqa: BLE001 - the spike records every failure of a case and goes on
        emit(Result("prefix", case_name(case), "faalt", describe(err)))
        return
    emit(classify(case, None))


def duckdb_glob(target: S3Target, key: S3Key, case: PrefixCase) -> None:
    """List a layer prefix with DuckDB glob and the key of the case, and log the outcome."""
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    duckdb_s3_secret(con, target, key)
    name = f"duckdb glob {case.target_layer}/* met {case.key_layer}-sleutel"
    try:
        files = con.execute("SELECT file FROM glob(?)", [f"s3://{target.bucket}/{case.target_layer}/*"]).fetchall()
    except duckdb.Error as err:
        code = "AccessDenied" if S3_FORBIDDEN.search(str(err)) else type(err).__name__
        result = classify(case, code)
        emit(Result("prefix", name, result.outcome, f"{result.detail}; {short(str(err))}"))
        return
    finally:
        con.close()
    result = classify(case, None)
    emit(Result("prefix", name, result.outcome, f"{result.detail}; {len(files)} bestanden"))


def part_prefix(run_id: str) -> int:
    """Seed each layer, run every layer case with boto3, then list two prefixes with DuckDB.

    Returns:
        0, also when a case fails: a failure is a spike result.
    """
    target = access_target()
    seed = s3_client(target, access_key("SEED"))
    for layer in LAYERS:
        emit_call(
            "prefix",
            f"seed {layer}/seed.txt",
            functools.partial(seed.put_object, Bucket=target.bucket, Key=f"{layer}/seed.txt", Body=SEED_BODY),
        )
    clients = {layer: s3_client(target, access_key(layer)) for layer in LAYERS}
    for case in layer_policy_expectations(LAYERS):
        run_prefix_case(clients[case.key_layer], target.bucket, case, run_id)
    for layer in LAYERS:
        whole_bucket = PrefixCase(key_layer=layer, target_layer="", operation="list", allowed=False)
        run_prefix_case(clients[layer], target.bucket, whole_bucket, run_id)
    silver = access_key("SILVER")
    duckdb_glob(target, silver, PrefixCase("silver", "silver", "list", allowed=True))
    duckdb_glob(target, silver, PrefixCase("silver", "bronze", "list", allowed=False))
    return 0


# ─── Part ducklake ────────────────────────────────────────────────────────────


def attach_ducklake(con: duckdb.DuckDBPyConnection, data_path: str) -> None:
    """Attach the local DuckLake catalog with its data on S3, without inlined rows when DuckLake knows the option."""
    attach = "ATTACH 'ducklake:/tmp/spike.ducklake' AS lake (DATA_PATH '{path}'{extra})"
    try:
        con.execute(attach.format(path=data_path, extra=", DATA_INLINING_ROW_LIMIT 0"))
    except duckdb.NotImplementedException as err:
        if NO_DATA_INLINING not in str(err):
            raise
        emit(Result("ducklake", "DATA_INLINING_ROW_LIMIT", "faalt", short(str(err))))
        con.execute(attach.format(path=data_path, extra=""))


def ducklake_connection(target: S3Target, key: S3Key) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with DuckLake and one S3 secret for the key."""
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake; INSTALL httpfs; LOAD httpfs;")
    duckdb_s3_secret(con, target, key)
    return con


def write_with_silver(target: S3Target, data_path: str) -> bool:
    """Create, fill, delete from and read a DuckLake table with the silver key.

    Returns:
        True when every step succeeded.
    """
    con = ducklake_connection(target, access_key("SILVER"))
    try:
        steps: list[tuple[str, Callable[[], object]]] = [
            ("attach", functools.partial(attach_ducklake, con, data_path)),
            (
                "create table",
                functools.partial(
                    con.execute, "CREATE TABLE lake.person (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER)"
                ),
            ),
            # SEED_ROWS is a constant of synthetic rows, no input reaches the SQL.
            ("insert", functools.partial(con.execute, f"INSERT INTO lake.person VALUES {SEED_ROWS}")),  # noqa: S608
            ("delete", functools.partial(con.execute, "DELETE FROM lake.person WHERE person_id = 2")),
        ]
        for step, call in steps:
            if not emit_call("ducklake", f"silver {step}", call):
                return False
        row = con.execute("SELECT count(*), sum(scale) FROM lake.person").fetchone()
        outcome: Outcome = "werkt" if row == DUCKLAKE_EXPECTED else "faalt"
        emit(Result("ducklake", "silver lezen", outcome, f"count, sum = {row}, verwacht {DUCKLAKE_EXPECTED}"))
        return outcome == "werkt"
    finally:
        # DuckDB refuses a second ATTACH of a catalog that another connection still holds.
        con.close()


def check_parquet(target: S3Target, prefix: str) -> bool:
    """Check with the seed key that a Parquet object exists under the prefix.

    Returns:
        True when one exists.
    """
    seed = s3_client(target, access_key("SEED"))
    keys = [item["Key"] for item in seed.list_objects_v2(Bucket=target.bucket, Prefix=prefix).get("Contents", [])]
    parquet = [key for key in keys if key.endswith(".parquet")]
    outcome: Outcome = "werkt" if parquet else "faalt"
    detail = f"{len(parquet)} parquet-bestanden onder {prefix}" if parquet else f"geen datafile onder {prefix}"
    emit(Result("ducklake", "datafile op S3", outcome, detail))
    return bool(parquet)


def read_with_bronze(target: S3Target) -> None:
    """Attach the same catalog with only the bronze key and try the same read."""
    con = ducklake_connection(target, access_key("BRONZE"))
    try:
        con.execute("ATTACH 'ducklake:/tmp/spike.ducklake' AS lake")
        con.execute("SELECT count(*), sum(scale) FROM lake.person").fetchone()
    except duckdb.Error as err:
        emit(classify_isolation(short(f"{type(err).__name__}: {err}")))
        return
    finally:
        con.close()
    emit(classify_isolation(None))


def part_ducklake(run_id: str) -> int:
    """Write DuckLake data under silver/ducklake/ with the silver key, then read it with the bronze key.

    Returns:
        0, also when a step fails: a failure is a spike result.
    """
    target = access_target()
    prefix = f"silver/ducklake/{run_id}/"
    if write_with_silver(target, f"s3://{target.bucket}/{prefix}") and check_parquet(target, prefix):
        read_with_bronze(target)
    return 0


# ─── Parts revoked-check and revoked ──────────────────────────────────────────


def read_bronze_seed(key: S3Key) -> None:
    """Read bronze/seed.txt with the key; raises ClientError when S3 refuses it."""
    target = access_target()
    s3_client(target, key).get_object(Bucket=target.bucket, Key="bronze/seed.txt")["Body"].read()


def part_revoked_check(_run_id: str) -> int:
    """Prove that the old bronze key still reads bronze/seed.txt before it is revoked.

    Returns:
        0 when it reads, 1 when not: the measurement of ``revoked`` then says nothing.
    """
    ok = emit_call(
        "revoked-check",
        "oude sleutel leest bronze/seed.txt",
        functools.partial(read_bronze_seed, access_key("REVOKED")),
    )
    return 0 if ok else 1


def part_revoked(_run_id: str) -> int:
    """Read bronze/seed.txt with the revoked key every 5 seconds until S3 refuses it.

    Returns:
        0, also when the key still reads after the deadline: that is a spike result.
    """
    key = access_key("REVOKED")
    timeout = int(os.environ.get("STORAGE_ACCESS_SPIKE_REVOKE_TIMEOUT") or DEFAULT_REVOKE_TIMEOUT)
    script_start = time.time()
    revoked_at, known = revoke_clock(os.environ.get("STORAGE_ACCESS_SPIKE_REVOKED_AT"), script_start)
    clock = "" if known else "STORAGE_ACCESS_SPIKE_REVOKED_AT ontbreekt, klok vanaf de start van het script; "
    attempts = 0
    while True:
        attempts += 1
        try:
            read_bronze_seed(key)
        except ClientError as err:
            if not is_key_refusal(error_code(err)):
                if time.time() - revoked_at >= timeout:
                    detail = (
                        f"{clock}geen weigering van de sleutel na {time.time() - revoked_at:.0f} s sinds intrekken, "
                        f"{attempts} pogingen, laatste fout {error_code(err)}, grens {timeout} s"
                    )
                    emit(Result("revoked", "ingetrokken sleutel", "faalt", detail))
                    return 0
                time.sleep(REVOKE_POLL_SECONDS)
                continue
            now = time.time()
            detail = (
                f"{clock}geweigerd na {now - revoked_at:.0f} s sinds intrekken en {now - script_start:.0f} s "
                f"sinds de start van het script, {attempts} pogingen, met {error_code(err)}; "
                f"{describe_client_error(err)}"
            )
            emit(Result("revoked", "ingetrokken sleutel", "werkt", detail))
            return 0
        now = time.time()
        if now - revoked_at >= timeout:
            detail = (
                f"{clock}leest nog na {now - revoked_at:.0f} s sinds intrekken en {now - script_start:.0f} s "
                f"sinds de start van het script, {attempts} pogingen, grens {timeout} s"
            )
            emit(Result("revoked", "ingetrokken sleutel", "faalt", detail))
            return 0
        time.sleep(REVOKE_POLL_SECONDS)


# ─── Part clean ───────────────────────────────────────────────────────────────


def listed_objects(client: "BaseClient", bucket: str, prefix: str) -> list[dict[str, str]]:
    """Return every object under the prefix as a delete entry; every version when versioning is on."""
    if client.get_bucket_versioning(Bucket=bucket).get("Status") == "Enabled":
        pages = client.get_paginator("list_object_versions").paginate(Bucket=bucket, Prefix=prefix)
        return [
            {"Key": item["Key"], "VersionId": item["VersionId"]}
            for page in pages
            for item in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
        ]
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
    return [{"Key": item["Key"]} for page in pages for item in page.get("Contents", [])]


def empty_prefix(client: "BaseClient", bucket: str, prefix: str, case: str) -> None:
    """Delete every listed object under the prefix and log how many are left, or the error."""
    try:
        entries = listed_objects(client, bucket, prefix)
        for start in range(0, len(entries), DELETE_BATCH):
            batch = entries[start : start + DELETE_BATCH]
            client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
        left = len(listed_objects(client, bucket, prefix))
    except Exception as err:  # noqa: BLE001 - the spike records the failure and cleans the next bucket
        emit(Result("clean", case, "faalt", describe(err)))
        return
    outcome: Outcome = "werkt" if left == 0 else "faalt"
    emit(Result("clean", case, outcome, f"{len(entries)} verwijderd, {left} over"))


def spike_bucket_set() -> bool:
    """Return True when the bucket of this spike and its seed key are in the environment."""
    names = (
        "STORAGE_ACCESS_SPIKE_S3_BUCKET",
        "STORAGE_ACCESS_SPIKE_S3_ENDPOINT",
        "STORAGE_ACCESS_SPIKE_S3_REGION",
        "STORAGE_ACCESS_SPIKE_SEED_ACCESS_KEY_ID",
        "STORAGE_ACCESS_SPIKE_SEED_SECRET_ACCESS_KEY",
    )
    return all(os.environ.get(name) for name in names)


def part_clean(_run_id: str) -> int:
    """Empty storage-access-spike/ in the bucket of #94, then the whole spike bucket with the seed key.

    Returns:
        0, also when objects are left: that is a spike result.
    """
    target = iceberg_target()
    empty_prefix(s3_client(target, iceberg_key()), target.bucket, f"{SPIKE_PREFIX}/", f"#94 {SPIKE_PREFIX}/")
    if not spike_bucket_set():
        emit(Result("clean", "spike-bucket", "faalt", "overgeslagen: bucket of seed-sleutel van de spike ontbreekt"))
        return 0
    spike = access_target()
    refusal = empty_refusal(spike.bucket, target.bucket)
    if refusal is not None:
        emit(Result("clean", "spike-bucket", "faalt", refusal))
        return 0
    empty_prefix(s3_client(spike, access_key("SEED")), spike.bucket, "", "spike-bucket")
    return 0


# ─── Entry point ──────────────────────────────────────────────────────────────

PARTS: dict[str, Callable[[str], int]] = {
    "sts": part_sts,
    "signing": part_signing,
    "prefix": part_prefix,
    "ducklake": part_ducklake,
    "revoked-check": part_revoked_check,
    "revoked": part_revoked,
    "clean": part_clean,
}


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
        "VERSIONS duckdb %s, pyiceberg %s, boto3 %s, botocore %s, run %s",
        duckdb.__version__,
        version("pyiceberg"),
        boto3.__version__,
        version("botocore"),
        run_id,
    )
    try:
        return PARTS[part](run_id)
    except Exception as err:  # noqa: BLE001 - a broken part is a spike result, logged without a secret
        emit(Result(part, part, "faalt", describe(err)))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
