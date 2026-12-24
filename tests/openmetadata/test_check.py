# SPDX-License-Identifier: MPL-2.0
"""Tests for the check of the OpenMetadata catalog and lineage."""

import dagster as dg
import pytest
from pydantic import JsonValue

from srdp.lineage.check import ods_asset_keys
from srdp.ods.assets import ODS_IO_MANAGER_KEY, OdsIOManager
from srdp.openmetadata import check as openmetadata_check
from srdp.openmetadata.check import (
    CatalogExpectation,
    CatalogState,
    check_openmetadata,
    expected_tables,
    fetch_state,
    missing_lines,
    split_absent,
)
from srdp.openmetadata.client import OpenMetadataClient, OpenMetadataError, OpenMetadataSettings
from srdp.openmetadata.setup import SourceCatalog, SourceColumn

EDU = SourceCatalog(service="edu_source", database="edu", schema_name="study", bronze_tables={"course": "edu_course"})
SOURCE_TABLES = {"edu_source.edu.study.course"}
LINEAGE_TABLE = "srdp_ducklake.ducklake.platinum.ects_per_programme"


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


def _graph(*specs: dg.AssetsDefinition | dg.AssetSpec):
    return dg.Definitions(assets=list(specs), resources={ODS_IO_MANAGER_KEY: OdsIOManager()}).resolve_asset_graph()


def test_ods_asset_is_no_expected_table():
    """An ODS asset has no DuckLake table, so it is no expected table."""

    @dg.asset(key="gold_ods", io_manager_key=ODS_IO_MANAGER_KEY)
    def gold_ods() -> None: ...

    @dg.asset(key=["gold", "edu_course"])
    def gold_course() -> None: ...

    tables = expected_tables(_graph(gold_ods, gold_course).asset_nodes, EDU, ods_asset_keys([gold_ods, gold_course]))

    assert tables == {"srdp_ducklake.ducklake.gold.edu_course", *SOURCE_TABLES}


def test_openmetadata_skips_external_assets():
    """expected_tables gives no table for an external asset."""

    @dg.asset(key=["gold", "edu_course"])
    def gold_course() -> None: ...

    graph = _graph(gold_course, dg.AssetSpec(key=["oeapi", "oeapi_courses"]))

    assert expected_tables(graph.asset_nodes, EDU) == {"srdp_ducklake.ducklake.gold.edu_course", *SOURCE_TABLES}


def test_complete_catalog_gives_no_lines():
    """With every table and an upstream edge the check reports nothing."""
    state = CatalogState(version="2.1.2", tables={LINEAGE_TABLE}, platinum_upstream_edges=2)
    assert missing_lines({LINEAGE_TABLE}, state, LINEAGE_TABLE) == []


def test_missing_table_and_lineage_listed():
    """A missing table and missing lineage each give one sorted line."""
    state = CatalogState(version="2.1.2", tables=set(), platinum_upstream_edges=0)
    assert missing_lines({LINEAGE_TABLE}, state, LINEAGE_TABLE) == [
        f"lineage upstream of {LINEAGE_TABLE}",
        f"table {LINEAGE_TABLE}",
    ]


def test_fetch_state_reads_version_tables_edges():
    """fetch_state keeps found tables, treats 404 as missing and counts the upstream edge map."""
    client = FakeClient({LINEAGE_TABLE}, {"a": {}, "b": {}})
    state = fetch_state(client, {LINEAGE_TABLE, "x.y.z.w"}, LINEAGE_TABLE)
    assert state == CatalogState(version="2.1.2", tables={LINEAGE_TABLE}, platinum_upstream_edges=2)
    assert any("ects_per_programme&" in p and "upstreamDepth=1&downstreamDepth=0" in p for p in client.paths)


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
        fetch_state(Broken(set(), {}), {LINEAGE_TABLE}, LINEAGE_TABLE)


def test_split_absent_keeps_source_tables():
    """A source table stays checked, a DuckLake table that is not in DuckLake is absent."""
    source = "edu_source.edu.study.course"
    present = "srdp_ducklake.ducklake.gold.edu_course"
    gone = "srdp_ducklake.ducklake.bronze.edu_cdc_course"
    checked, absent = split_absent({source, present, gone}, {present})
    assert (checked, absent) == ({source, present}, {gone})


def test_check_follows_expectation(monkeypatch, capsys):
    """The check looks up the source tables and the lineage table of the expectation."""

    @dg.asset(key=["platinum", "ects_per_programme"])
    def ects_per_programme() -> None: ...

    client = FakeClient({*SOURCE_TABLES, LINEAGE_TABLE}, {})
    columns = [SourceColumn(schema_name="platinum", table_name="ects_per_programme", column_name="id", data_type="int")]
    monkeypatch.setattr(openmetadata_check, "login", lambda *_: "t")
    monkeypatch.setattr(openmetadata_check, "OpenMetadataClient", lambda *_: client)
    monkeypatch.setattr(openmetadata_check, "ducklake_columns", lambda _catalog: columns)
    settings = OpenMetadataSettings(url="http://om.invalid", admin_password="x")  # noqa: S106  # throwaway test value
    expectation = CatalogExpectation(source=EDU, lineage_table=LINEAGE_TABLE)

    with pytest.raises(SystemExit) as exit_info:
        check_openmetadata(settings, object(), dg.Definitions(assets=[ects_per_programme]), expectation)

    assert exit_info.value.code == 1
    assert any(
        path.startswith("/api/v1/lineage/getLineage?fqn=srdp_ducklake.ducklake.platinum.ects_") for path in client.paths
    )
    assert capsys.readouterr().out == (
        "version: 2.1.2\n"
        "tables found: 2 of 2\n"
        "platinum upstream edges: 0\n"
        f"MISSING: lineage upstream of {LINEAGE_TABLE}\n"
    )
