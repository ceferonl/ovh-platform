# SPDX-License-Identifier: MPL-2.0
from datetime import datetime

import polars as pl
import pytest

from srdp.lineage import column_lineage_metadata, openlineage_bridge
from srdp.lineage.openlineage_bridge import _dataset_facets, build_run_events


def test_column_lineage_names_table_refs():
    """A column-lineage input field names the upstream DuckLake table, like the input dataset."""
    metadata = column_lineage_metadata({"surname": pl.col("achternaam")}, ["bronze", "hr_employee"])
    facets = _dataset_facets(metadata)
    field = facets["columnLineage"].fields["surname"].inputFields[0]
    assert field.namespace == "ducklake"
    assert field.name == "ducklake.bronze.hr_employee"
    assert field.field == "achternaam"


def test_event_time_ends_with_z(materialized_run):
    """EventTime is UTC with the suffix Z, which OpenMetadata accepts."""
    (event,) = build_run_events(*materialized_run)
    assert event.eventTime.endswith("Z")
    assert "+00:00" not in event.eventTime
    assert datetime.fromisoformat(event.eventTime).tzinfo is not None


@pytest.mark.filterwarnings("ignore:Initializing OpenLineageClient with url:DeprecationWarning")
def test_emit_sends_the_built_events(materialized_run, monkeypatch):
    """emit_openlineage_events sends the events of build_run_events."""
    sent = []
    monkeypatch.setattr(openlineage_bridge.OpenLineageClient, "emit", lambda _self, event: sent.append(event))
    openlineage_bridge.emit_openlineage_events(*materialized_run, marquez_url="http://marquez.invalid:5000")
    assert sent == build_run_events(*materialized_run)
