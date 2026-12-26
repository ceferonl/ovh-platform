# SPDX-License-Identifier: MPL-2.0
from contextlib import nullcontext
from types import SimpleNamespace

import duckdb
import pytest
from pydantic import Secret

from srdp.openmetadata import setup as openmetadata_setup
from srdp.openmetadata.client import OpenMetadataError, OpenMetadataSettings
from srdp.openmetadata.setup import (
    SourceCatalog,
    SourceColumn,
    _source_columns,
    column_type,
    ensure_admin_password,
    lake_columns,
    missing_tables,
    setup_openmetadata,
    source_edges,
    table_requests,
)

NEW = "New-pass1!"


def _edu_source(schema: str = "public") -> SourceCatalog:
    return SourceCatalog(
        service="edu_source", database="edu", schema_name=schema, bronze_tables={"course": "edu_course"}
    )


def _fake_source(monkeypatch, schema: str, rows: list[tuple[str, str, str, str]]) -> list[tuple[str, object]]:
    """Fake the source database, and return the executed queries with their parameters."""
    executed: list[tuple[str, object]] = []
    cursor = SimpleNamespace(
        execute=lambda query, parameters: executed.append((query, parameters)), fetchall=lambda: rows
    )
    connection = SimpleNamespace(cursor=lambda: nullcontext(cursor), close=lambda: None)
    monkeypatch.setattr(openmetadata_setup.psycopg2, "connect", lambda _dsn: connection)
    return executed


def _column(schema: str, table: str, column: str, data_type: str = "VARCHAR") -> SourceColumn:
    return SourceColumn(schema_name=schema, table_name=table, column_name=column, data_type=data_type)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("VARCHAR", "STRING"),
        ("BIGINT", "BIGINT"),
        ("INTEGER", "INT"),
        ("DOUBLE", "DOUBLE"),
        ("DECIMAL(9,2)", "DECIMAL"),
        ("DATE", "DATE"),
        ("TIMESTAMP WITH TIME ZONE", "TIMESTAMPZ"),
        ("BOOLEAN", "BOOLEAN"),
        ("text", "TEXT"),
        ("numeric", "NUMERIC"),
        ("MAP(VARCHAR, INTEGER)", "UNKNOWN"),
    ],
)
def test_column_type_maps(raw, expected):
    """Each raw column type maps to its OpenMetadata data type."""
    assert column_type(raw) == expected


def test_requests_group_by_table_in_order():
    """Columns keep their order and each table gets the schema FQN of the service."""
    columns = [
        _column("gold", "hr_contract", "contract_id"),
        _column("gold", "hr_contract", "fte", "DECIMAL(9,2)"),
        _column("platinum", "fte_per_ou", "ou_id"),
    ]
    requests = table_requests("srdp_ducklake", "ducklake", columns)
    assert [r.fqn for r in requests] == [
        "srdp_ducklake.ducklake.gold.hr_contract",
        "srdp_ducklake.ducklake.platinum.fte_per_ou",
    ]
    assert [c.name for c in requests[0].columns] == ["contract_id", "fte"]
    dumped = requests[0].model_dump(by_alias=True)
    assert dumped["databaseSchema"] == "srdp_ducklake.ducklake.gold"
    assert dumped["columns"][1] == {"name": "fte", "dataType": "DECIMAL", "dataTypeDisplay": "DECIMAL(9,2)"}


def test_dlt_tables_are_skipped():
    """Tables whose name starts with _dlt_ give no request."""
    assert table_requests("srdp_ducklake", "ducklake", [_column("bronze", "_dlt_loads", "load_id")]) == []


def test_missing_source_table_is_named():
    """A wanted table without a request is returned by its FQN."""
    requests = table_requests("edu_source", "edu", [_column("public", "course", "id")])
    wanted = ["edu_source.edu.public.course", "edu_source.edu.public.programme"]
    assert missing_tables(requests, wanted) == ["edu_source.edu.public.programme"]


def test_edges_follow_source():
    """Each source table links to the bronze table that the source catalog names."""
    assert source_edges(_edu_source()) == [("edu_source.edu.public.course", "srdp_ducklake.ducklake.bronze.edu_course")]


