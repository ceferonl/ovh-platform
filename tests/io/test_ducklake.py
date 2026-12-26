from pathlib import Path
from typing import cast

import duckdb
import pytest
from pydantic import ValidationError
from tests.lake_connection import connect_lake

from srdp.io.ducklake import (
    CatalogPath,
    DuckLakeCatalog,
    DuckLakeSettings,
    _attach_with_retry,
    catalog_data_path,
    storage_backend_from_env,
)
from srdp.io.extensions import load_extension
from srdp.io.storage import LocalStorageBackend, S3StorageBackend

S3 = {
    "bucket": "lake",
    "prefix": "dev",
    "endpoint": "s3.nl-ams.scw.cloud",
    "url_style": "path",
    "region": "nl-ams",
    "key_id": "SCWREADER",
    "secret": "reader-secret",
}


def _settings(**overrides) -> DuckLakeSettings:
    return DuckLakeSettings(_env_file=None, pg_password="pw", **overrides)  # noqa: S106  # throwaway test value


def _initialize(settings: DuckLakeSettings) -> None:
    DuckLakeCatalog(settings, CatalogPath(catalog_data_path(settings))).initialize()


# Backend selection


def test_local_settings_select_the_local_backend(tmp_path):
    backend = storage_backend_from_env(_settings(data_path=str(tmp_path / "lake")))

    assert isinstance(backend, LocalStorageBackend)
    assert backend.get_base_path() == str(tmp_path / "lake")


def test_s3_settings_come_from_the_ducklake_s3_environment(monkeypatch):
    for key, value in S3.items():
        monkeypatch.setenv(f"DUCKLAKE_S3_{key.upper()}", value)

    backend = storage_backend_from_env(_settings(storage_backend="s3"))

    assert isinstance(backend, S3StorageBackend)
    assert backend.get_base_path() == "s3://lake/dev/"


def test_s3_backend_refuses_to_start_without_its_settings():
    with pytest.raises(ValidationError):
        storage_backend_from_env(_settings(storage_backend="s3"))


def test_an_empty_storage_backend_in_the_environment_means_local(monkeypatch, tmp_path):
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "")

    backend = storage_backend_from_env(_settings(data_path=str(tmp_path / "lake")))

    assert isinstance(backend, LocalStorageBackend)


# Catalog-setup race


class _ScriptedConnection:
    """Stands in for a DuckDB connection whose ``ATTACH`` raises the scripted errors, then succeeds."""

    def __init__(self, *errors: duckdb.Error) -> None:
        self._errors = list(errors)
        self.attaches = 0

    def execute(self, query: str) -> None:
        if query.startswith("ATTACH"):
            self.attaches += 1
            if self._errors:
                raise self._errors.pop(0)


def _init_race_error() -> duckdb.Error:
    """The error a real race raises: Postgres refuses the second CREATE TABLE of the catalog's metadata."""
    return duckdb.Error(
        'Failed to initialize DuckLake: Failed to execute query "CREATE TABLE "public"."ducklake_metadata"(...)": '
        "ERROR:  duplicate key value violates unique constraint ... already exists."
    )


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr("srdp.io.ducklake.time.sleep", slept.append)
    return slept


def test_an_attach_that_loses_the_catalog_setup_race_is_retried(sleeps):
    conn = _ScriptedConnection(_init_race_error())

    _attach_with_retry(conn, "ATTACH 'ducklake:...' AS ducklake")

    assert conn.attaches == 2
    assert sleeps == [1]


def test_the_attach_retry_gives_up_after_three_attempts(sleeps):
    conn = _ScriptedConnection(_init_race_error(), _init_race_error(), _init_race_error())

    with pytest.raises(duckdb.Error, match="already exists"):
        _attach_with_retry(conn, "ATTACH 'ducklake:...' AS ducklake")

    assert conn.attaches == 3
    assert sleeps == [1, 1]


def test_any_other_attach_error_fails_at_once(sleeps):
    conn = _ScriptedConnection(duckdb.IOException("could not connect to server"))

    with pytest.raises(duckdb.IOException):
        _attach_with_retry(conn, "ATTACH 'ducklake:...' AS ducklake")

    assert conn.attaches == 1
    assert sleeps == []


# Extensions


