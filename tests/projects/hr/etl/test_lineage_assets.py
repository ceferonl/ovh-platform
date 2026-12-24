# SPDX-License-Identifier: MPL-2.0
import dagster as dg
import pytest

from srdp.io.ducklake import asset_key_path_to_table_ref, setup_ducklake

LINEAGE_KEY = "dagster/column_lineage"
SCHEMA_KEY = "dagster/column_schema"


@pytest.fixture
def chain_run(chain_defs):
    """Metadata per asset key and the parent keys per asset key, after one run of the whole chain."""
    result = dg.materialize(list(chain_defs.assets), resources=chain_defs.resources, raise_on_error=True)
    metadata = {
        event.materialization.asset_key: event.materialization.metadata
        for event in (e.step_materialization_data for e in result.get_asset_materialization_events())
    }
    graph = chain_defs.resolve_asset_graph()
    parents = {key: set(graph.get(key).parent_keys) for key in metadata}
    return metadata, parents


def test_single_upstream_assets_have_lineage(chain_run):
    """Exactly the assets with one upstream carry dagster/column_lineage."""
    metadata, parents = chain_run

    with_lineage = {key for key, md in metadata.items() if LINEAGE_KEY in md}
    assert with_lineage == {key for key in metadata if len(parents[key]) == 1}
    assert with_lineage


def test_lineage_covers_every_output_column(chain_run):
    """Each lineage names every column of its asset's dagster/column_schema."""
    metadata, _ = chain_run

    with_lineage = {key: md for key, md in metadata.items() if LINEAGE_KEY in md}
    assert with_lineage
    for key, md in with_lineage.items():
        schema = md[SCHEMA_KEY].value
        lineage = md[LINEAGE_KEY].value
        assert set(lineage.deps_by_column) == {column.name for column in schema.columns}, key


def test_lineage_sources_exist_upstream(chain_run, ducklake_settings):
    """Each source column exists in the one upstream table, and each dep names that upstream."""
    metadata, parents = chain_run

    with_lineage = {key: md for key, md in metadata.items() if LINEAGE_KEY in md}
    assert with_lineage
    with setup_ducklake(ducklake_settings) as conn:
        for key, md in with_lineage.items():
            (upstream,) = parents[key]
            described = conn.execute(f"DESCRIBE {asset_key_path_to_table_ref(list(upstream.path))}").fetchall()
            upstream_columns = {row[0] for row in described}
            for column, deps in md[LINEAGE_KEY].value.deps_by_column.items():
                for dep in deps:
                    assert dep.asset_key == upstream, (key, column)
                    assert dep.column_name in upstream_columns, (key, column, dep.column_name)