def test_source_schema_is_a_parameter(monkeypatch):
    """The schema and the table names of the source go to Postgres as query parameters."""
    executed = _fake_source(monkeypatch, "study", [])

    _source_columns(_edu_source("study"), Secret("postgresql://u:p@127.0.0.1:1/edu"))

    (query, parameters) = executed[0]
    assert "study" not in query
    assert "table_schema = %s AND table_name = ANY(%s)" in query
    assert parameters == ("study", ["course"])


@pytest.fixture
def calls(monkeypatch):
    """Fake login and change_password. ``fail`` lists the passwords that answer 401 until a password change."""
    state = {"logins": [], "changes": [], "fail": set()}

    def fake_login(base_url, email, password):
        state["logins"].append((email, password))
        if password in state["fail"] and not state["changes"]:
            msg = "HTTP 401"
            raise OpenMetadataError(msg, status=401)
        return "t"

    def fake_change(base_url, token, old, new):
        state["changes"].append((old, new))

    monkeypatch.setattr(openmetadata_setup, "login", fake_login)
    monkeypatch.setattr(openmetadata_setup, "change_password", fake_change)
    return state


def test_known_password_changes_nothing(calls):
    """A working password logs in once and changes nothing."""
    assert ensure_admin_password("http://om.invalid", NEW) == "t"
    assert calls["logins"] == [("admin@open-metadata.org", NEW)]
    assert calls["changes"] == []


def test_default_password_is_replaced(calls):
    """A 401 on the new password gives one login with admin, a change, and a login with the new one."""
    calls["fail"] = {NEW}
    assert ensure_admin_password("http://om.invalid", NEW) == "t"
    assert [p for _, p in calls["logins"]] == [NEW, "admin", NEW]
    assert calls["changes"] == [("admin", NEW)]


def test_wrong_default_stops_after_one_try(calls):
    """When admin also fails, the setup stops without a third login."""
    calls["fail"] = {NEW, "admin"}
    with pytest.raises(OpenMetadataError):
        ensure_admin_password("http://om.invalid", NEW)
    assert [p for _, p in calls["logins"]] == [NEW, "admin"]


def test_other_error_is_not_retried(monkeypatch):
    """A 500 on the first login passes through without a login with admin."""
    seen = []

    def fake_login(base_url, email, password):
        seen.append(password)
        msg = "HTTP 500"
        raise OpenMetadataError(msg, status=500)

    monkeypatch.setattr(openmetadata_setup, "login", fake_login)
    with pytest.raises(OpenMetadataError):
        ensure_admin_password("http://om.invalid", NEW)
    assert seen == [NEW]


@pytest.fixture
def lake():
    """An in-memory database under the alias of the lake."""
    with duckdb.connect() as conn:
        conn.execute("ATTACH ':memory:' AS ducklake")
        conn.execute("CREATE SCHEMA ducklake.gold")
        yield conn


def _lake_columns(conn: object) -> list[SourceColumn]:
    return lake_columns(SimpleNamespace(connect=lambda: conn))


def test_openmetadata_where_skips_lake(lake):
    """The lake columns for OpenMetadata hold no table of the technical schema ``_lake``."""
    lake.execute("CREATE SCHEMA ducklake._lake")
    for schema in ("gold", "_lake"):
        lake.execute(f"CREATE TABLE ducklake.{schema}.t (a INT)")

    assert [(column.schema_name, column.table_name) for column in _lake_columns(lake)] == [("gold", "t")]


def test_lake_columns_keep_type_and_order(lake):
    """Tables and views come sorted, with columns in table order, any name and the type text of DuckDB."""
    lake.execute("""CREATE TABLE ducklake.gold."b ""x"".y" (z DECIMAL(9,2), "a b" TIMESTAMPTZ, s STRUCT(n INT)[])""")
    lake.execute("CREATE VIEW ducklake.gold.a AS SELECT 1 AS one")

    assert _lake_columns(lake) == [
        _column("gold", "a", "one", "INTEGER"),
        _column("gold", 'b "x".y', "z", "DECIMAL(9,2)"),
        _column("gold", 'b "x".y', "a b", "TIMESTAMP WITH TIME ZONE"),
        _column("gold", 'b "x".y', "s", "STRUCT(n INTEGER)[]"),
    ]


