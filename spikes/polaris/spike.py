# SPDX-License-Identifier: MPL-2.0
"""Polaris spike (#163): DuckDB and PyIceberg against Apache Polaris on S3, with Keycloak OIDC.

Logs one JSON line per result, prefixed with ``RESULT``. Usage:
``python spike.py run <local|ovh> <run_id>`` creates the catalogs and runs every step;
``python spike.py restart <local|ovh> <run_id>`` checks the catalogs after a restart of Polaris;
``python spike.py cleanup <local|ovh> <run_id>`` removes the objects under the prefix of the run.
"""

import base64
import json
import logging
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from importlib.metadata import version
from os import environ
from typing import Literal

import duckdb
from pyarrow import fs
from pyiceberg.catalog.rest import RestCatalog

logger = logging.getLogger(__name__)

POLARIS_URL = "http://polaris:8181"
CATALOG_API = f"{POLARIS_URL}/api/catalog"
MANAGEMENT_API = f"{POLARIS_URL}/api/management/v1"
POLARIS_TOKEN_URL = f"{CATALOG_API}/v1/oauth/tokens"
KEYCLOAK_TOKEN_URL = "http://keycloak:8080/realms/polaris-spike/protocol/openid-connect/token"  # noqa: S105 - a URL
ROOT_SCOPE = "PRINCIPAL_ROLE:ALL"
READER_CLIENT_ID = "polaris-reader"
READER_PRINCIPAL = "service-account-polaris-reader"
READER_PRINCIPAL_ROLE = "reader"
READER_CATALOG_ROLE = "persons-reader"
PREFIX = "polaris-spike"
LOCAL_BUCKET = "spike"
NAMESPACE = "spike"
TABLE = "persons"
OTHER_TABLE = "salaries"
ERROR_LENGTH = 400
HTTP_TIMEOUT = 60
S3_TIMEOUT = 10
S3_ATTEMPTS = 2
HTTP_OK = 200
HTTP_MULTIPLE = 300
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
RUN_ID = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$")

SEED_SQL = "(1, 'ORG-ICT', 'Ada', 10), (2, 'ORG-ICT', 'Bas', 11), (3, 'ORG-FIN', 'Cor', 9), (4, 'ORG-HRM', 'Dee', 12)"
MERGE_SQL = "(3, 'ORG-FIN', 'Cor', 10), (5, 'ORG-HRM', 'Eef', 8)"
# Seed, then the merge (person 3 to scale 10, person 5 added), then the delete of person 2.
END_STATE = (4, 40)
TABLE_STEPS = ("create", "insert", "merge", "delete", "read-duckdb", "read-pyiceberg")
AUTH_STEPS = ("auth-setup", "oidc-token", "grant-read", "deny-other-table", "deny-write")
# Namespace grants for the reader, tried in this order until DuckDB finds the table.
NAMESPACE_GRANTS = (("NAMESPACE_READ_PROPERTIES",), ("NAMESPACE_LIST",), ("TABLE_LIST",))
# The grants of the reader catalog role that must survive a restart.
RESTART_GRANTS = frozenset({"TABLE_READ_DATA", "NAMESPACE_READ_PROPERTIES"})
AUTH_MARKER = "auth-chain"

# Values that must never reach a log line: bearer tokens, JWTs and the parts of an S3 signature.
SECRET_PATTERNS = (
    (re.compile(r"(Bearer\s+)[^\s\"',;]+", re.IGNORECASE), r"\1***"),
    (
        re.compile(r"(X-Amz-(?:Credential|Signature|Security-Token)[\"']?\s*[=:]\s*[\"']?)[^&\s\"',;]+", re.IGNORECASE),
        r"\1***",
    ),
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]*"), "***"),
)

Outcome = Literal["works", "works-with-workaround", "fails", "not-reached"]
Delegation = Literal["none", "vended_credentials"]


@dataclass(frozen=True)
class Target:
    """S3 location and keys of one storage target."""

    name: str
    bucket: str
    endpoint: str
    region: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    path_style: bool


@dataclass(frozen=True)
class Variant:
    """How the Polaris catalog reaches the storage and how DuckDB gets its S3 access."""

    name: str
    sts_unavailable: bool
    delegation: Delegation


