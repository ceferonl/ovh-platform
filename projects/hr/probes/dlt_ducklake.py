# SPDX-License-Identifier: MPL-2.0
"""F3 probe: does dlt's destination write into SRDP's own lake catalog.

Pass: the rows dlt loads are visible through the lake catalog, and a second
load with one newer cursor value appends exactly one row instead of replacing the table.
Every run uses a fresh pipeline and table name, so a rerun starts clean.
"""

import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import dlt

from srdp.io.lake import LakeSettings, get_lake_catalog, table_ref
from srdp.io.lake_dlt import dlt_destination

T0 = datetime(2026, 12, 1, tzinfo=UTC)
ROWS = [
    {"employee_id": 1, "name": "A", "mutatiedatum": T0},
    {"employee_id": 2, "name": "B", "mutatiedatum": T0},
    {"employee_id": 3, "name": "C", "mutatiedatum": T0},
]


def make_resource(table: str) -> Any:  # noqa: ANN401 - dlt resources have no public type
    """Build an append resource with an incremental cursor on mutatiedatum."""

    @dlt.resource(name=table, table_name=table, write_disposition="append")
    def rows(
        batch: list[dict[str, Any]],
        cursor: dlt.sources.incremental[datetime] = dlt.sources.incremental("mutatiedatum"),  # noqa: B008
    ) -> Iterator[dict[str, Any]]:
        """Yield the rows newer than the cursor."""
        yield from (row for row in batch if cursor.start_value is None or row["mutatiedatum"] > cursor.start_value)

    return rows


def bronze_count(table: str) -> int:
    """Count the rows of bronze.<table> through SRDP's own connection."""
    with get_lake_catalog(LakeSettings()).connect() as conn:
        # DuckDB 2.0 relations have no fetchone(); execute() returns a cursor that does.
        return conn.execute(f"SELECT count(*) FROM {table_ref(['bronze', table])}").fetchone()[0]  # noqa: S608


def main() -> int:
    """Run two loads and compare the row counts."""
    catalog = get_lake_catalog(LakeSettings())
    catalog.initialize()
    suffix = uuid.uuid4().hex[:8]
    table = f"hr_employee_probe_{suffix}"
    target = dlt_destination(catalog)
    pipeline = dlt.pipeline(
        pipeline_name=f"probe_hr_{suffix}",
        destination=target.destination,
        dataset_name="bronze",
    )
    resource = make_resource(table)
    # dlt annotates table_format without None, although None is its default.
    pipeline.run(resource(ROWS), table_format=target.table_format)  # ty: ignore[invalid-argument-type]
    first = bronze_count(table)
    changed = [*ROWS, {"employee_id": 2, "name": "B", "mutatiedatum": T0 + timedelta(hours=1)}]
    pipeline.run(resource(changed), table_format=target.table_format)  # ty: ignore[invalid-argument-type]
    second = bronze_count(table)
    sys.stdout.write(f"table={table} after load 1: {first} rows, after load 2: {second} rows\n")
    if (first, second - first) != (len(ROWS), 1):
        sys.stdout.write("FAIL: expected all rows visible after load 1 and exactly one appended row after load 2\n")
        return 1
    sys.stdout.write("PASS\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
