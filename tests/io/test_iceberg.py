from typing import cast

import duckdb
import pytest
from pydantic import ValidationError

from srdp.io.extensions import EXTENSIONS
from srdp.io.iceberg import IcebergCatalog, IcebergSettings, attach_statements
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.io.storage import IcebergS3Settings

LOCATION = {"catalog_url": "http://lakekeeper:8181/catalog", "warehouse": "lake"}
LOGIN = {
    "client_id": "writer",
    "client_secret": "client-pw",
    "oauth2_token_url": "https://auth.example.org/oauth/v2/token",
    "oauth2_scope": "openid aud",
}
S3 = {
    "bucket": "lake",
    "prefix": "warehouse",
    "endpoint": "garage:3900",
    "url_style": "path",
    "region": "garage",
    "key_id": "GKWRITER",
    "secret": "s3-pw",
}
HTTPLIB = "SET httpfs_client_implementation = 'httplib'"


def _settings(**overrides) -> IcebergSettings:
    return IcebergSettings(_env_file=None, **{**LOCATION, **LOGIN, **overrides})


def _catalog(**overrides) -> IcebergCatalog:
    return IcebergCatalog(_settings(**overrides), IcebergS3Settings(_env_file=None, **S3))


def _sql(settings: IcebergSettings, s3_endpoint: str = "garage:3900") -> list[str]:
    return [statement.get_secret_value() for statement in attach_statements(settings, s3_endpoint)]


# Settings


@pytest.mark.parametrize("field", ["client_id", "client_secret", "oauth2_token_url", "oauth2_scope"])
def test_login_field_is_required(field):
    """With authorization on, a missing login field is named by its variable, and no secret is echoed."""
    with pytest.raises(ValidationError, match=f"ICEBERG_{field.upper()}") as exc:
        _settings(**{field: None})

    assert "client-pw" not in str(exc.value)


def test_no_login_without_authorization():
    """With authorization off, the location of the catalog is enough."""
    settings = IcebergSettings(_env_file=None, authorization=False, **LOCATION)

    assert settings.client_id is None


def test_missing_location_is_named(monkeypatch):
    """An empty environment names both variables that locate the warehouse."""
    monkeypatch.setenv("ICEBERG_CLIENT_SECRET", "client-pw")

    with pytest.raises(ValidationError, match="ICEBERG_CATALOG_URL, ICEBERG_WAREHOUSE") as exc:
        IcebergSettings(_env_file=None)

    assert "client-pw" not in str(exc.value)


# Attach statements


def test_attach_sql_with_oauth2():
    """With authorization on, attach logs in with an OAuth2 secret."""
    assert _sql(_settings()) == [
        "SET enable_server_cert_verification = true",
        (
            "CREATE OR REPLACE TEMPORARY SECRET lakekeeper (TYPE iceberg, CLIENT_ID 'writer', "
            "CLIENT_SECRET 'client-pw', OAUTH2_SERVER_URI 'https://auth.example.org/oauth/v2/token', "
            "OAUTH2_SCOPE 'openid aud')"
        ),
        (
            "ATTACH 'lake' AS ducklake (TYPE iceberg, ENDPOINT 'http://lakekeeper:8181/catalog', "
            "SECRET lakekeeper, ACCESS_DELEGATION_MODE 'none')"
        ),
    ]


def test_attach_sql_without_authorization():
    """With authorization off, attach sends no login, also when one is set."""
    assert _sql(_settings(authorization=False)) == [
        "SET enable_server_cert_verification = true",
        (
            "ATTACH 'lake' AS ducklake (TYPE iceberg, ENDPOINT 'http://lakekeeper:8181/catalog', "
            "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none')"
        ),
    ]


def test_attach_sql_trusts_the_ca_file():
    """A CA file is trusted before the login asks for a token."""
    sql = _sql(_settings(ca_cert_file="/etc/certs/ca.crt"))

    assert sql[1] == "SET ca_cert_file = '/etc/certs/ca.crt'"
    assert sql[2].startswith("CREATE OR REPLACE TEMPORARY SECRET")


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"oauth2_token_url": "https://auth.srdp.localhost:8443/oauth/v2/token"}, True),
        ({"catalog_url": "http://lakekeeper.srdp.localhost/catalog"}, True),
        ({"oauth2_token_url": "https://auth.example.org/localhost"}, False),
    ],
)
def test_localhost_names_use_httplib(overrides, expected):
    """A host on .localhost needs the HTTP client that asks the DNS of the network."""
    assert (HTTPLIB in _sql(_settings(**overrides))) is expected


@pytest.mark.parametrize(
    ("s3_endpoint", "expected"),
    [("s3.srdp.localhost:3900", True), ("s3.srdp.localhost", True), ("localhost.example.org:3900", False)],
)
def test_localhost_s3_uses_httplib(s3_endpoint, expected):
    """An S3 endpoint on .localhost, a bare host with or without a port, needs the same HTTP client."""
    assert (HTTPLIB in _sql(_settings(), s3_endpoint)) is expected


def test_attach_checks_the_s3_endpoint():
    """The endpoint in the S3 settings decides, not only the hosts of the catalog and the login."""
    s3 = IcebergS3Settings(_env_file=None, **{**S3, "endpoint": "s3.srdp.localhost:3900"})

    assert HTTPLIB in _attach(IcebergCatalog(_settings(), s3))


def test_quotes_stay_inside_the_sql_value():
    """A quote in a credential or a name cannot end its SQL string."""
    sql = _sql(_settings(client_secret="x', SCOPE '", warehouse="a'b"))  # noqa: S106  # injection probe

    assert "CLIENT_SECRET 'x'', SCOPE '''," in sql[1]
    assert sql[2].startswith("ATTACH 'a''b' AS ducklake ")


