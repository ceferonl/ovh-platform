"""Dagster → OpenLineage bridge.

Per ADR-0003, lineage is captured at the Dagster asset boundary, not inside each
library: this module never talks to DuckLake or Polars directly. It reads whatever
a materialization event already carries — dataset-level dependencies from the asset
graph, plus whatever metadata `LakeIOManager` (schema, row count, null counts)
and `srdp.lineage.column_lineage_metadata` (opt-in column lineage) already attached
to it — and translates that into OpenLineage `RunEvent`s for a backend like Marquez.

An asset names its own dataset with the metadata keys `openlineage/namespace` and
`openlineage/name`; without them the dataset is its lake table in the lineage namespace
that the caller passes. `dataset_identity`, `materialization_events` and `lineage_run_id`
are public, so a sensor outside a run gives the same dataset name and run id as the run sensor.

Register `emit_openlineage_events` as a `@run_status_sensor(run_status=DagsterRunStatus.SUCCESS)`
in a project's `definitions.py`; this module does not register sensors itself, since
that has to happen per code location.
"""

import logging
import uuid
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime

from dagster import (
    AssetKey,
    DagsterInstance,
    DagsterRun,
    EventLogRecord,
    IntMetadataValue,
    MetadataValue,
    RepositoryDefinition,
    TableColumnLineageMetadataValue,
    TableSchemaMetadataValue,
    TextMetadataValue,
)
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetGraph, BaseAssetNode
from dagster._core.events import DagsterEventType
from openlineage.client import OpenLineageClient
from openlineage.client.event_v2 import (
    InputDataset,
    Job,
    OutputDataset,
    Run,
    RunEvent,
    RunState,
)
from openlineage.client.facet_v2 import (
    column_lineage_dataset,
    job_type_job,
    output_statistics_output_dataset,
    schema_dataset,
)

from srdp.io.lake import table_ref

logger = logging.getLogger("srdp.lineage.openlineage_bridge")

OPENLINEAGE_NAMESPACE_KEY = "openlineage/namespace"
OPENLINEAGE_NAME_KEY = "openlineage/name"
_JOB_NAMESPACE = "srdp"
OPENLINEAGE_PRODUCER = "https://github.com/srdp-hub/srdp"


def _job_facets(kinds: AbstractSet[str]) -> dict:
    """Build the JobType facet from an asset's Dagster kind tags.

    This is the "filter by Polars vs. dbt" mechanism: `kinds` comes straight off
    the asset graph (`kinds={"polars"}` set explicitly on our assets;
    `kinds={"dbt", "duckdb"}` set automatically by dagster-dbt), so Marquez ends up
    with the same categorization Dagster's own UI already shows.
    """
    if "dbt" in kinds:
        integration = "dbt"
        job_type = "MODEL"
    elif "polars" in kinds:
        integration = "dagster"
        job_type = "polars"
    else:
        integration = "dagster"
        job_type = "ASSET"
    return {
        "jobType": job_type_job.JobTypeJobFacet(
            processingType="BATCH",
            integration=integration,
            jobType=job_type,
        ),
    }


def _dataset_facets(metadata: Mapping[str, MetadataValue], *, namespace: str) -> dict:
    """Translate `LakeIOManager`'s automatic metadata into OpenLineage dataset facets."""
    facets = {}
    schema = metadata.get("dagster/column_schema")
    if isinstance(schema, TableSchemaMetadataValue):
        facets["schema"] = schema_dataset.SchemaDatasetFacet(
            fields=[
                schema_dataset.SchemaDatasetFacetFields(name=col.name, type=col.type) for col in schema.value.columns
            ],
        )
    lineage = metadata.get("dagster/column_lineage")
    if isinstance(lineage, TableColumnLineageMetadataValue):
        fields = {
            output_col: column_lineage_dataset.Fields(
                inputFields=[
                    column_lineage_dataset.InputField(
                        namespace=namespace,
                        name=table_ref(list(dep.asset_key.path)),
                        field=dep.column_name,
                    )
                    for dep in deps
                ],
            )
            for output_col, deps in lineage.value.deps_by_column.items()
        }
        if fields:
            facets["columnLineage"] = column_lineage_dataset.ColumnLineageDatasetFacet(fields=fields)
    return facets


def _output_facets(metadata: Mapping[str, MetadataValue]) -> dict:
    row_count = metadata.get("dagster/row_count")
    if not isinstance(row_count, IntMetadataValue):
        return {}
    return {
        "outputStatistics": output_statistics_output_dataset.OutputStatisticsOutputDatasetFacet(
            rowCount=row_count.value,
        ),
    }


