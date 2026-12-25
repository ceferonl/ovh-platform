# SPDX-License-Identifier: MPL-2.0
"""Settings and logins of the Iceberg probe (#382) for Lakekeeper, Zitadel, Garage and DuckDB."""

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SECRET_FILE = Path.home() / ".config" / "platform" / "iceberg-probe.secrets"
ISSUER = "https://auth.iceberg-probe.localhost:18443"
TOKEN_URL = f"{ISSUER}/oauth/v2/token"
S3_REGION = "garage"
BUCKET = "lake"
KEY_PREFIX = "warehouse"
WAREHOUSE = "lake"
ALIAS = "ducklake"
EXTENSIONS = ("httpfs", "avro", "iceberg")
TIMEOUT_SECONDS = 60
HTTP_ERROR = 400

DEFAULT_PROJECT_ID = "00000000-0000-0000-0000-000000000000"

Account = Literal["admin", "writer", "reader", "candidate"]

# The privileges on a warehouse. Question 6 of the probe measures that the writer needs no more.
GRANTS: dict[Account, tuple[str, ...]] = {"writer": ("create", "modify"), "reader": ("select",)}


class Client(BaseModel):
    """The client credentials of a machine user in Zitadel."""

    client_id: str
    client_secret: SecretStr
    user_id: str

    @property
    def lakekeeper_id(self) -> str:
        """The id of this user in Lakekeeper."""
        return f"oidc~{self.user_id}"


class ProbeSettings(BaseSettings):
    """The secret file of the probe, and the addresses that differ between the host and a container."""

    model_config = SettingsConfigDict(
        env_prefix="ICEBERG_PROBE_",
        env_file=SECRET_FILE,
        env_nested_delimiter="__",
        extra="ignore",
        hide_input_in_errors=True,
    )

    dir: Path
    garage_admin_token: SecretStr
    s3_writer_key_id: str
    s3_writer_secret: SecretStr
    s3_reader_key_id: str
    s3_reader_secret: SecretStr
    zitadel_project_id: str = ""
    clients: dict[str, Client] = {}
    lakekeeper_url: str = "http://127.0.0.1:18181"
    s3_endpoint: str = "s3.iceberg-probe.localhost:3900"

    @property
    def ca_file(self) -> Path:
        """The CA that signed the certificate of the issuer."""
        return self.dir / "certs" / "ca.crt"

    @property
    def scope(self) -> str:
        """The OAuth2 scope that puts the Zitadel project in the audience of a token."""
        return f"openid urn:zitadel:iam:org:project:id:{self.zitadel_project_id}:aud"

    @property
    def catalog_url(self) -> str:
        """The Iceberg REST endpoint of Lakekeeper."""
        return f"{self.lakekeeper_url}/catalog"


class Reply(BaseModel):
    """The status and the body of an HTTP answer."""

    status: int
    text: str


class HttpApi:
    """JSON calls to one server with one bearer token."""

    def __init__(self, base_url: str, token: SecretStr, context: ssl.SSLContext | None = None) -> None:
        """Keep the server, the token and the TLS trust."""
        self._base_url = base_url
        self._token = token
        self._context = context

    def send(self, method: str, path: str, body: dict[str, object] | None = None) -> Reply:
        """Send a call and return the answer, also for an HTTP error status."""
        request = urllib.request.Request(  # noqa: S310 - fixed URLs of the probe
            f"{self._base_url}{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self._token.get_secret_value()}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=self._context) as response:  # noqa: S310 - as above
                return Reply(status=response.status, text=response.read().decode())
        except urllib.error.HTTPError as err:
            return Reply(status=err.code, text=err.read().decode(errors="replace"))

    def call(self, method: str, path: str, body: dict[str, object] | None = None) -> dict:
        """Send a call and return its JSON body.

        Raises:
            RuntimeError: The status is an error.
        """
        reply = self.send(method, path, body)
        if reply.status >= HTTP_ERROR:
            msg = f"{method} {path}: HTTP {reply.status} {reply.text}"
            raise RuntimeError(msg)
        return json.loads(reply.text) if reply.text else {}


def access_token(settings: ProbeSettings, account: Account) -> SecretStr:
    """Return a new access token of an account, from the client credentials grant."""
    client = settings.clients[account]
    form = {
        "grant_type": "client_credentials",
        "client_id": client.client_id,
        "client_secret": client.client_secret.get_secret_value(),
        "scope": settings.scope,
    }
    request = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode())  # noqa: S310 - fixed URL
    context = ssl.create_default_context(cafile=str(settings.ca_file))
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=context) as response:  # noqa: S310 - as above
        return SecretStr(json.load(response)["access_token"])


def lakekeeper_api(settings: ProbeSettings, account: Account) -> HttpApi:
    """Return a caller for Lakekeeper that is logged in as an account."""
    return HttpApi(settings.lakekeeper_url, access_token(settings, account))


