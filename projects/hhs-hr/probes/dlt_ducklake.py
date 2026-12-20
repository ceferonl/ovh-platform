# SPDX-License-Identifier: MPL-2.0
"""F3 probe: does dlt's ducklake destination write into SRDP's own DuckLake catalog.

Pass: the rows dlt loads are visible through srdp's setup_ducklake(), and a second
load with one newer cursor value appends exactly one row instead of replacing the table.
Every run uses a fresh pipeline and table name, so a rerun starts clean.
"""

import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import dlt
from dlt.common.destination import Destination
from dlt.destinations.impl.ducklake.configuration import DuckLakeCredentials

from srdp.io.ducklake import DuckLakeSettings, S3StorageSettings, initialize_catalog, setup_ducklake

T0 = datetime(2026, 12, 1, tzinfo=UTC)
ROWS = [
    {"employee_id": 1, "name": "A", "mutatiedatum": T0},
    {"employee_id": 2, "name": "B", "mutatiedatum": T0},
    {"employee_id": 3, "name": "C", "mutatiedatum": T0},
]


def ducklake_destination(settings: DuckLakeSettings, s3: S3StorageSettings) -> Destination:
    """Point dlt at SRDP's catalog: same Postgres, metadata schema public, same data path."""
    catalog = (
        f"postgresql://{settings.pg_user}:{settings.pg_password}@{settings.pg_host}:{settings.pg_port}/{settings.pg_db}"
    )
    scheme = "https" if s3.use_ssl else "http"
    bucket_url = f"s3://{s3.bucket}/{s3.prefix}".rstrip("/")
    return dlt.destinations.ducklake(
        credentials=DuckLakeCredentials(
            ducklake_name="ducklake",
            catalog=catalog,
            metadata_schema="public",
            storage={
                "bucket_url": bucket_url,
                "credentials": {
                    "aws_access_key_id": s3.key_id,
                    "aws_secret_access_key": s3.secret.get_secret_value(),
                    "endpoint_url": f"{scheme}://{s3.endpoint}",
                    "region_name": s3.region,
                },
            },
        ),
    )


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
    with setup_ducklake() as conn:
        # DuckDB 2.0 relations have no fetchone(); execute() returns a cursor that does.
        return conn.execute(f"SELECT count(*) FROM ducklake.bronze.{table}").fetchone()[0]  # noqa: S608


def main() -> int:
    """Run two loads and compare the row counts."""
    settings, s3 = DuckLakeSettings(), S3StorageSettings()
    initialize_catalog(settings)
    suffix = uuid.uuid4().hex[:8]
    table = f"hr_employee_probe_{suffix}"
    pipeline = dlt.pipeline(
        pipeline_name=f"probe_hhs_hr_{suffix}",
        destination=ducklake_destination(settings, s3),
        dataset_name="bronze",
    )
    resource = make_resource(table)
    pipeline.run(resource(ROWS))
    first = bronze_count(table)
    changed = [*ROWS, {"employee_id": 2, "name": "B", "mutatiedatum": T0 + timedelta(hours=1)}]
    pipeline.run(resource(changed))
    second = bronze_count(table)
    sys.stdout.write(f"table={table} after load 1: {first} rows, after load 2: {second} rows\n")
    if (first, second - first) != (len(ROWS), 1):
        sys.stdout.write("FAIL: expected all rows visible after load 1 and exactly one appended row after load 2\n")
        return 1
    sys.stdout.write("PASS\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
