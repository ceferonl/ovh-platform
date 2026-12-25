# SPDX-License-Identifier: MPL-2.0
"""Tests for the hr values of the OpenMetadata catalog and its check command."""

import importlib

import dagster as dg
import pytest

from etl.catalog import HR_CATALOG, HR_EXPECTATION
from etl.cli import main
from srdp.io.lake import table_ref
from srdp.openmetadata import check as openmetadata_check
from srdp.openmetadata.check import CatalogState, expected_tables
from srdp.openmetadata.client import OpenMetadataClient, OpenMetadataError
from srdp.openmetadata.setup import SourceColumn, source_edges

PLATINUM_FQN = "srdp_ducklake.ducklake.platinum.fte_per_ou"
SOURCE_TABLES = {
    "hr_source.hr.public.organisation_unit",
    "hr_source.hr.public.employee",
    "hr_source.hr.public.contract",
}


def _graph(*specs: dg.AssetsDefinition | dg.AssetSpec):
    return dg.Definitions(assets=list(specs)).resolve_asset_graph()


def test_expected_holds_source_and_assets():
    """An asset key maps to its DuckLake FQN next to the three source tables."""

    @dg.asset(key=["platinum", "fte_per_ou"])
    def fte_per_ou() -> None: ...

    tables = expected_tables(_graph(fte_per_ou).asset_nodes, HR_CATALOG)
    assert tables == {PLATINUM_FQN, *SOURCE_TABLES}


def test_hr_source_edges_point_to_bronze():
    """Each HR source table links to its bronze table."""
    assert source_edges(HR_CATALOG) == [
        ("hr_source.hr.public.organisation_unit", "srdp_ducklake.ducklake.bronze.hr_organisation_unit"),
        ("hr_source.hr.public.employee", "srdp_ducklake.ducklake.bronze.hr_employee"),
        ("hr_source.hr.public.contract", "srdp_ducklake.ducklake.bronze.hr_contract"),
    ]


def test_hr_lineage_table_is_platinum():
    """The check asks for the lineage of the platinum table of hr."""
    assert HR_EXPECTATION.lineage_table == PLATINUM_FQN
    assert HR_EXPECTATION.source == HR_CATALOG


def _env(monkeypatch: pytest.MonkeyPatch, ducklake_tables: list[tuple[str, str]] | None = None) -> None:
    monkeypatch.setenv("OPENMETADATA_URL", "http://om.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "pw")
    monkeypatch.setattr(openmetadata_check, "login", lambda *_: "t")
    columns = [
        SourceColumn(schema_name=schema, table_name=table, column_name="id", data_type="integer")
        for schema, table in (ducklake_tables if ducklake_tables is not None else _all_ducklake_tables())
    ]
    monkeypatch.setattr(openmetadata_check, "ducklake_columns", lambda _catalog: columns)


def _all_ducklake_tables() -> list[tuple[str, str]]:
    keys = importlib.import_module("etl.definitions").defs.resolve_asset_graph().get_all_asset_keys()
    refs = [table_ref(list(key.path)).split(".")[1:] for key in keys]
    return sorted((schema, table) for schema, table in refs)


def test_main_exits_1_on_missing(monkeypatch, capsys, minimal_env):
    """A missing table writes MISSING: and exits 1."""
    _env(monkeypatch)
    monkeypatch.setattr(
        openmetadata_check,
        "fetch_state",
        lambda *_: CatalogState(version="2.1.2", tables=set(), platinum_upstream_edges=0),
    )
    with pytest.raises(SystemExit) as exit_info:
        main(["check-openmetadata"])
    assert exit_info.value.code == 1
    assert "MISSING: table " in capsys.readouterr().out


def test_main_passes_on_complete(monkeypatch, capsys, minimal_env):
    """A complete catalog exits normally and reports the upstream edges."""
    _env(monkeypatch)

    def complete(_client: OpenMetadataClient, expected: set[str], _lineage_table: str) -> CatalogState:
        return CatalogState(version="2.1.2", tables=expected, platinum_upstream_edges=1)

    monkeypatch.setattr(openmetadata_check, "fetch_state", complete)
    main(["check-openmetadata"])
    assert "platinum upstream edges: 1" in capsys.readouterr().out


def test_main_reports_absent_without_failing(monkeypatch, capsys, minimal_env):
    """A table that is not in DuckLake gets an info line and no MISSING line."""
    gone = ("platinum", "fte_per_ou")
    _env(monkeypatch, [table for table in _all_ducklake_tables() if table != gone])

    def complete(_client: OpenMetadataClient, expected: set[str], _lineage_table: str) -> CatalogState:
        return CatalogState(version="2.1.2", tables=expected, platinum_upstream_edges=1)

    monkeypatch.setattr(openmetadata_check, "fetch_state", complete)
    main(["check-openmetadata"])
    out = capsys.readouterr().out
    assert f"not in DuckLake: {PLATINUM_FQN}" in out
    assert "MISSING:" not in out


def test_main_exits_1_on_error(monkeypatch, minimal_env):
    """An OpenMetadataError exits 1."""
    _env(monkeypatch)

    def refuse(*_: str) -> str:
        msg = "HTTP 401"
        raise OpenMetadataError(msg, status=401)

    monkeypatch.setattr(openmetadata_check, "login", refuse)
    with pytest.raises(SystemExit) as exit_info:
        main(["check-openmetadata"])
    assert exit_info.value.code == 1
