# SPDX-License-Identifier: MPL-2.0
"""Tests for the smoke test of the OpenMetadata catalog and lineage."""

import importlib

import dagster as dg
import pytest
from pydantic import JsonValue

from etl import openmetadata_check
from etl.gold_ods import ODS_IO_MANAGER_KEY, OdsIOManager
from etl.lineage_check import ods_asset_keys
from etl.openmetadata import OpenMetadataClient, OpenMetadataError
from etl.openmetadata_check import (
    PLATINUM_FQN,
    CatalogState,
    expected_tables,
    fetch_state,
    main,
    missing_lines,
    split_absent,
)
from etl.openmetadata_setup import SourceColumn
from srdp.io.ducklake import asset_key_path_to_table_ref

SOURCE_TABLES = {
    "hr_source.hr.public.organisation_unit",
    "hr_source.hr.public.employee",
    "hr_source.hr.public.contract",
}


class FakeClient(OpenMetadataClient):
    """Answers the three read calls of the check from fixed data."""

    def __init__(self, known: set[str], edges: dict[str, JsonValue]) -> None:
        """Store the known tables and the upstream edges."""
        super().__init__("http://om.invalid", "t")
        self.known = known
        self.edges = edges
        self.paths: list[str] = []

    def call(self, method: str, path: str, body: JsonValue = None) -> JsonValue:  # noqa: ARG002
        """Answer one GET like OpenMetadata."""
        self.paths.append(path)
        if path == "/api/v1/system/version":
            return {"version": "2.1.2", "revision": "x"}
        if path.startswith("/api/v1/tables/name/"):
            fqn = path.removeprefix("/api/v1/tables/name/")
            if fqn in self.known:
                return {"fullyQualifiedName": fqn}
            msg = "HTTP 404"
            raise OpenMetadataError(msg, status=404)
        if path.startswith("/api/v1/lineage/getLineage?"):
            return {"nodes": {}, "upstreamEdges": self.edges}
        raise AssertionError(path)


def _graph(*specs: dg.AssetsDefinition | dg.AssetSpec):
    return dg.Definitions(assets=list(specs), resources={ODS_IO_MANAGER_KEY: OdsIOManager()}).resolve_asset_graph()


def test_expected_holds_source_and_assets():
    """An asset key maps to its DuckLake FQN next to the three source tables."""

    @dg.asset(key=["platinum", "fte_per_ou"])
    def fte_per_ou() -> None: ...

    tables = expected_tables(_graph(fte_per_ou).asset_nodes)
    assert tables == {PLATINUM_FQN, *SOURCE_TABLES}


def test_ods_asset_is_no_expected_table():
    """An ODS asset has no DuckLake table, so it is no expected table."""

    @dg.asset(key="gold_ods", io_manager_key=ODS_IO_MANAGER_KEY)
    def gold_ods() -> None: ...

    @dg.asset(key=["gold", "hr_employee"])
    def gold_employee() -> None: ...

    tables = expected_tables(_graph(gold_ods, gold_employee).asset_nodes, ods_asset_keys([gold_ods, gold_employee]))

    assert tables == {"srdp_ducklake.ducklake.gold.hr_employee", *SOURCE_TABLES}


def test_openmetadata_skips_external_assets():
    """expected_tables gives no table for an external asset."""

    @dg.asset(key=["gold", "hr_employee"])
    def gold_employee() -> None: ...

    graph = _graph(gold_employee, dg.AssetSpec(key=["hhs_api", "oeapi_persons"]))

    assert expected_tables(graph.asset_nodes) == {"srdp_ducklake.ducklake.gold.hr_employee", *SOURCE_TABLES}


def test_complete_catalog_gives_no_lines():
    """With every table and an upstream edge the check reports nothing."""
    state = CatalogState(version="2.1.2", tables={PLATINUM_FQN}, platinum_upstream_edges=2)
    assert missing_lines({PLATINUM_FQN}, state) == []


def test_missing_table_and_lineage_listed():
    """A missing table and missing lineage each give one sorted line."""
    state = CatalogState(version="2.1.2", tables=set(), platinum_upstream_edges=0)
    assert missing_lines({PLATINUM_FQN}, state) == [f"lineage upstream of {PLATINUM_FQN}", f"table {PLATINUM_FQN}"]