@pytest.mark.parametrize("change", ["DROP TABLE ducklake.gold.old", "ALTER TABLE ducklake.gold.old RENAME a TO b"])
def test_broken_view_gives_no_columns(lake, change):
    """A view on a table or column that no longer exists is left out, and the other tables stay."""
    lake.execute("CREATE TABLE ducklake.gold.t (a INT); CREATE TABLE ducklake.gold.old (a INT)")
    lake.execute("CREATE VIEW ducklake.gold.broken AS SELECT a FROM ducklake.gold.old")
    lake.execute(change)

    columns = _lake_columns(lake)

    assert _column("gold", "t", "a", "INTEGER") in columns
    assert "broken" not in {column.table_name for column in columns}


class _Client:
    """Records every call and answers each with an id that names the path."""

    calls: list[tuple[str, str, object]]

    def __init__(self, *_args: object) -> None:
        pass

    def call(self, method: str, path: str, body: object = None) -> dict[str, str]:
        self.calls.append((method, path, body))
        return {"id": path.rsplit("/", 1)[-1]}


@pytest.fixture
def om_calls(monkeypatch) -> list[tuple[str, str, object]]:
    """Fake the OpenMetadata login and client, and return the recorded calls."""
    _Client.calls = []
    monkeypatch.setattr(openmetadata_setup, "ensure_admin_password", lambda _url, _password: "token")
    monkeypatch.setattr(openmetadata_setup, "OpenMetadataClient", _Client)
    return _Client.calls


def _settings() -> OpenMetadataSettings:
    return OpenMetadataSettings(url="http://om.invalid", admin_password=NEW)


def test_openmetadata_maps_lake_namespace(monkeypatch, om_calls):
    """With an iceberg catalog the lineage setting maps namespace iceberg to srdp_ducklake."""
    monkeypatch.setattr(openmetadata_setup, "lake_columns", lambda _catalog: [])
    monkeypatch.setattr(openmetadata_setup, "_source_columns", lambda _source, _dsn: [])
    monkeypatch.setattr(openmetadata_setup, "source_edges", lambda _source: [])
    catalog = SimpleNamespace(lineage_namespace="iceberg")

    setup_openmetadata(_settings(), catalog, _edu_source(), Secret("unused"))

    sent = {path: body for _, path, body in om_calls}
    assert sent["/api/v1/system/settings"] == {
        "config_type": "openLineageSettings",
        "config_value": {
            "enabled": True,
            "autoCreateEntities": True,
            "namespaceToServiceMapping": {"iceberg": "srdp_ducklake"},
            "defaultPipelineService": "openlineage",
        },
    }


def test_setup_registers_the_given_source(monkeypatch, om_calls):
    """The service, database, tables and lineage of the source come from the source catalog."""
    _fake_source(monkeypatch, "public", [("public", "course", "id", "text")])
    lake = [_column("bronze", "edu_course", "id")]
    monkeypatch.setattr(openmetadata_setup, "lake_columns", lambda _catalog: lake)
    catalog = SimpleNamespace(lineage_namespace="ducklake")

    setup_openmetadata(_settings(), catalog, _edu_source(), Secret("postgresql://u:p@127.0.0.1:1/edu"))

    puts = [(path, body) for method, path, body in om_calls if method == "PUT"]
    assert ("/api/v1/services/databaseServices", {"name": "edu_source", "serviceType": "CustomDatabase"}) in puts
    assert ("/api/v1/databases", {"name": "edu", "service": "edu_source"}) in puts
    assert [body["databaseSchema"] for path, body in puts if path == "/api/v1/tables"] == [
        "srdp_ducklake.ducklake.bronze",
        "edu_source.edu.public",
    ]
    assert [path for path, _ in puts].count("/api/v1/lineage") == 1