class _RecordingConnection:
    """Records the statements it receives and answers the autoinstall setting query."""

    def __init__(self, *, autoinstall: bool) -> None:
        self.autoinstall = autoinstall
        self.statements: list[str] = []
        self.closed = False

    def execute(self, query: str) -> "_RecordingConnection":
        self.statements.append(query)
        return self

    def fetchall(self) -> list[tuple[bool]]:
        return [(self.autoinstall,)]

    def close(self) -> None:
        self.closed = True


def test_extension_installs_before_load() -> None:
    """A connection that may download extensions (local development) runs INSTALL first."""
    conn = _RecordingConnection(autoinstall=True)

    load_extension(conn, "ducklake")

    assert conn.statements[-2:] == ["INSTALL ducklake", "LOAD ducklake"]


def test_extension_only_loads_offline() -> None:
    """With the extension directory set, nothing is downloaded at start."""
    conn = _RecordingConnection(autoinstall=False)

    load_extension(conn, "ducklake")

    assert conn.statements[-1] == "LOAD ducklake"
    assert "INSTALL ducklake" not in conn.statements


# Catalog initialization


def test_a_local_catalog_path_creates_no_directory(tmp_path: Path) -> None:
    """The setup container has no data volume on Kubernetes, so naming the path must not create it."""
    lake = tmp_path / "lake"

    assert catalog_data_path(_settings(data_path=str(lake))) == str(lake.resolve())
    assert not lake.exists()


def test_an_s3_catalog_path_needs_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The path is bucket and prefix, so the setup service needs no storage key to create the catalog."""
    for name, value in (
        ("bucket", "lake"),
        ("prefix", "dev"),
        ("endpoint", "s3.nl-ams.scw.cloud"),
        ("url_style", "path"),
        ("region", "nl-ams"),
    ):
        monkeypatch.setenv(f"DUCKLAKE_S3_{name.upper()}", value)

    assert catalog_data_path(_settings(storage_backend="s3")) == "s3://lake/dev/"


def test_initialize_catalog_attaches_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first attach creates the catalog tables, and the connection closes after it."""
    conn = _RecordingConnection(autoinstall=False)
    monkeypatch.setattr(duckdb, "connect", lambda: conn)

    _initialize(_settings(pg_user="ducklake_writer", pg_db="ducklake", data_path="/data/ducklake"))

    attach = [s for s in conn.statements if s.startswith("ATTACH")]
    assert len(attach) == 1
    assert "user=''ducklake_writer''" in attach[0]
    assert "DATA_PATH '/data/ducklake'" in attach[0]
    assert conn.closed


def test_pool_limit_is_set_before_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    """A catalog connection caps its Postgres pool before it attaches."""
    conn = _RecordingConnection(autoinstall=False)
    monkeypatch.setattr(duckdb, "connect", lambda: conn)

    connect_lake(_settings())

    attach = next(i for i, s in enumerate(conn.statements) if s.startswith("ATTACH"))
    assert conn.statements.index("SET pg_pool_max_connections = 64") < attach


def test_an_s3_catalog_loads_httpfs(monkeypatch: pytest.MonkeyPatch) -> None:
    """DuckLake checks an s3:// data path at attach, which needs httpfs loaded without autoload."""
    conn = _RecordingConnection(autoinstall=False)
    monkeypatch.setattr(duckdb, "connect", lambda: conn)
    for name, value in (
        ("bucket", "lake"),
        ("endpoint", "s3.nl-ams.scw.cloud"),
        ("url_style", "path"),
        ("region", "nl-ams"),
    ):
        monkeypatch.setenv(f"DUCKLAKE_S3_{name.upper()}", value)

    _initialize(_settings(storage_backend="s3"))

    assert conn.statements.index("LOAD httpfs") < next(
        i for i, s in enumerate(conn.statements) if s.startswith("ATTACH")
    )


def test_connection_string_has_no_password() -> None:
    """The connection string names the catalog and the role, and leaves out the password."""
    assert _settings().pg_connection_string == "host='localhost' port='5432' dbname='ducklake' user='postgres'"


def test_connection_string_quotes_for_libpq() -> None:
    """A space, quote or backslash stays inside its libpq value."""
    assert _settings(pg_user="a b'c\\d").pg_connection_string.endswith("user='a b\\'c\\\\d'")


class _SchemaConnection:
    """Raise the given error on CREATE SCHEMA."""

    def __init__(self, error: duckdb.Error) -> None:
        self._error = error

    def execute(self, query: str) -> None:
        assert query == "CREATE SCHEMA IF NOT EXISTS ducklake.silver"
        raise self._error


