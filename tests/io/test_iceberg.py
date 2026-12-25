from datetime import UTC, datetime, timedelta
from typing import cast

import duckdb
import pytest
from pyarrow.fs import LocalFileSystem, S3FileSystem, SubTreeFileSystem
from pydantic import ValidationError

from srdp.io.extensions import EXTENSIONS
from srdp.io.iceberg import (
    Column,
    IcebergCatalog,
    IcebergSettings,
    attach_statements,
    plan_alterations,
    warehouse_filesystem,
)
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
    """Raise the given error on the first CREATE SCHEMA. As in DuckDB, only a CREATE that succeeds shows the schema."""

    def __init__(self, error: duckdb.Error) -> None:
        self._errors = [error]
        self.sees_schema = False

    def execute(self, query: str) -> None:
        assert query == "CREATE SCHEMA IF NOT EXISTS ducklake.silver"
        if self._errors:
            raise self._errors.pop()
        self.sees_schema = True


def _ensure_schema(error: duckdb.Error) -> _SchemaConnection:
    conn = _SchemaConnection(error)
    _catalog().ensure_schema(cast("duckdb.DuckDBPyConnection", conn), "silver")
    return conn


@pytest.mark.parametrize("error", [duckdb.TransactionException, duckdb.HTTPException])
def test_schema_race_loser_continues(error):
    """A step that loses the race to create a schema goes on, and its connection sees the schema."""
    conn = _ensure_schema(
        error(
            "TransactionContext Error: Failed to commit: Failed to commit Iceberg transaction: Request to "
            "'http://lakekeeper:8181/catalog/v1/1/namespaces' returned a non-200 status code (Conflict_409), "
            """with reason: Conflict, body: {"error":{"message":"Namespace name 'silver' already exist in """
            """warehouse '1'","type":"AlreadyExistsException","code":409}}"""
        )
    )

    assert conn.sees_schema


def test_other_schema_error_is_raised():
    """A refused schema still fails the step."""
    with pytest.raises(duckdb.TransactionException, match="Forbidden_403"):
        _ensure_schema(duckdb.TransactionException("Failed to commit: non-200 status code (Forbidden_403)"))


class _FailingConnection:
    """Raise the given error on every statement and record it."""

    def __init__(self, error: duckdb.Error) -> None:
        self._error = error
        self.statements: list[str] = []

    def execute(self, query: str, _params: object = None) -> None:
        self.statements.append(query)
        raise self._error


def test_lost_connection_is_not_empty():
    """A catalog that does not answer gives its error, not an empty list of versions."""
    conn = _FailingConnection(duckdb.IOException("Could not connect to server"))

    with pytest.raises(duckdb.IOException, match="Could not connect"):
        _catalog().table_versions(cast("duckdb.DuckDBPyConnection", conn), "silver", "orders", 10)


@pytest.mark.parametrize("schema", ["", ".", "..", "a/b", "bronze/", " ", "bronze\n", "a.b", 'a"b', "*"])
def test_drop_refuses_an_odd_schema(schema):
    """A name that is not one plain directory is refused before anything is dropped, also after a good one."""
    conn = _FailingConnection(duckdb.Error("reached the catalog"))

    with pytest.raises(ValueError, match="schema name"):
        _catalog().drop_schemas(cast("duckdb.DuckDBPyConnection", conn), ["silver", schema])

    assert conn.statements == []


class _DroppingConnection:
    """Hold the tables of each schema, and fail on dropping a table of ``broken_schema``."""

    def __init__(self, tables: dict[str, list[str]], broken_schema: str) -> None:
        self.tables = tables
        self._broken_schema = broken_schema
        self._answer: list[tuple[str]] = []

    def execute(self, query: str, params: list[str] | None = None) -> "_DroppingConnection":
        if params is not None:
            self._answer = [(table,) for table in self.tables[params[1]]]
        elif query.startswith("DROP TABLE"):
            _, schema, table = query.rsplit(maxsplit=1)[-1].split(".")
            if schema == self._broken_schema:
                msg = "Could not connect to server"
                raise duckdb.IOException(msg)
            self.tables[schema].remove(table.strip('"'))
        return self

    def fetchall(self) -> list[tuple[str]]:
        return self._answer


def test_interrupted_drop_leaves_no_versions():
    """A reset that stops halfway has already dropped every register."""
    conn = _DroppingConnection(
        {"_lake": ["gold__a", "silver__b"], "gold": ["a"], "silver": ["b"]}, broken_schema="silver"
    )

    with pytest.raises(duckdb.IOException):
        _catalog().drop_schemas(cast("duckdb.DuckDBPyConnection", conn), ["gold", "silver"])

    assert conn.tables == {"_lake": [], "gold": [], "silver": ["b"]}


