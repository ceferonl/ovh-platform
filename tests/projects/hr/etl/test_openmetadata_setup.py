# SPDX-License-Identifier: MPL-2.0
"""Tests for the OpenMetadata setup command of hr on the routes with and without CDC."""

import urllib.parse

import pytest
from pydantic import JsonValue

from etl.cli import main
from seed.source import TABLES
from srdp.openmetadata import setup as openmetadata_setup
from srdp.openmetadata.setup import SourceColumn

TABLE_PATH = "/api/v1/tables/name/"
LINEAGE_PATH = "/api/v1/lineage"


@pytest.fixture
def edges(minimal_env, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Fake OpenMetadata and the source database, and return the lineage edges that the setup sends."""
    sent: list[tuple[str, str]] = []

    class Client:
        """Answer a table lookup with the table name as id, and record each lineage edge."""

        def __init__(self, _base_url: str, _token: str) -> None: ...

        def call(self, method: str, path: str, body: JsonValue = None) -> JsonValue:
            if method == "GET":
                return {"id": urllib.parse.unquote(path.removeprefix(TABLE_PATH))}
            if path == LINEAGE_PATH:
                sent.append((body["edge"]["fromEntity"]["id"], body["edge"]["toEntity"]["id"]))
            return {}

    monkeypatch.setenv("OPENMETADATA_URL", "http://om.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    monkeypatch.setattr(openmetadata_setup, "ensure_admin_password", lambda *_: "token")
    monkeypatch.setattr(openmetadata_setup, "OpenMetadataClient", Client)
    monkeypatch.setattr(openmetadata_setup, "_source_columns", lambda *_: _columns("public", ""))
    return sent


def _columns(schema: str, prefix: str) -> list[SourceColumn]:
    return [
        SourceColumn(schema_name=schema, table_name=f"{prefix}{table}", column_name="id", data_type="text")
        for table in TABLES
    ]


def _fill_bronze(monkeypatch: pytest.MonkeyPatch, prefix: str) -> None:
    monkeypatch.setattr(openmetadata_setup, "lake_columns", lambda _catalog: _columns("bronze", prefix))


def _edges_to(prefix: str) -> list[tuple[str, str]]:
    return [
        (f"hr_source.hr.public.{table}", f"srdp_ducklake.ducklake.bronze.{prefix}{table}")
        for table in ("organisation_unit", "employee", "contract")
    ]


def test_cdc_setup_links_cdc_bronze(edges, cdc_env, monkeypatch):
    """With CDC on and only hr_cdc tables in bronze, the setup succeeds and links each source table."""
    _fill_bronze(monkeypatch, "hr_cdc_")
    main(["openmetadata-setup"])
    assert edges == _edges_to("hr_cdc_")


@pytest.mark.parametrize("servers", [None, ""])
def test_setup_without_cdc_links_bronze(servers, edges, monkeypatch):
    """With the CDC variable absent or empty, the setup links each source table to its hr table."""
    if servers is None:
        monkeypatch.delenv("HR_CDC_BOOTSTRAP_SERVERS", raising=False)
    else:
        monkeypatch.setenv("HR_CDC_BOOTSTRAP_SERVERS", servers)
    _fill_bronze(monkeypatch, "hr_")
    main(["openmetadata-setup"])
    assert edges == _edges_to("hr_")


def test_cdc_setup_reports_missing_bronze(edges, cdc_env, monkeypatch, capsys):
    """With CDC on and no hr_cdc tables in bronze, the setup names them, sends no edge and exits 1."""
    _fill_bronze(monkeypatch, "hr_")
    with pytest.raises(SystemExit) as exit_info:
        main(["openmetadata-setup"])
    assert exit_info.value.code == 1
    assert edges == []
    assert capsys.readouterr().out.splitlines() == [f"MISSING: table {target}" for _, target in _edges_to("hr_cdc_")]
