"""Carry the dlt state of the HR pipeline over to its new name, for the upgrade from chart 0.1.0-rc.5.

Run it in a pod of the code location with image 0.1.0-rc.5, while no Dagster run writes:
``python - < scripts/carry_over_dlt_state.py``. The imports inside ``main`` are modules of that image.
"""

import copy
import logging
import sys
import tempfile
from typing import TYPE_CHECKING

import dlt

if TYPE_CHECKING:
    from dlt.common.pipeline import LoadInfo
    from dlt.extract import DltResource

OLD_PIPELINE_NAME = "hhs_hr_ingest"
OLD_CDC_PIPELINE_NAME = "hhs_hr_cdc"
NEW_PIPELINE_NAME = "hr_ingest"


class CarryOverError(RuntimeError):
    """The destination is not in a state from which the carry-over can start."""


def _has_cursor(resource_state: dict[str, dict[str, dict[str, object]]]) -> bool:
    """Return whether a resource state holds the last value of an incremental cursor."""
    return any(cursor.get("last_value") is not None for cursor in resource_state.get("incremental", {}).values())


def carry_over(old: dlt.Pipeline, new: dlt.Pipeline, resources: "list[DltResource]") -> "LoadInfo":
    """Copy the resource state and the schema of ``old`` to ``new`` and load them, without source rows.

    Args:
        old: Pipeline with the old name, with an empty working directory.
        new: Pipeline with the new name, with an empty working directory.
        resources: The resources of the pipeline. Their limit is set to zero items.

    Returns:
        The dlt load info of the state load.

    Raises:
        CarryOverError: If ``new`` has a state in the destination, or a resource has no cursor in ``old``.
    """
    old.sync_destination()
    new.sync_destination()
    if new.default_schema_name is not None:
        msg = f"pipeline {new.pipeline_name} already has a state in the destination"
        raise CarryOverError(msg)
    source_state = old.state.get("sources", {}).get(old.pipeline_name, {})
    resource_states = source_state.get("resources", {})
    missing = [resource.name for resource in resources if not _has_cursor(resource_states.get(resource.name, {}))]
    if missing:
        msg = f"pipeline {old.pipeline_name} has no cursor in the destination for {', '.join(missing)}"
        raise CarryOverError(msg)

    with new.managed_state() as state:
        state.setdefault("sources", {})[new.pipeline_name] = copy.deepcopy(source_state)
    # A table without new rows is not added to a new schema, so the old schema goes along.
    load_info = new.run(
        [resource.add_limit(0) for resource in resources],
        schema=old.default_schema.clone(with_name=new.pipeline_name),
    )
    load_info.raise_on_failed_jobs()
    return load_info


def refuse_cdc_state(cdc: dlt.Pipeline) -> None:
    """Refuse the carry-over when the CDC pipeline has a state in the destination.

    Args:
        cdc: The CDC pipeline with the old name, with an empty working directory.

    Raises:
        CarryOverError: If the destination holds a state of this pipeline.
    """
    cdc.sync_destination()
    if cdc.default_schema_name is not None:
        msg = f"pipeline {cdc.pipeline_name} has a state, and this script does not carry it over"
        raise CarryOverError(msg)


def _row_count(pipeline: dlt.Pipeline, table: str) -> int:
    """Return the number of rows of a table in the dataset of the pipeline."""
    # dlt annotates the client without an __exit__ that ty accepts, and a count query always returns a row.
    with pipeline.sql_client() as client:  # ty: ignore[invalid-context-manager]
        # The table name is a resource name from our own code.
        query = f"SELECT count(*) FROM {client.make_qualified_table_name(table)}"  # noqa: S608
        return client.execute_sql(query)[0][0]  # ty: ignore[not-subscriptable]


def _run() -> None:
    """Build the pipelines with the modules of image 0.1.0-rc.5 and carry the state over.

    Raises:
        CarryOverError: If ``refuse_cdc_state`` or ``carry_over`` refuses.
    """
    # These modules exist in the image of rc.5. ducklake_destination is gone from this repository.
    from etl.ingest import (  # noqa: PLC0415
        BRONZE_DATASET,
        ducklake_destination,  # ty: ignore[import-not-found]
        make_resource,
    )
    from seed.settings import SourceSettings  # noqa: PLC0415
    from seed.source import TABLES  # noqa: PLC0415
    from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings  # noqa: PLC0415

    ducklake = DuckLakeSettings()
    s3 = S3StorageSettings() if ducklake.storage_backend == "s3" else None
    destination = ducklake_destination(ducklake, s3)
    source_dsn = SourceSettings().dsn.get_secret_value()

    with tempfile.TemporaryDirectory() as pipelines_dir:
        old, new, cdc = (
            dlt.pipeline(
                pipeline_name=name, destination=destination, dataset_name=BRONZE_DATASET, pipelines_dir=pipelines_dir
            )
            for name in (OLD_PIPELINE_NAME, NEW_PIPELINE_NAME, OLD_CDC_PIPELINE_NAME)
        )
        refuse_cdc_state(cdc)
        resources = [make_resource(source_dsn, table) for table in TABLES]
        load_info = carry_over(old, new, resources)
        sys.stdout.write(f"carried {OLD_PIPELINE_NAME} to {NEW_PIPELINE_NAME}\n")
        sys.stdout.write(f"load ids: {', '.join(load_info.loads_ids)}\n")
        for resource in resources:
            sys.stdout.write(f"bronze.{resource.name}: {_row_count(new, resource.name)} rows\n")


def main() -> int:
    """Run the carry-over and print a short result, without a DSN or a traceback.

    Returns:
        0 on success, 1 on a refusal or a failure.
    """
    # Log messages and tracebacks of the libraries can hold a connection string.
    logging.disable(logging.CRITICAL)
    try:
        _run()
    except CarryOverError as err:
        sys.stderr.write(f"refused: {err}\n")
        return 1
    except Exception as err:  # noqa: BLE001  # the message can hold a DSN, so print the type only
        sys.stderr.write(f"failed: {type(err).__name__}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