@dataclass(frozen=True)
class Session:
    """The Polaris catalog of one variant and the bearer token of the caller."""

    catalog: str
    token: str = field(repr=False)


@dataclass(frozen=True)
class Result:
    """Outcome of one step in one variant."""

    target: str
    variant: str
    step: str
    outcome: Outcome
    detail: str


VARIANTS = (
    Variant("own-keys", sts_unavailable=True, delegation="none"),
    Variant("sts", sts_unavailable=False, delegation="vended_credentials"),
)


class Recorder:
    """Logs the results of one variant, each one at once."""

    def __init__(self, target: str, variant: str) -> None:
        """Store the target and variant names."""
        self.target = target
        self.variant = variant

    def __call__(self, step: str, outcome: Outcome, detail: str = "") -> None:
        """Log one result."""
        result = Result(self.target, self.variant, step, outcome, short(detail))
        logger.info("RESULT %s", json.dumps(asdict(result), ensure_ascii=False))

    def not_reached(self, steps: Iterable[str], after: str) -> None:
        """Log ``not-reached`` for each step that did not run because an earlier step failed."""
        for step in steps:
            self(step, "not-reached", f"after {after} failed")


def short(text: str) -> str:
    """Mask tokens and S3 signature parts, then return the text on one line, cut to the error length."""
    masked = str(text)
    for pattern, replacement in SECRET_PATTERNS:
        masked = pattern.sub(replacement, masked)
    return " ".join(masked.split())[:ERROR_LENGTH]


def required(name: str) -> str:
    """Return the value of an environment variable.

    Raises:
        ValueError: If the variable is missing or empty.
    """
    value = environ.get(name, "").strip()
    if not value:
        msg = f"Environment variable {name} is missing or empty"
        raise ValueError(msg)
    return value


def read_target(name: str) -> Target:
    """Read the storage target from the environment.

    Raises:
        ValueError: If the name is unknown, or a key of the target is missing or empty.
    """
    if name == "local":
        return Target(
            name="local",
            bucket=LOCAL_BUCKET,
            endpoint="http://silo:9000",
            region="us-east-1",
            access_key_id=required("POLARIS_SPIKE_LOCAL_S3_ACCESS_KEY_ID"),
            secret_access_key=required("POLARIS_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY"),
            path_style=True,
        )
    if name == "ovh":
        return Target(
            name="ovh",
            bucket=required("ICEBERG_SPIKE_S3_BUCKET"),
            endpoint=required("ICEBERG_SPIKE_S3_ENDPOINT"),
            region=required("ICEBERG_SPIKE_S3_REGION"),
            access_key_id=required("ICEBERG_SPIKE_S3_ACCESS_KEY_ID"),
            secret_access_key=required("ICEBERG_SPIKE_S3_SECRET_ACCESS_KEY"),
            path_style=False,
        )
    msg = f"Unknown target {name!r}, expected 'local' or 'ovh'"
    raise ValueError(msg)


def read_run_id(run_id: str) -> str:
    """Return the run id, so that it can name a catalog and an S3 prefix.

    Raises:
        ValueError: If the run id does not have the form that the recipe makes.
    """
    if not RUN_ID.fullmatch(run_id):
        msg = f"Run id {run_id!r} does not match {RUN_ID.pattern}"
        raise ValueError(msg)
    return run_id


def http(method: str, url: str, token: str | None = None, body: dict[str, object] | None = None) -> tuple[int, str]:
    """Send one HTTP request with an optional JSON body and return the status and the response text."""
    headers: dict[str, str] = {"Accept": "application/json"}
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 - spike network
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def post_form(url: str, form: dict[str, str]) -> tuple[int, str]:
    """POST a form and return the status and the response text."""
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    data = urllib.parse.urlencode(form).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310 - spike network
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def ok(status: int) -> bool:
    """Return whether an HTTP status is a success."""
    return HTTP_OK <= status < HTTP_MULTIPLE