def test_fetch_state_reads_version_tables_edges():
    """fetch_state keeps found tables, treats 404 as missing and counts the upstream edge map."""
    client = FakeClient({PLATINUM_FQN}, {"a": {}, "b": {}})
    state = fetch_state(client, {PLATINUM_FQN, "x.y.z.w"})
    assert state == CatalogState(version="2.1.2", tables={PLATINUM_FQN}, platinum_upstream_edges=2)
    assert any("upstreamDepth=1&downstreamDepth=0" in path for path in client.paths)


def test_fetch_state_raises_on_other_http_error():
    """An HTTP error other than 404 is not a missing table."""

    class Broken(FakeClient):
        def call(self, method: str, path: str, body: JsonValue = None) -> JsonValue:
            """Fail every table lookup with a 500."""
            if path.startswith("/api/v1/tables/name/"):
                msg = "HTTP 500"
                raise OpenMetadataError(msg, status=500)
            return super().call(method, path, body)

    with pytest.raises(OpenMetadataError, match="500"):
        fetch_state(Broken(set(), {}), {PLATINUM_FQN})


def _env(monkeypatch: pytest.MonkeyPatch, ducklake_tables: list[tuple[str, str]] | None = None) -> None:
    monkeypatch.setenv("OPENMETADATA_URL", "http://om.invalid:8585")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "pw")
    monkeypatch.setattr(openmetadata_check, "login", lambda *_: "t")
    columns = [
        SourceColumn(schema_name=schema, table_name=table, column_name="id", data_type="integer")
        for schema, table in (ducklake_tables if ducklake_tables is not None else _all_ducklake_tables())
    ]
    monkeypatch.setattr(openmetadata_check, "ducklake_columns", lambda: columns)


def _all_ducklake_tables() -> list[tuple[str, str]]:
    keys = importlib.import_module("etl.definitions").defs.resolve_asset_graph().get_all_asset_keys()
    refs = [asset_key_path_to_table_ref(list(key.path)).split(".")[1:] for key in keys]
    return sorted((schema, table) for schema, table in refs)


def test_split_absent_keeps_source_tables():
    """A source table stays checked, a DuckLake table that is not in DuckLake is absent."""
    source = "hr_source.hr.public.employee"
    present = "srdp_ducklake.ducklake.gold.hr_employee"
    gone = "srdp_ducklake.ducklake.bronze.hr_cdc_employee"
    checked, absent = split_absent({source, present, gone}, {present})
    assert (checked, absent) == ({source, present}, {gone})


def test_main_exits_1_on_missing(monkeypatch, capsys, minimal_env):
    """A missing table writes MISSING: and exits 1."""
    _env(monkeypatch)
    monkeypatch.setattr(
        openmetadata_check,
        "fetch_state",
        lambda *_: CatalogState(version="2.1.2", tables=set(), platinum_upstream_edges=0),
    )
    with pytest.raises(SystemExit) as exit_info:
        main()
    assert exit_info.value.code == 1
    assert "MISSING: table " in capsys.readouterr().out


def test_main_passes_on_complete(monkeypatch, capsys, minimal_env):
    """A complete catalog exits normally and reports the upstream edges."""
    _env(monkeypatch)

    def complete(_client: OpenMetadataClient, expected: set[str]) -> CatalogState:
        return CatalogState(version="2.1.2", tables=expected, platinum_upstream_edges=1)

    monkeypatch.setattr(openmetadata_check, "fetch_state", complete)
    main()
    assert "platinum upstream edges: 1" in capsys.readouterr().out


def test_main_reports_absent_without_failing(monkeypatch, capsys, minimal_env):
    """A table that is not in DuckLake gets an info line and no MISSING line."""
    gone = ("platinum", "fte_per_ou")
    _env(monkeypatch, [table for table in _all_ducklake_tables() if table != gone])

    def complete(_client: OpenMetadataClient, expected: set[str]) -> CatalogState:
        return CatalogState(version="2.1.2", tables=expected, platinum_upstream_edges=1)

    monkeypatch.setattr(openmetadata_check, "fetch_state", complete)
    main()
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
        main()
    assert exit_info.value.code == 1