def _schema_error(conflict: str) -> duckdb.Error:
    msg = (
        "TransactionContext Error: Failed to commit: Failed to commit DuckLake transaction.\n"
        f'Transaction conflict - attempting to create schema with name "silver" - but another transaction {conflict}'
    )
    return duckdb.TransactionException(msg)


def test_schema_race_loser_continues(tmp_path: Path) -> None:
    """A step that loses the race to create a schema goes on, because the schema exists."""
    conn = _SchemaConnection(_schema_error("has created a schema with this name already"))
    DuckLakeCatalog(_settings(), LocalStorageBackend(str(tmp_path))).ensure_schema(
        cast("duckdb.DuckDBPyConnection", conn), "silver"
    )


def test_other_schema_conflict_is_raised(tmp_path: Path) -> None:
    """Any other transaction conflict on the schema still fails the step."""
    conn = _SchemaConnection(_schema_error("has dropped it"))
    with pytest.raises(duckdb.TransactionException, match="has dropped it"):
        DuckLakeCatalog(_settings(), LocalStorageBackend(str(tmp_path))).ensure_schema(
            cast("duckdb.DuckDBPyConnection", conn), "silver"
        )


# Tuning options


@pytest.mark.parametrize(
    ("value", "stored"),
    [("1", "1"), ("64000000", "64000000"), ("9007199254740992", "9007199254740992")],
)
@pytest.mark.usefixtures("ducklake_env")
def test_a_writer_sets_the_target_file_size(monkeypatch, value, stored):
    """The number of bytes in the environment ends up unchanged in the options of a real catalog."""
    monkeypatch.setenv("DUCKLAKE_TARGET_FILE_SIZE", value)
    settings = _settings()

    with duckdb.connect() as conn:
        DuckLakeCatalog(settings, storage_backend_from_env(settings)).attach(conn, writer=True)
        rows = conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'target_file_size'").fetchall()

    assert rows == [(stored,)]


@pytest.mark.parametrize("value", ["0", "-5", "1.5", "64MB", "lots", "9007199254740993"])
def test_an_invalid_target_file_size_is_named(monkeypatch, value):
    """The settings refuse the value before any connection, and the error repeats it."""
    monkeypatch.setenv("DUCKLAKE_TARGET_FILE_SIZE", value)

    with pytest.raises(ValidationError) as exc:
        _settings()

    assert [error["loc"] for error in exc.value.errors()] == [("target_file_size",)]
    assert f"got '{value}'" in str(exc.value)


# Tables of dlt


def test_drop_dlt_tables_keeps_the_rest(ducklake_settings):
    """The tables go with the state and version rows of the pipeline. Another table and pipeline keep theirs."""
    catalog = DuckLakeCatalog(ducklake_settings, storage_backend_from_env(ducklake_settings))
    with catalog.connect(writer=True) as conn:
        conn.execute("CREATE SCHEMA ducklake.bronze")
        for table in ("cdc_a", "cdc_ab"):
            conn.execute(f"CREATE TABLE ducklake.bronze.{table} (id INT)")
        for table, column in (("_dlt_pipeline_state", "pipeline_name"), ("_dlt_version", "schema_name")):
            conn.execute(f"CREATE TABLE ducklake.bronze.{table} AS SELECT unnest(['cdc', 'ingest']) AS {column}")

        catalog.drop_dlt_tables(conn, "bronze", ["cdc_a", "cdc_missing"], "cdc")

        tables = conn.execute(
            "SELECT table_name FROM duckdb_tables() WHERE database_name = 'ducklake' ORDER BY table_name"
        ).fetchall()
        assert tables == [("_dlt_pipeline_state",), ("_dlt_version",), ("cdc_ab",)]
        assert conn.execute("SELECT * FROM ducklake.bronze._dlt_pipeline_state").fetchall() == [("ingest",)]
        assert conn.execute("SELECT * FROM ducklake.bronze._dlt_version").fetchall() == [("ingest",)]


def test_drop_dlt_tables_on_empty_lake(ducklake_settings):
    """Without the schema there is nothing to drop, and that succeeds."""
    catalog = DuckLakeCatalog(ducklake_settings, storage_backend_from_env(ducklake_settings))
    with catalog.connect(writer=True) as conn:
        catalog.drop_dlt_tables(conn, "bronze", ["cdc_a"], "cdc")

        assert conn.execute("SELECT * FROM duckdb_tables() WHERE schema_name = 'bronze'").fetchall() == []