def root_token() -> str:
    """Return a Polaris token of the root principal, from the internal token endpoint.

    Raises:
        RuntimeError: If Polaris does not issue a token.
    """
    form = {
        "grant_type": "client_credentials",
        "client_id": required("POLARIS_SPIKE_ROOT_CLIENT_ID"),
        "client_secret": required("POLARIS_SPIKE_ROOT_CLIENT_SECRET"),
        "scope": ROOT_SCOPE,
    }
    status, text = post_form(POLARIS_TOKEN_URL, form)
    if not ok(status):
        msg = f"Polaris root token: HTTP {status} {short(text)}"
        raise RuntimeError(msg)
    return str(json.loads(text)["access_token"])


def catalog_name(variant: Variant, run_id: str) -> str:
    """Return the name of the Polaris catalog of a variant in a run."""
    return f"{variant.name}-{run_id}"


def base_location(target: Target, variant: Variant, run_id: str) -> str:
    """Return the S3 location of the catalog of a variant in a run."""
    return f"s3://{target.bucket}/{PREFIX}/{run_id}/{variant.name}/"


def create_catalog(token: str, target: Target, variant: Variant, run_id: str) -> Result:
    """Create the Polaris catalog of a variant and let its admin role manage the content."""
    name = catalog_name(variant, run_id)
    location = base_location(target, variant, run_id)
    storage: dict[str, object] = {
        "storageType": "S3",
        "allowedLocations": [location],
        "endpoint": target.endpoint,
        "pathStyleAccess": True,
        "region": target.region,
    }
    if variant.sts_unavailable:
        storage["stsUnavailable"] = True
    body: dict[str, object] = {
        "catalog": {
            "type": "INTERNAL",
            "name": name,
            "properties": {"default-base-location": location},
            "storageConfigInfo": storage,
        }
    }
    status, text = http("POST", f"{MANAGEMENT_API}/catalogs", token, body)
    if not ok(status):
        return Result(target.name, variant.name, "catalog", "fails", f"POST catalogs: HTTP {status} {text}")
    grant: dict[str, object] = {"grant": {"type": "catalog", "privilege": "CATALOG_MANAGE_CONTENT"}}
    status, text = http("PUT", f"{MANAGEMENT_API}/catalogs/{name}/catalog-roles/catalog_admin/grants", token, grant)
    if not ok(status):
        return Result(
            target.name, variant.name, "catalog", "fails", f"grant CATALOG_MANAGE_CONTENT: HTTP {status} {text}"
        )
    sts = "stsUnavailable true" if variant.sts_unavailable else "STS on"
    return Result(target.name, variant.name, "catalog", "works", f"catalog {name}, {sts}, base {location}")


