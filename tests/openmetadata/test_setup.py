# SPDX-License-Identifier: MPL-2.0
from types import SimpleNamespace

import duckdb
import pytest

from srdp.openmetadata import setup as openmetadata_setup
from srdp.openmetadata.client import OpenMetadataError
from srdp.openmetadata.setup import (
    SourceColumn,
    column_type,
    ensure_admin_password,
    missing_tables,
    source_edges,
    table_requests,
)

NEW = "New-pass1!"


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
    requests = table_requests("hr_source", "hr", [_column("public", "employee", "id")])
    wanted = ["hr_source.hr.public.employee", "hr_source.hr.public.contract"]
    assert missing_tables(requests, wanted) == ["hr_source.hr.public.contract"]


def test_source_edges_point_to_bronze():
    """Each HR source table links to its bronze table."""
    assert source_edges() == [
        ("hr_source.hr.public.organisation_unit", "srdp_ducklake.ducklake.bronze.hr_organisation_unit"),
        ("hr_source.hr.public.employee", "srdp_ducklake.ducklake.bronze.hr_employee"),
        ("hr_source.hr.public.contract", "srdp_ducklake.ducklake.bronze.hr_contract"),
    ]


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


def test_openmetadata_where_skips_lake(monkeypatch):
    """The DuckLake columns for OpenMetadata hold no table of the technical schema ``_lake``."""
    conn = duckdb.connect()
    conn.execute("ATTACH ':memory:' AS ducklake")
    for schema in ("gold", "_lake"):
        conn.execute(f"CREATE SCHEMA ducklake.{schema}")
        conn.execute(f"CREATE TABLE ducklake.{schema}.t (a INT)")
    catalog = SimpleNamespace(connect=lambda: conn)
    monkeypatch.setattr(openmetadata_setup, "get_lake_catalog", lambda _settings: catalog)

    columns = openmetadata_setup.ducklake_columns()

    assert [(column.schema_name, column.table_name) for column in columns] == [("gold", "t")]


def test_openmetadata_maps_lake_namespace(monkeypatch):
    """With LAKE_FORMAT=iceberg the lineage setting maps namespace iceberg to srdp_ducklake."""
    sent: dict[str, object] = {}

    class _Client:
        def __init__(self, *_args: object) -> None:
            pass

        def call(self, _method: str, path: str, body: object = None) -> dict[str, str]:
            sent[path] = body
            return {"id": "1"}

    monkeypatch.setenv("LAKE_FORMAT", "iceberg")
    monkeypatch.setattr(openmetadata_setup, "credentials", lambda _settings: ("http://om.invalid", NEW))
    monkeypatch.setattr(openmetadata_setup, "ensure_admin_password", lambda _url, _password: "token")
    monkeypatch.setattr(openmetadata_setup, "OpenMetadataClient", _Client)
    monkeypatch.setattr(openmetadata_setup, "ducklake_columns", list)
    monkeypatch.setattr(openmetadata_setup, "_source_columns", list)
    monkeypatch.setattr(openmetadata_setup, "source_edges", list)

    openmetadata_setup.main()

    assert sent["/api/v1/system/settings"] == {
        "config_type": "openLineageSettings",
        "config_value": {
            "enabled": True,
            "autoCreateEntities": True,
            "namespaceToServiceMapping": {"iceberg": "srdp_ducklake"},
            "defaultPipelineService": "openlineage",
        },
    }