def dataset_identity(node: BaseAssetNode, *, namespace: str) -> tuple[str, str]:
    """Return the OpenLineage namespace and dataset name of an asset.

    Args:
        node: The asset node. With both `openlineage/namespace` and `openlineage/name`
            in its metadata, those texts are the identity.
        namespace: The lineage namespace of the lake tables.

    Returns:
        The namespace and name from the metadata, else `namespace` and the lake table reference.
    """
    own_namespace = node.metadata.get(OPENLINEAGE_NAMESPACE_KEY)
    name = node.metadata.get(OPENLINEAGE_NAME_KEY)
    if own_namespace is not None and name is not None:
        return _metadata_text(own_namespace), _metadata_text(name)
    return namespace, table_ref(list(node.key.path))


def _metadata_text(value: object) -> str:
    return value.value if isinstance(value, TextMetadataValue) else str(value)


def lineage_run_id(run_key: str, asset_key: AssetKey) -> str:
    """Derive the OpenLineage run id of one asset in one run.

    Args:
        run_key: The Dagster run id, or another key that names the run.
        asset_key: The materialized asset.

    Returns:
        A stable UUID string for the pair.
    """
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{run_key}:{asset_key.to_user_string()}"))


def materialization_events(
    record: EventLogRecord, asset_graph: BaseAssetGraph, run_key: str, *, namespace: str
) -> list[RunEvent]:
    """Translate one materialization record into an OpenLineage RunEvent.

    Args:
        record: The asset materialization event log record.
        asset_graph: Used to read the asset's parents, kind tags and dataset identity.
        run_key: Key for the run id, see `lineage_run_id`.
        namespace: The lineage namespace of the lake tables.

    Returns:
        One COMPLETE `RunEvent`, or an empty list when the record has no asset key or materialization.
    """
    asset_key = record.asset_key
    asset_materialization = record.asset_materialization
    if asset_key is None or asset_materialization is None:
        logger.warning("Skipping materialization record with no asset key or materialization event.")
        return []
    metadata = asset_materialization.metadata
    node = asset_graph.get(asset_key)

    job = Job(namespace=_JOB_NAMESPACE, name=asset_key.to_user_string(), facets=_job_facets(node.kinds))
    run = Run(runId=lineage_run_id(run_key, asset_key))

    has_dataset = (
        "dagster/row_count" in metadata
        or "dagster/column_schema" in metadata
        or (OPENLINEAGE_NAMESPACE_KEY in node.metadata and OPENLINEAGE_NAME_KEY in node.metadata)
    )
    outputs = None
    if has_dataset:
        output_namespace, name = dataset_identity(node, namespace=namespace)
        outputs = [
            OutputDataset(
                namespace=output_namespace,
                name=name,
                facets=_dataset_facets(metadata, namespace=namespace),
                outputFacets=_output_facets(metadata),
            ),
        ]

    parents = (dataset_identity(parent, namespace=namespace) for parent in asset_graph.get_parents(node))
    inputs = [
        InputDataset(namespace=parent_namespace, name=parent_name) for parent_namespace, parent_name in parents
    ] or None

    return [
        RunEvent(
            eventTime=datetime.fromtimestamp(record.timestamp, tz=UTC).isoformat().replace("+00:00", "Z"),
            producer=OPENLINEAGE_PRODUCER,
            run=run,
            job=job,
            eventType=RunState.COMPLETE,
            inputs=inputs,
            outputs=outputs,
        )
    ]


def build_run_events(
    dagster_run: DagsterRun,
    instance: DagsterInstance,
    repository_def: RepositoryDefinition,
    *,
    namespace: str,
) -> list[RunEvent]:
    """Translate every asset materialized in a successful run into an OpenLineage RunEvent.

    Args:
        dagster_run: The completed run.
        instance: The Dagster instance to read materialization events from.
        repository_def: Used to read each asset's upstream dependencies and kind tags.
        namespace: The lineage namespace of the lake tables.

    Returns:
        One COMPLETE `RunEvent` per materialized asset, with `eventTime` in UTC and suffix `Z`.
    """
    asset_graph = repository_def.asset_graph
    event_records = instance.get_records_for_run(
        run_id=dagster_run.run_id,
        of_type=DagsterEventType.ASSET_MATERIALIZATION,
    ).records
    return [
        event
        for record in event_records
        for event in materialization_events(record, asset_graph, dagster_run.run_id, namespace=namespace)
    ]


def emit_openlineage_events(
    dagster_run: DagsterRun,
    instance: DagsterInstance,
    repository_def: RepositoryDefinition,
    marquez_url: str,
    *,
    namespace: str,
) -> None:
    """Send the OpenLineage events of a successful run to the backend.

    Args:
        dagster_run: The completed run.
        instance: The Dagster instance to read materialization events from.
        repository_def: Used to read each asset's upstream dependencies and kind tags.
        marquez_url: Base URL of the Marquez (or any OpenLineage-compatible) backend.
        namespace: The lineage namespace of the lake tables.
    """
    client = OpenLineageClient(url=marquez_url)
    for event in build_run_events(dagster_run, instance, repository_def, namespace=namespace):
        client.emit(event)
        logger.info("Emitted OpenLineage event for %s (run %s).", event.job.name, dagster_run.run_id)