# Tables of dlt


@pytest.fixture
def warehouse(monkeypatch, tmp_path):
    """A local directory in place of the location of the warehouse in the bucket."""
    bucket = SubTreeFileSystem(str(tmp_path), LocalFileSystem())
    monkeypatch.setattr("srdp.io.iceberg.warehouse_filesystem", lambda _s3, _ca_cert_file: bucket)
    return tmp_path / "lake" / "warehouse"


@pytest.fixture
def lake():
    """An in-memory database under the alias of the lake."""
    with duckdb.connect() as conn:
        conn.execute("ATTACH ':memory:' AS ducklake")
        yield conn


def test_drop_dlt_tables_keeps_the_rest(warehouse, lake):
    """The tables go with their registers, files and pipeline state. Another table and pipeline keep theirs."""
    lake.execute("CREATE SCHEMA ducklake.bronze; CREATE SCHEMA ducklake._lake")
    for table in ("cdc_a", "cdc_ab"):
        lake.execute(f"CREATE TABLE ducklake.bronze.{table} (id INT)")
        lake.execute(f"CREATE TABLE ducklake._lake.bronze__{table} (id INT)")
    dropped = [
        "bronze/cdc_a/data/1.parquet",
        "bronze/cdc_a/metadata/v1.metadata.json",
        "bronze/_dlt_pipeline_state/cdc__1797000000.1__ab12.jsonl",
        "bronze/_dlt_pipeline_state/cdc__1797000000.2__cd34.jsonl",
        "bronze/_dlt_version/cdc__1797000000.1__ab12.jsonl",
    ]
    kept = [
        "bronze/cdc_ab/data/1.parquet",
        "bronze/_dlt_pipeline_state/ingest__1797000000.1__ab12.jsonl",
        "bronze/_dlt_pipeline_state/cdc__old__1797000000.1__ab12.jsonl",
        "bronze/_dlt_version/ingest__1797000000.1__ab12.jsonl",
        "bronze/_dlt_version/init",
        "silver/cdc_a/data/1.parquet",
    ]
    for key in (*dropped, *kept):
        (warehouse / key).parent.mkdir(parents=True, exist_ok=True)
        (warehouse / key).touch()

    _catalog().drop_dlt_tables(lake, "bronze", ["cdc_a", "cdc_missing"], "cdc")

    assert lake.execute("SELECT schema_name, table_name FROM duckdb_tables() ORDER BY ALL").fetchall() == [
        ("_lake", "bronze__cdc_ab"),
        ("bronze", "cdc_ab"),
    ]
    files = {str(path.relative_to(warehouse)) for path in warehouse.rglob("*") if path.is_file()}
    assert files == set(kept)


def test_drop_dlt_tables_on_empty_lake(warehouse, lake):
    """Without a schema, a table or a file there is nothing to drop, and that succeeds."""
    _catalog().drop_dlt_tables(lake, "bronze", ["cdc_a"], "cdc")

    assert not warehouse.exists()


@pytest.mark.parametrize(("schema", "table"), [("bronze", ""), ("bronze", ".."), ("bronze", "a/b"), ("..", "cdc_a")])
def test_drop_dlt_refuses_an_odd_name(schema, table):
    """A name that is not one plain directory is refused before anything is dropped, also after a good one."""
    conn = _FailingConnection(duckdb.Error("reached the catalog"))

    with pytest.raises(ValueError, match=r"not a (schema|table) name"):
        _catalog().drop_dlt_tables(cast("duckdb.DuckDBPyConnection", conn), schema, ["cdc_a", table], "cdc")

    assert conn.statements == []


# Overwrite

REF = "ducklake.silver.orders"


