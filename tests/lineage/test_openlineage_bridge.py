# SPDX-License-Identifier: MPL-2.0
import uuid
from datetime import datetime

import dagster as dg
import polars as pl
import pytest
from dagster import DagsterInstance, EventLogRecord
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph, BaseAssetNode
from openlineage.client.facet_v2 import column_lineage_dataset, output_statistics_output_dataset

from srdp.lineage import column_lineage_metadata, openlineage_bridge
from srdp.lineage.openlineage_bridge import (
    _dataset_facets,
    build_run_events,
    dataset_identity,
    lineage_run_id,
    materialization_events,
)

ODS_NAMESPACE = "postgres://postgres:5432"
ODS_NAME = "ods.public.hr_employee"
ODS_SPEC = dg.AssetSpec(
    ["ods", "hr_employee"],
    metadata={"openlineage/namespace": ODS_NAMESPACE, "openlineage/name": ODS_NAME},
)
API_SPEC = dg.AssetSpec(["hhs_api", "oeapi_persons"], deps=[ODS_SPEC.key])
GOLD_KEY = dg.AssetKey(["gold", "hr_employee"])


def _graph(specs: list[dg.AssetSpec]) -> BaseAssetGraph:
    return dg.Definitions(assets=specs).resolve_asset_graph()


def _node(spec: dg.AssetSpec) -> BaseAssetNode:
    return _graph([spec]).get(spec.key)


def record_of(spec: dg.AssetSpec, metadata: dict[str, int]) -> EventLogRecord:
    """Report a runless materialization of the spec and read its record back."""
    with DagsterInstance.ephemeral() as instance:
        instance.report_runless_asset_event(dg.AssetMaterialization(asset_key=spec.key, metadata=metadata))
        return instance.fetch_materializations(spec.key, limit=1).records[0]


def test_column_lineage_names_table_refs():
    """A column-lineage input field names the upstream DuckLake table, like the input dataset."""
    metadata = column_lineage_metadata({"surname": pl.col("achternaam")}, ["bronze", "hr_employee"])
    facets = _dataset_facets(metadata, namespace="ducklake")
    field = facets["columnLineage"].fields["surname"].inputFields[0]
    assert field.namespace == "ducklake"
    assert field.name == "ducklake.bronze.hr_employee"
    assert field.field == "achternaam"


def test_event_time_ends_with_z(materialized_run):
    """EventTime is UTC with the suffix Z, which OpenMetadata accepts."""
    (event,) = build_run_events(*materialized_run, namespace="ducklake")
    assert event.eventTime.endswith("Z")
    assert "+00:00" not in event.eventTime
    assert datetime.fromisoformat(event.eventTime).tzinfo is not None


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
def test_emit_sends_the_built_events(materialized_run, monkeypatch):
    """emit_openlineage_events sends the events of build_run_events."""
    sent = []
    monkeypatch.setattr(openlineage_bridge.OpenLineageClient, "emit", lambda _self, event: sent.append(event))
    openlineage_bridge.emit_openlineage_events(
        *materialized_run, marquez_url="http://marquez.invalid:5000", namespace="ducklake"
    )
    assert sent == build_run_events(*materialized_run, namespace="ducklake")


def test_identity_defaults_to_ducklake_table():
    """A node without openlineage metadata maps to ducklake and its table ref."""
    node = _node(dg.AssetSpec(["gold", "hr_employee"]))
    assert dataset_identity(node, namespace="ducklake") == ("ducklake", "ducklake.gold.hr_employee")


def test_identity_reads_openlineage_metadata():
    """A node with both keys returns them unchanged."""
    spec = dg.AssetSpec(
        ["hhs_api", "oeapi_persons"],
        metadata={"openlineage/namespace": "https://api.srdp.localhost", "openlineage/name": "/persons"},
    )
    assert dataset_identity(_node(spec), namespace="ducklake") == ("https://api.srdp.localhost", "/persons")