def test_repr_hides_the_client_secret():
    """Neither the settings nor the statements show the client secret when they are printed."""
    assert "client-pw" not in f"{_settings()!r} {attach_statements(_settings(), 'garage:3900')!r}"


# Attach


class _RecordingConnection:
    """Records the statements it receives and answers the autoinstall setting query."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.params: list[list[str] | None] = []

    def execute(self, query: str, params: list[str] | None = None) -> "_RecordingConnection":
        self.statements.append(query)
        self.params.append(params)
        return self

    def fetchall(self) -> list[tuple[bool]]:
        return [(False,)]


def _recorded_attach(catalog: IcebergCatalog) -> _RecordingConnection:
    conn = _RecordingConnection()
    catalog.attach(cast("duckdb.DuckDBPyConnection", conn), writer=False)
    return conn


def _attach(catalog: IcebergCatalog) -> list[str]:
    return _recorded_attach(catalog).statements


def test_attach_loads_before_it_sets():
    """The settings of httpfs exist only after it is loaded, and the S3 key must be there before ATTACH."""
    statements = _attach(_catalog())

    steps = ["LOAD httpfs", "LOAD avro", "LOAD iceberg", "SET enable_server", "CREATE OR REPLACE TEMP", "ATTACH"]
    positions = [next(i for i, sql in enumerate(statements) if sql.startswith(step)) for step in steps]
    s3_secret = next(i for i, sql in enumerate(statements) if "TYPE s3" in sql)
    assert positions == sorted(positions)
    assert s3_secret < positions[-1]


def test_attach_scopes_the_s3_key():
    """The S3 key applies to the location of the warehouse only."""
    [s3_secret] = [sql for sql in _attach(_catalog()) if "TYPE s3" in sql]

    assert "SCOPE 's3://lake/warehouse/'" in s3_secret


def test_attach_uses_the_baked_extensions():
    """ICEBERG_EXTENSION_DIRECTORY applies before the first extension loads."""
    conn = _recorded_attach(_catalog(extension_directory="/opt/duckdb/extensions"))

    assert conn.statements[:2] == ["SET extension_directory = ?", "SET autoinstall_known_extensions = false"]
    assert conn.params[0] == ["/opt/duckdb/extensions"]


def test_images_hold_what_attach_loads():
    """Each extension that attach loads is in the set that the images bake in."""
    loaded = {sql.removeprefix("LOAD ") for sql in _attach(_catalog()) if sql.startswith("LOAD ")}

    assert loaded <= set(EXTENSIONS)


# Schemas


class _SchemaConnection:
    """Raise the given error on CREATE SCHEMA."""

    def __init__(self, error: duckdb.Error) -> None:
        self._error = error

    def execute(self, query: str) -> None:
        assert query == "CREATE SCHEMA IF NOT EXISTS ducklake.silver"
        raise self._error


def _ensure_schema(error: duckdb.Error) -> None:
    _catalog().ensure_schema(cast("duckdb.DuckDBPyConnection", _SchemaConnection(error)), "silver")


def test_schema_race_loser_continues():
    """A step that loses the race to create a schema goes on, because the schema exists."""
    _ensure_schema(
        duckdb.TransactionException(
            "TransactionContext Error: Failed to commit: Failed to commit Iceberg transaction: Request to "
            "'http://lakekeeper:8181/catalog/v1/1/namespaces' returned a non-200 status code (Conflict_409), "
            """with reason: Conflict, body: {"error":{"message":"Namespace name 'silver' already exist in """
            """warehouse '1'","type":"AlreadyExistsException","code":409}}"""
        )
    )


def test_other_schema_error_is_raised():
    """A refused schema still fails the step."""
    with pytest.raises(duckdb.TransactionException, match="Forbidden_403"):
        _ensure_schema(duckdb.TransactionException("Failed to commit: non-200 status code (Forbidden_403)"))


# Factory and setup


def test_factory_returns_iceberg_catalog(monkeypatch):
    """LAKE_FORMAT=iceberg builds the catalog from the ICEBERG_* and ICEBERG_S3_* environment."""
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    for key, value in (LOCATION | LOGIN).items():
        monkeypatch.setenv(f"ICEBERG_{key.upper()}", value)
    for key, value in S3.items():
        monkeypatch.setenv(f"ICEBERG_S3_{key.upper()}", value)

    catalog = get_lake_catalog(LakeSettings(_env_file=None))

    assert isinstance(catalog, IcebergCatalog)
    assert "SCOPE 's3://lake/warehouse/'" in " ".join(_attach(catalog))


def test_factory_names_missing_s3_variables(monkeypatch):
    """A deploy with only the catalog set reads which S3 variables it still needs."""
    monkeypatch.setenv("ICEBERG_CATALOG_URL", "http://lakekeeper:8181/catalog")
    monkeypatch.setenv("ICEBERG_WAREHOUSE", "lake")
    monkeypatch.setenv("ICEBERG_AUTHORIZATION", "false")

    with pytest.raises(ValidationError, match="ICEBERG_S3_BUCKET"):
        get_lake_catalog(LakeSettings(format="iceberg", _env_file=None))


def test_initialize_makes_no_connection(monkeypatch):
    """Setup runs before the warehouse exists, so initialize must not attach."""

    def refuse() -> None:
        pytest.fail("initialize opened a connection")

    monkeypatch.setattr(duckdb, "connect", refuse)

    _catalog().initialize()