@pytest.mark.parametrize(
    ("current", "wanted", "expected"),
    [
        ([("id", "BIGINT")], [("id", "BIGINT")], []),
        # A new column comes first, so the table is never without columns.
        (
            [("id", "BIGINT")],
            [("code", "VARCHAR")],
            [f'ALTER TABLE {REF} ADD COLUMN "code" VARCHAR', f'ALTER TABLE {REF} DROP COLUMN "id"'],
        ),
        ([("id", "INTEGER")], [("id", "BIGINT")], [f'ALTER TABLE {REF} ALTER COLUMN "id" SET DATA TYPE BIGINT']),
        ([("x", "FLOAT")], [("x", "DOUBLE")], [f'ALTER TABLE {REF} ALTER COLUMN "x" SET DATA TYPE DOUBLE']),
        (
            [("fte", "DECIMAL(5,4)")],
            [("fte", "DECIMAL(38,4)")],
            [f'ALTER TABLE {REF} ALTER COLUMN "fte" SET DATA TYPE DECIMAL(38,4)'],
        ),
        (
            [("id", "INTEGER")],
            [("id", "VARCHAR")],
            [
                f'ALTER TABLE {REF} RENAME COLUMN "id" TO "_replaced_id"',
                f'ALTER TABLE {REF} ADD COLUMN "id" VARCHAR',
                f'ALTER TABLE {REF} DROP COLUMN "_replaced_id"',
            ],
        ),
        (
            [("we ird", "INTEGER")],
            [("we ird", "INTEGER"), ('a"b', "DATE")],
            [f'ALTER TABLE {REF} ADD COLUMN "a""b" DATE'],
        ),
    ],
    ids=["same", "other-name", "wider-integer", "wider-float", "wider-decimal", "other-type", "quoted-name"],
)
def test_plan_alterations(current, wanted, expected):
    """Each change of columns gives its own ALTER statements."""
    assert plan_alterations(REF, [Column(*c) for c in current], [Column(*c) for c in wanted]) == expected


@pytest.mark.parametrize(
    ("current", "wanted"),
    [("BIGINT", "INTEGER"), ("DECIMAL(38,4)", "DECIMAL(5,4)"), ("DECIMAL(10,2)", "DECIMAL(12,4)")],
)
def test_narrower_type_replaces_the_column(current, wanted):
    """Iceberg cannot narrow a type or change a scale, so the column is replaced."""
    [rename, add, drop] = plan_alterations(REF, [Column("x", current)], [Column("x", wanted)])

    assert (rename.split()[3], add.split(maxsplit=5)[3:], drop.split()[3]) == (
        "RENAME",
        ["ADD", "COLUMN", f'"x" {wanted}'],
        "DROP",
    )


@pytest.mark.parametrize(
    ("source", "stored"),
    [
        ("TINYINT", "INTEGER"),
        ("USMALLINT", "INTEGER"),
        ("UINTEGER", "BIGINT"),
        ("HUGEINT", "DECIMAL(38,0)"),
        ("STRUCT(n SMALLINT, code VARCHAR)[]", "STRUCT(n INTEGER, code VARCHAR)[]"),
    ],
)
def test_stored_type_is_no_change(source, stored):
    """A type that Iceberg stores wider matches the column it was written to."""
    assert plan_alterations(REF, [Column("x", stored)], [Column("x", source)]) == []


# Files

FILESYSTEM = {"access_key": "GKWRITER", "secret_key": "s3-pw", "endpoint_override": "garage:3900", "region": "garage"}


@pytest.mark.parametrize(
    ("s3", "ca_cert_file", "expected"),
    [
        ({"use_ssl": False}, "/etc/certs/ca.crt", {"scheme": "http", "tls_ca_file_path": "/etc/certs/ca.crt"}),
        ({}, "/etc/certs/ca.crt", {"scheme": "https", "tls_ca_file_path": "/etc/certs/ca.crt"}),
        ({}, None, {"scheme": "https"}),
        ({"url_style": "vhost"}, None, {"scheme": "https", "force_virtual_addressing": True}),
    ],
    ids=["http", "own-ca", "public-ca", "vhost"],
)
def test_filesystem_follows_the_settings(s3, ca_cert_file, expected):
    """The file system that deletes files uses the endpoint, the key, the CA and the URL style of the warehouse."""
    settings = IcebergS3Settings(_env_file=None, **{**S3, **s3})

    assert warehouse_filesystem(settings, ca_cert_file) == S3FileSystem(**FILESYSTEM, **expected)


# Maintenance


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("merge_small_files", (None,)),
        ("expire_snapshots", (None, datetime.now(UTC), ())),
        ("file_lock", (timedelta(seconds=1),)),
        ("delete_old_files", (None, datetime.now(UTC), timedelta(seconds=1))),
        ("delete_orphaned_files", (None, datetime.now(UTC), timedelta(seconds=1))),
    ],
)
def test_maintenance_is_refused(method, args):
    """Each maintenance method fails before it uses the connection, and points to the documentation."""
    catalog = _catalog()

    assert not catalog.has_maintenance
    with pytest.raises(NotImplementedError, match=r"iceberg.*docs/04-architecture\.md"):
        getattr(catalog, method)(*args)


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