def test_identity_needs_both_keys():
    """A node with only one of the two keys falls back to the DuckLake default."""
    spec = dg.AssetSpec(["gold", "hr_employee"], metadata={"openlineage/namespace": "x"})
    assert dataset_identity(_node(spec), namespace="ducklake") == ("ducklake", "ducklake.gold.hr_employee")


def test_namespace_gives_output_without_row_count():
    """An asset with openlineage metadata gets an output dataset without dagster/row_count."""
    graph = _graph([ODS_SPEC])
    (event,) = materialization_events(record_of(ODS_SPEC, {}), graph, "run-1", namespace="ducklake")
    assert [(o.namespace, o.name) for o in event.outputs or []] == [(ODS_NAMESPACE, ODS_NAME)]


def test_no_output_without_signal():
    """An asset without row_count, schema or namespace gets no output dataset."""
    spec = dg.AssetSpec(["gold", "hr_employee"])
    (event,) = materialization_events(record_of(spec, {}), _graph([spec]), "run-1", namespace="ducklake")
    assert event.outputs is None


def test_no_output_with_only_namespace_key():
    """An asset with only the namespace key and no other signal gets no output dataset."""
    spec = dg.AssetSpec(["gold", "hr_employee"], metadata={"openlineage/namespace": "x"})
    (event,) = materialization_events(record_of(spec, {}), _graph([spec]), "run-1", namespace="ducklake")
    assert event.outputs is None


def test_inputs_use_parent_identity():
    """The child of the ODS asset gets the ODS identity as input."""
    graph = _graph([ODS_SPEC, API_SPEC])
    (event,) = materialization_events(record_of(API_SPEC, {}), graph, "run-1", namespace="ducklake")
    assert [(i.namespace, i.name) for i in event.inputs or []] == [(ODS_NAMESPACE, ODS_NAME)]


def test_run_id_uses_run_key():
    """The run id is uuid5 of the run key and the asset key."""
    spec = dg.AssetSpec(GOLD_KEY)
    (event,) = materialization_events(record_of(spec, {}), _graph([spec]), "run-1", namespace="ducklake")
    assert event.run.runId == lineage_run_id("run-1", GOLD_KEY)
    assert lineage_run_id("run-1", GOLD_KEY) == str(uuid.uuid5(uuid.NAMESPACE_URL, "run-1:gold/hr_employee"))


def test_ducklake_asset_event_unchanged():
    """A DuckLake asset with row_count keeps namespace ducklake and its table ref."""
    spec = dg.AssetSpec(GOLD_KEY)
    record = record_of(spec, {"dagster/row_count": 3})
    (event,) = materialization_events(record, _graph([spec]), "run-1", namespace="ducklake")
    assert event.outputs is not None
    (output,) = event.outputs
    assert (output.namespace, output.name) == ("ducklake", "ducklake.gold.hr_employee")
    assert output.outputFacets is not None
    statistics = output.outputFacets["outputStatistics"]
    assert isinstance(statistics, output_statistics_output_dataset.OutputStatisticsOutputDatasetFacet)
    assert statistics.rowCount == 3


def test_bridge_uses_given_namespace(materialized_chain_run):
    """The namespace argument names every dataset: identity, inputs, outputs and column-lineage inputs."""
    node = _node(dg.AssetSpec(GOLD_KEY))
    assert dataset_identity(node, namespace="iceberg") == ("iceberg", "ducklake.gold.hr_employee")
    events = build_run_events(*materialized_chain_run, namespace="iceberg")
    (event,) = [e for e in events if e.job.name == "child_asset"]
    (output,) = event.outputs or []
    assert output.namespace == "iceberg"
    assert [i.namespace for i in event.inputs or []] == ["iceberg"]
    lineage = (output.facets or {})["columnLineage"]
    assert isinstance(lineage, column_lineage_dataset.ColumnLineageDatasetFacet)
    assert [f.namespace for f in lineage.fields["name"].inputFields] == ["iceberg"]