def duckdb_connection(session: Session, target: Target, delegation: Delegation) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection with the Polaris catalog attached as ``polaris``.

    With delegation ``none`` DuckDB gets an S3 secret with the own key of the target.
    """
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    con.execute("CREATE SECRET polaris_token (TYPE iceberg, TOKEN ?)", [session.token])
    if delegation == "none":
        host = target.endpoint.split("://", 1)[1]
        con.execute(
            "CREATE SECRET own_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE ?, USE_SSL ?, SCOPE ?)",
            [
                target.access_key_id,
                target.secret_access_key,
                target.region,
                host,
                "path" if target.path_style else "vhost",
                target.endpoint.startswith("https://"),
                f"s3://{target.bucket}/",
            ],
        )
    con.execute(
        f"ATTACH '{session.catalog}' AS polaris (TYPE iceberg, ENDPOINT '{CATALOG_API}', "
        f"SECRET polaris_token, ACCESS_DELEGATION_MODE '{delegation}')"
    )
    return con


def count_and_sum(con: duckdb.DuckDBPyConnection, table: str) -> tuple[int, int]:
    """Return the row count and the sum of ``scale`` of a table in DuckDB.

    Raises:
        RuntimeError: If the query returns no row.
    """
    row = con.execute(f"SELECT count(*), sum(scale) FROM polaris.{NAMESPACE}.{table}").fetchone()  # noqa: S608 - fixed names
    if row is None:
        msg = f"No row from {table}"
        raise RuntimeError(msg)
    return int(row[0]), int(row[1] or 0)


def run_duckdb(session: Session, target: Target, variant: Variant, record: Recorder) -> set[str]:
    """Create, insert, merge, delete and read the table ``spike.persons`` in DuckDB.

    Returns:
        The names of the steps that worked.
    """
    full = f"polaris.{NAMESPACE}.{TABLE}"
    steps = (
        (
            "create",
            [
                f"CREATE SCHEMA IF NOT EXISTS polaris.{NAMESPACE}",
                f"CREATE TABLE {full} (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER) PARTITIONED BY (org)",
            ],
        ),
        ("insert", [f"INSERT INTO {full} VALUES {SEED_SQL}"]),  # noqa: S608 - fixed spike values
        (
            "merge",
            [
                (
                    f"MERGE INTO {full} AS t USING (VALUES {MERGE_SQL}) AS s(person_id, org, name, scale) "
                    "ON t.person_id = s.person_id WHEN MATCHED THEN UPDATE SET scale = s.scale "
                    "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
                )
            ],
        ),
        ("delete", [f"DELETE FROM {full} WHERE person_id = 2"]),  # noqa: S608 - fixed spike names
    )
    try:
        con = duckdb_connection(session, target, variant.delegation)
    except duckdb.Error as err:
        record("create", "fails", f"attach: {err}")
        record.not_reached(TABLE_STEPS[1:], "create")
        return set()
    worked: set[str] = set()
    for index, (step, statements) in enumerate(steps):
        try:
            for sql in statements:
                con.execute(sql)
        except duckdb.Error as err:
            record(step, "fails", str(err))
            record.not_reached(TABLE_STEPS[index + 1 :], step)
            return worked
        record(step, "works", f"ACCESS_DELEGATION_MODE {variant.delegation}")
        worked.add(step)
    try:
        result = count_and_sum(con, TABLE)
    except duckdb.Error as err:
        record("read-duckdb", "fails", str(err))
        record.not_reached(["read-pyiceberg"], "read-duckdb")
        return worked
    if result != END_STATE:
        record("read-duckdb", "fails", f"count, sum = {result}, expected {END_STATE}")
        record.not_reached(["read-pyiceberg"], "read-duckdb")
        return worked
    record("read-duckdb", "works", f"count, sum = {result}, expected {END_STATE}")
    return worked | {"read-duckdb"}


def pyiceberg_properties(session: Session, target: Target, variant: Variant) -> dict[str, str]:
    """Return the PyIceberg REST catalog properties of a variant."""
    properties = {"uri": CATALOG_API, "warehouse": session.catalog, "token": session.token}
    if variant.delegation == "none":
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


def run_pyiceberg(session: Session, target: Target, variant: Variant, record: Recorder) -> None:
    """Read ``spike.persons`` with PyIceberg and check the end state and the snapshots."""
    try:
        catalog = RestCatalog("polaris", **pyiceberg_properties(session, target, variant))
        table = catalog.load_table(f"{NAMESPACE}.{TABLE}")
        arrow = table.scan().to_arrow()
    except Exception as err:  # noqa: BLE001 - the spike records every failure of the second engine
        record("read-pyiceberg", "fails", f"{type(err).__name__}: {err}")
        return
    result = (arrow.num_rows, sum(v or 0 for v in arrow.column("scale").to_pylist()))
    worked = result == END_STATE
    detail = f"count, sum = {result}, expected {END_STATE}, snapshots = {len(table.snapshots())}"
    record("read-pyiceberg", "works" if worked else "fails", detail)


def run_variant(token: str, target: Target, variant: Variant, run_id: str) -> bool:
    """Create the catalog of a variant and run the table steps in DuckDB and PyIceberg.

    Returns:
        Whether every DuckDB step worked.
    """
    record = Recorder(target.name, variant.name)
    created = create_catalog(token, target, variant, run_id)
    record(created.step, created.outcome, created.detail)
    if created.outcome != "works":
        record.not_reached(TABLE_STEPS, "catalog")
        return False
    session = Session(catalog_name(variant, run_id), token)
    worked = run_duckdb(session, target, variant, record)
    if "create" in worked:
        write_marker(target, run_id, table_marker(variant))
    if "read-duckdb" not in worked:
        return False
    run_pyiceberg(session, target, variant, record)
    return True


def setup_reader(token: str, target: Target, catalog: str) -> str:
    """Create the reader principal, its principal role, the catalog role and the table ``spike.salaries``.

    Returns:
        An empty text, or the error of the first call that failed.
    """
    calls: list[tuple[str, str, dict[str, object]]] = [
        ("POST", "principals", {"principal": {"name": READER_PRINCIPAL}}),
        ("POST", "principal-roles", {"principalRole": {"name": READER_PRINCIPAL_ROLE}}),
        ("PUT", f"principals/{READER_PRINCIPAL}/principal-roles", {"principalRole": {"name": READER_PRINCIPAL_ROLE}}),
        ("POST", f"catalogs/{catalog}/catalog-roles", {"catalogRole": {"name": READER_CATALOG_ROLE}}),
        (
            "PUT",
            f"principal-roles/{READER_PRINCIPAL_ROLE}/catalog-roles/{catalog}",
            {"catalogRole": {"name": READER_CATALOG_ROLE}},
        ),
        (
            "PUT",
            f"catalogs/{catalog}/catalog-roles/{READER_CATALOG_ROLE}/grants",
            {"grant": {"type": "table", "namespace": [NAMESPACE], "tableName": TABLE, "privilege": "TABLE_READ_DATA"}},
        ),
    ]
    for method, path, body in calls:
        status, text = http(method, f"{MANAGEMENT_API}/{path}", token, body)
        if not ok(status):
            # The create-principal response holds the credentials of the new principal; only an error is shown.
            return f"{method} {path}: HTTP {status} {text}"
    try:
        con = duckdb_connection(Session(catalog, token), target, "none")
        con.execute(f"CREATE TABLE polaris.{NAMESPACE}.{OTHER_TABLE} (person_id BIGINT, salary INTEGER)")
        con.execute(f"INSERT INTO polaris.{NAMESPACE}.{OTHER_TABLE} VALUES (1, 4200)")  # noqa: S608 - fixed names
    except duckdb.Error as err:
        return f"create {OTHER_TABLE}: {err}"
    return ""


def grant_namespace(token: str, catalog: str, privilege: str) -> tuple[int, str]:
    """Give the reader catalog role one privilege on the namespace ``spike``."""
    body: dict[str, object] = {"grant": {"type": "namespace", "namespace": [NAMESPACE], "privilege": privilege}}
    return http("PUT", f"{MANAGEMENT_API}/catalogs/{catalog}/catalog-roles/{READER_CATALOG_ROLE}/grants", token, body)


def reader_token() -> tuple[int, str]:
    """Get an access token of the reader client from Keycloak with the client credentials grant.

    Returns:
        The HTTP status and the token, or the response text when Keycloak refuses.
    """
    form = {
        "grant_type": "client_credentials",
        "client_id": READER_CLIENT_ID,
        "client_secret": required("POLARIS_SPIKE_READER_CLIENT_SECRET"),
    }
    status, text = post_form(KEYCLOAK_TOKEN_URL, form)
    if not ok(status):
        return status, text
    return status, str(json.loads(text)["access_token"])


def claims(token: str) -> dict[str, object]:
    """Return the claims of a JWT that show who the caller is, without verifying the signature."""
    payload = token.split(".")[1]
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    roles = (decoded.get("realm_access") or {}).get("roles")
    return {
        "iss": decoded.get("iss"),
        "aud": decoded.get("aud"),
        "preferred_username": decoded.get("preferred_username"),
        "realm_roles": roles,
    }


def is_forbidden(text: str) -> bool:
    """Return whether an error text reports that Polaris refused the call with HTTP 403."""
    return bool(re.search(r"\b403\b|Forbidden|NotAuthorized", text, re.IGNORECASE))


def try_read(session: Session, target: Target, table: str) -> tuple[tuple[int, int] | None, str]:
    """Read a table through the catalog with the own S3 key.

    Returns:
        The row count and sum, or None and the error text.
    """
    try:
        con = duckdb_connection(session, target, "none")
        return count_and_sum(con, table), ""
    except duckdb.Error as err:
        return None, str(err)


def check_grant_read(session: Session, admin: str, target: Target, record: Recorder) -> bool:
    """Grant the reader the namespace privileges one by one, until DuckDB reads ``spike.persons``.

    Args:
        session: The catalog and the Keycloak token of the reader.
        admin: The Polaris token of the root principal.
        target: The storage target.
        record: The recorder of the auth steps.

    Returns:
        Whether the reader read the table with the expected end state.
    """
    granted = ["TABLE_READ_DATA on table spike.persons"]
    errors: list[str] = []
    for privileges in NAMESPACE_GRANTS:
        for privilege in privileges:
            status, text = grant_namespace(admin, session.catalog, privilege)
            if not ok(status):
                record("grant-read", "fails", f"grant {privilege}: HTTP {status} {text}")
                return False
            granted.append(f"{privilege} on namespace spike")
        result, error = try_read(session, target, TABLE)
        if result is not None:
            outcome: Outcome = "works" if result == END_STATE else "fails"
            detail = f"count, sum = {result}; grants needed: {', '.join(granted)}; earlier errors: {errors}"
            record("grant-read", outcome, detail)
            return outcome == "works"
        errors.append(short(error)[:160])
        if not is_forbidden(error):
            record("grant-read", "fails", f"grants: {', '.join(granted)}; error: {error}")
            return False
    record("grant-read", "fails", f"grants: {', '.join(granted)}; errors: {errors}")
    return False


def check_deny(step: str, engine: tuple[bool, str], probe: tuple[int, str], record: Recorder) -> None:
    """Log a deny step: ``works`` only if DuckDB was refused and Polaris answered the probe with HTTP 403.

    Args:
        step: The name of the step.
        engine: Whether DuckDB was refused, and its error or its result.
        probe: The HTTP status and text of the same call straight to Polaris.
        record: The recorder of the auth steps.
    """
    refused, engine_text = engine
    status, text = probe
    state = "refused" if refused else "allowed"
    detail = (
        f"Polaris probe: HTTP {status}; DuckDB {state}: {short(engine_text)[:220]}; probe body: {short(text)[:100]}"
    )
    outcome: Outcome = "works" if refused and status == HTTP_FORBIDDEN else "fails"
    record(step, outcome, detail)


def count_objects(target: Target, path: str) -> int:
    """Return the number of objects under a path in the bucket, listed with the own key."""
    selector = fs.FileSelector(f"{target.bucket}/{path}", allow_not_found=True, recursive=True)
    return sum(1 for info in s3_filesystem(target).get_file_info(selector) if info.type == fs.FileType.File)


def run_auth(target: Target, run_id: str, record: Recorder) -> None:
    """Log in through Keycloak and check the privileges of the reader on the own-keys catalog."""
    admin = root_token()
    catalog = catalog_name(VARIANTS[0], run_id)
    error = setup_reader(admin, target, catalog)
    if error:
        record("auth-setup", "fails", error)
        record.not_reached(AUTH_STEPS[1:], "auth-setup")
        return
    record(
        "auth-setup",
        "works",
        f"principal {READER_PRINCIPAL}, principal role {READER_PRINCIPAL_ROLE}, "
        f"catalog role {READER_CATALOG_ROLE}, table spike.{OTHER_TABLE} without grant",
    )
    write_marker(target, run_id, AUTH_MARKER)
    status, token = reader_token()
    if not ok(status):
        record("oidc-token", "fails", f"Keycloak token: HTTP {status} {token}")
        record.not_reached(AUTH_STEPS[2:], "oidc-token")
        return
    status, text = http("GET", f"{CATALOG_API}/v1/config?warehouse={catalog}", token)
    detail = f"Keycloak claims {json.dumps(claims(token))}; Polaris GET /v1/config: HTTP {status}"
    if not ok(status):
        record("oidc-token", "fails", f"{detail} {text}")
        record.not_reached(AUTH_STEPS[2:], "oidc-token")
        return
    record("oidc-token", "works", detail)
    session = Session(catalog, token)
    if not check_grant_read(session, admin, target, record):
        record.not_reached(AUTH_STEPS[3:], "grant-read")
        return
    table_url = f"{CATALOG_API}/v1/{catalog}/namespaces/{NAMESPACE}/tables"
    result, error = try_read(session, target, OTHER_TABLE)
    probe = http("GET", f"{table_url}/{OTHER_TABLE}", token)
    check_deny("deny-other-table", (result is None, error or f"count, sum = {result}"), probe, record)
    prefix = f"{PREFIX}/{run_id}/{VARIANTS[0].name}/"
    before = count_objects(target, prefix)
    try:
        con = duckdb_connection(session, target, "none")
        con.execute(f"INSERT INTO polaris.{NAMESPACE}.{TABLE} VALUES (9, 'ORG-ICT', 'Ivo', 5)")  # noqa: S608 - fixed names
        refused, error = False, "INSERT committed"
    except duckdb.Error as err:
        refused, error = True, str(err)
    objects = f"objects under the catalog prefix before/after the INSERT {before}/{count_objects(target, prefix)}"
    # An empty commit: Polaris checks the privilege before it looks at the updates.
    probe = http("POST", f"{table_url}/{TABLE}", token, {"requirements": [], "updates": []})
    check_deny("deny-write", (refused, f"{objects}; {error}"), probe, record)


def check_restart(target: Target, run_id: str, variant: Variant, record: Recorder) -> None:
    """Log step ``restart``: the catalog of a variant and its table ``spike.persons`` are still there."""
    admin = root_token()
    catalog = catalog_name(variant, run_id)
    status, text = http("GET", f"{MANAGEMENT_API}/catalogs/{catalog}", admin)
    if not ok(status):
        record("restart", "fails", f"catalog {catalog}: HTTP {status} {text}")
        return
    status, text = http("GET", f"{CATALOG_API}/v1/{catalog}/namespaces/{NAMESPACE}/tables/{TABLE}", admin)
    if status == HTTP_NOT_FOUND and not has_marker(target, run_id, table_marker(variant)):
        record("restart", "not-reached", f"catalog {catalog} is there; step create did not work in the run")
        return
    if not ok(status):
        record("restart", "fails", f"load table spike.{TABLE}, which the run created: HTTP {status} {text}")
        return
    try:
        con = duckdb_connection(Session(catalog, admin), target, variant.delegation)
        result = count_and_sum(con, TABLE)
    except duckdb.Error as err:
        record("restart", "fails", f"catalog and table are there, read fails: {err}")
        return
    outcome: Outcome = "works" if result == END_STATE else "fails"
    record("restart", outcome, f"catalog {catalog} and table spike.{TABLE} are there; count, sum = {result}")


def check_restart_auth(target: Target, run_id: str, record: Recorder) -> None:
    """Log step ``restart`` for the auth chain: the reader principal and its grants are still there."""
    if not has_marker(target, run_id, AUTH_MARKER):
        record("restart", "not-reached", "step auth-setup did not work in the run")
        return
    admin = root_token()
    catalog = catalog_name(VARIANTS[0], run_id)
    status, _ = http("GET", f"{MANAGEMENT_API}/principals/{READER_PRINCIPAL}", admin)
    grants_status, text = http(
        "GET", f"{MANAGEMENT_API}/catalogs/{catalog}/catalog-roles/{READER_CATALOG_ROLE}/grants", admin
    )
    if not (ok(status) and ok(grants_status)):
        record("restart", "fails", f"principal: HTTP {status}; grants: HTTP {grants_status} {text}")
        return
    privileges = sorted(g.get("privilege", "") for g in json.loads(text).get("grants", []))
    missing = sorted(RESTART_GRANTS - set(privileges))
    outcome: Outcome = "fails" if missing else "works"
    detail = f"principal {READER_PRINCIPAL} is there; grants of {READER_CATALOG_ROLE}: {privileges}; missing: {missing}"
    record("restart", outcome, detail)


def table_marker(variant: Variant) -> str:
    """Return the name of the marker that says the step create of a variant worked."""
    return f"{variant.name}-table"


def marker_path(target: Target, run_id: str, name: str) -> str:
    """Return the S3 path of a marker of the run, outside the base locations of the catalogs."""
    return f"{target.bucket}/{PREFIX}/{run_id}/markers/{name}"


def write_marker(target: Target, run_id: str, name: str) -> None:
    """Write an empty marker object with the own key, so that ``restart`` knows what the run created."""
    with s3_filesystem(target).open_output_stream(marker_path(target, run_id, name)) as stream:
        stream.write(b"")


def has_marker(target: Target, run_id: str, name: str) -> bool:
    """Return whether the run wrote a marker."""
    return s3_filesystem(target).get_file_info(marker_path(target, run_id, name)).type == fs.FileType.File


def s3_filesystem(target: Target) -> fs.S3FileSystem:
    """Return a PyArrow S3 file system with the own key of the target and short time-outs."""
    return fs.S3FileSystem(
        access_key=target.access_key_id,
        secret_key=target.secret_access_key,
        endpoint_override=target.endpoint,
        region=target.region,
        force_virtual_addressing=not target.path_style,
        allow_bucket_creation=True,
        connect_timeout=S3_TIMEOUT,
        request_timeout=S3_TIMEOUT,
        retry_strategy=fs.AwsStandardS3RetryStrategy(max_attempts=S3_ATTEMPTS),
    )


def remove_prefix(target: Target, run_id: str) -> int:
    """Remove every object under ``polaris-spike/<run_id>/`` and log how many objects stay.

    Returns:
        The number of objects that remain under the prefix.

    Raises:
        OSError: If S3 refuses the listing or the delete.
    """
    s3 = s3_filesystem(target)
    path = f"{target.bucket}/{PREFIX}/{run_id}"
    s3.delete_dir_contents(path, missing_dir_ok=True)
    remaining = s3.get_file_info(fs.FileSelector(path, allow_not_found=True, recursive=True))
    logger.info("removed s3://%s/, %s objects remain", path, len(remaining))
    return len(remaining)


def run(target: Target, run_id: str) -> int:
    """Run both variants and the auth steps against the target. Clean nothing up.

    Returns:
        0, also when a step fails: a failure is a spike result.
    """
    for package in ("duckdb", "pyiceberg", "pyarrow"):
        logger.info("version %s %s", package, version(package))
    if target.name == "local":
        s3_filesystem(target).create_dir(target.bucket)
    token = root_token()
    own_keys_worked = False
    for variant in VARIANTS:
        worked = run_variant(token, target, variant, run_id)
        own_keys_worked = own_keys_worked or (worked and variant.name == VARIANTS[0].name)
    record = Recorder(target.name, "auth")
    if own_keys_worked:
        run_auth(target, run_id, record)
    else:
        record.not_reached(AUTH_STEPS, "own-keys")
    return 0


def restart(target: Target, run_id: str) -> int:
    """Check every catalog of the run and the auth chain after a restart of Polaris.

    Returns:
        0, also when a check fails: a failure is a spike result.
    """
    for variant in VARIANTS:
        check_restart(target, run_id, variant, Recorder(target.name, variant.name))
    check_restart_auth(target, run_id, Recorder(target.name, "auth"))
    return 0


def cleanup(target: Target, run_id: str) -> int:
    """Remove the prefix of the run, also when the stack or the prefix is absent.

    Returns:
        0 when the prefix is gone, else 1.
    """
    try:
        remaining = remove_prefix(target, run_id)
    except OSError as err:
        logger.warning("could not remove s3://%s/%s/%s/: %s", target.bucket, PREFIX, run_id, short(str(err)))
        return 1
    return 1 if remaining else 0


COMMANDS = {"run": run, "restart": restart, "cleanup": cleanup}
ARGUMENTS = 4


def main(argv: list[str]) -> int:
    """Dispatch the command line ``<run|restart|cleanup> <local|ovh> <run_id>``.

    Raises:
        SystemExit: If the command line is wrong.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    if len(argv) != ARGUMENTS or argv[1] not in COMMANDS:
        msg = f"Usage: spike.py <run|restart|cleanup> <local|ovh> <run_id>, got {argv[1:]}"
        raise SystemExit(msg)
    target = read_target(argv[2])
    return COMMANDS[argv[1]](target, read_run_id(argv[3]))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