def warehouse_id(admin: HttpApi, name: str = WAREHOUSE) -> str | None:
    """Return the id of a warehouse, or None when it does not exist."""
    warehouses = admin.call("GET", "/management/v1/warehouse")["warehouses"]
    return next((entry["id"] for entry in warehouses if entry["name"] == name), None)


def create_warehouse(admin: HttpApi, settings: ProbeSettings, name: str = WAREHOUSE, prefix: str = KEY_PREFIX) -> None:
    """Create a warehouse on Garage below a key prefix, without STS and without remote signing."""
    body: dict[str, object] = {
        "warehouse-name": name,
        "project-id": DEFAULT_PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": BUCKET,
            "key-prefix": prefix,
            "endpoint": f"http://{settings.s3_endpoint}",
            "region": S3_REGION,
            "path-style-access": True,
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": False,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": settings.s3_writer_key_id,
            "aws-secret-access-key": settings.s3_writer_secret.get_secret_value(),
        },
        "delete-profile": {"type": "hard"},
    }
    admin.call("POST", "/management/v1/warehouse", body)


def set_warehouse_grants(admin: HttpApi, user: str, relations: tuple[str, ...], name: str = WAREHOUSE) -> None:
    """Give a Lakekeeper user exactly these privileges on a warehouse."""
    path = f"/management/v1/permissions/warehouse/{warehouse_id(admin, name)}/assignments"
    current = {entry["type"] for entry in admin.call("GET", path)["assignments"] if entry.get("user") == user}
    writes = [{"type": relation, "user": user} for relation in relations if relation not in current]
    deletes = [{"type": relation, "user": user} for relation in sorted(current - set(relations))]
    if writes or deletes:
        admin.call("POST", path, {"writes": writes, "deletes": deletes})


class Login(BaseModel):
    """How a DuckDB connection logs in.

    Attributes:
        account: The account in Zitadel.
        s3_key: The owner of the S3 key.
        settings_sql: Statements that run before the token call, or None for the CA of the probe.
        with_scope: Whether the secret has the scope for the audience of Lakekeeper.
        s3_options: The options of the S3 secret next to the key and the endpoint.
        attach_options: Extra options of ATTACH.
        extension_directory: A directory with the extensions, or None for the default one.
    """

    account: Account = "writer"
    s3_key: Literal["writer", "reader"] = "writer"
    settings_sql: tuple[str, ...] | None = None
    with_scope: bool = True
    s3_options: str = f", REGION '{S3_REGION}', URL_STYLE 'path', USE_SSL false"
    attach_options: str = ""
    extension_directory: Path | None = None


def ca_statement(settings: ProbeSettings) -> str:
    """Return the DuckDB statement that trusts the CA of the probe."""
    return f"SET ca_cert_file = '{settings.ca_file}'"


def connect(settings: ProbeSettings, login: Login | None = None) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection with the warehouse attached as ``ALIAS``, without automatic extension installs."""
    login = login or Login()
    conn = duckdb.connect()
    if login.extension_directory is not None:
        conn.execute(f"SET extension_directory = '{login.extension_directory}'")
    conn.execute("SET autoinstall_known_extensions = false; SET autoload_known_extensions = false")
    for name in EXTENSIONS:
        conn.execute(f"INSTALL {name}; LOAD {name}")
    for statement in (ca_statement(settings),) if login.settings_sql is None else login.settings_sql:
        conn.execute(statement)
    client = settings.clients[login.account]
    # DuckDB asks for the token here, so an error of the issuer or its certificate comes from this statement.
    conn.execute(
        "CREATE SECRET lakekeeper (TYPE iceberg, CLIENT_ID ?, CLIENT_SECRET ?, OAUTH2_SERVER_URI ?"
        + (", OAUTH2_SCOPE ?)" if login.with_scope else ")"),
        [client.client_id, client.client_secret.get_secret_value(), TOKEN_URL]
        + ([settings.scope] if login.with_scope else []),
    )
    key_id, secret = (
        (settings.s3_writer_key_id, settings.s3_writer_secret)
        if login.s3_key == "writer"
        else (settings.s3_reader_key_id, settings.s3_reader_secret)
    )
    conn.execute(
        f"CREATE SECRET garage (TYPE s3, KEY_ID ?, SECRET ?, ENDPOINT ?{login.s3_options})",
        [key_id, secret.get_secret_value(), settings.s3_endpoint],
    )
    conn.execute(
        f"ATTACH '{WAREHOUSE}' AS {ALIAS} (TYPE iceberg, ENDPOINT '{settings.catalog_url}', "
        f"SECRET lakekeeper, ACCESS_DELEGATION_MODE 'none'{login.attach_options})"
    )
    return conn
