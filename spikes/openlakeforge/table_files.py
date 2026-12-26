# SPDX-License-Identifier: MPL-2.0
"""OpenLakeForge spike (#602): look at the files of one Iceberg table. Runs in the code server pod of OpenLakeForge.

``state`` prints the snapshot and the objects of the table. ``wait`` returns as soon as a new data file appears.
That pod has PyIceberg, the login of Polaris and the key of the store. It has no other file of the spike.
"""

import json
import os
import sys
import time
from datetime import UTC, datetime

from pyarrow import fs
from pyiceberg.catalog import load_catalog
from pyiceberg.table import Table

POLL_SECONDS = 0.5
WAIT_SECONDS = 480


def load_table(name: str) -> Table:
    """Load the table with a new token, because a token of Polaris is short-lived."""
    # The package exists in the pod only.
    from openlakeforge_runtime.polaris_token import mint_token  # noqa: PLC0415  # ty: ignore[import-not-found]

    catalog = load_catalog(
        "spike",
        type="rest",
        uri=os.environ["OPENLAKEFORGE_CATALOG_REST_URI"],
        warehouse=os.environ["OPENLAKEFORGE_CATALOG_NAME"],
        token=mint_token(),
        **{"header.X-Iceberg-Access-Delegation": "vended-credentials"},
    )
    return catalog.load_table(name)


def list_objects(location: str) -> set[str]:
    """Return the path of every object below the location."""
    store = fs.S3FileSystem(
        endpoint_override=os.environ["OPENLAKEFORGE_STORAGE_ENDPOINT"],
        region=os.environ["OPENLAKEFORGE_STORAGE_REGION"],
    )
    selector = fs.FileSelector(location.removeprefix("s3://"), recursive=True)
    return {info.path for info in store.get_file_info(selector) if info.is_file}


def referenced_objects(table: Table) -> set[str]:
    """Return every object that the metadata of the table names, for all its snapshots."""
    metadata = table.metadata
    paths = {table.metadata_location}
    paths |= {entry.metadata_file for entry in metadata.metadata_log}
    paths |= {snapshot.manifest_list for snapshot in metadata.snapshots}
    paths |= set(table.inspect.all_manifests()["path"].to_pylist())
    paths |= set(table.inspect.all_files()["file_path"].to_pylist())
    return {path.removeprefix("s3://") for path in paths}


def data_files(objects: set[str]) -> set[str]:
    """Return the Parquet files."""
    return {path for path in objects if path.endswith(".parquet")}


def count(objects: set[str], referenced: set[str]) -> dict[str, int]:
    """Count the data files, all objects, and the orphans that no snapshot names."""
    return {"data_files": len(data_files(objects)), "objects": len(objects), "orphans": len(objects - referenced)}


def state(name: str) -> dict[str, str | int]:
    """Return the current snapshot of the table and the count of its objects."""
    table = load_table(name)
    snapshot = table.current_snapshot()
    if snapshot is None:
        message = f"{name} has no snapshot"
        raise RuntimeError(message)
    counts = count(list_objects(table.location()), referenced_objects(table))
    # A snapshot id is larger than what jq can compare as a number.
    return {
        "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "snapshot_id": str(snapshot.snapshot_id),
        "snapshots": len(table.metadata.snapshots),
        **counts,
    }


def wait(name: str) -> dict[str, str | int]:
    """Wait for a data file that was not there at the start.

    Raises:
        TimeoutError: No file came within the limit.
    """
    location = load_table(name).location()
    known = data_files(list_objects(location))
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        new = data_files(list_objects(location)) - known
        if new:
            return {"time": datetime.now(UTC).isoformat(timespec="milliseconds"), "new_data_files": len(new)}
        time.sleep(POLL_SECONDS)
    message = f"no new data file of {name} in {WAIT_SECONDS} s"
    raise TimeoutError(message)


if __name__ == "__main__":
    mode, table_name = sys.argv[1:]
    sys.stdout.write(json.dumps({"state": state, "wait": wait}[mode](table_name)) + "\n")
