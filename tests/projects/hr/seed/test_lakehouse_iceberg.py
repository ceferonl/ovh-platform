# SPDX-License-Identifier: MPL-2.0
"""The reset of the CDC generation on a real Iceberg warehouse, see ``just iceberg-probe-test``."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import dagster as dg
import dlt
import pytest
from tests.projects.hr.etl.cdc_events import SNAPSHOT_TS_MS, EventLog

from etl.cdc import HR_CDC
from seed import lakehouse
from seed.generate import generate
from srdp.cdc import make_cdc_assets
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.lake_dlt import dlt_destination
from srdp.layers import BRONZE_SCHEMA

if TYPE_CHECKING:
    from srdp.io.iceberg import IcebergCatalog
    from srdp.io.lake import LakeCatalog

pytestmark = pytest.mark.lakekeeper

SECOND_TS_MS = SNAPSHOT_TS_MS + 1000


def _load_changes(catalog: "LakeCatalog", events: int, ts_ms: int) -> None:
    """Run the CDC bronze asset on a new Kafka with ``events`` employee changes from offset 0."""
    log = EventLog()
    for row in generate().employees.head(events).iter_rows(named=True):
        log.write("employee", row, op="r", ts_ms=ts_ms)
    bronze, *_ = make_cdc_assets(HR_CDC, log.consumer, catalog)
    dg.materialize([bronze], resources={BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()})


def _ingest(catalog: "LakeCatalog", days: Sequence[int]) -> None:
    """Append the rows after the stored cursor with the HR pipeline, which shares the schema bronze."""

    @dlt.resource(name="hr_employee", write_disposition="append")
    def employees(cursor=dlt.sources.incremental("changed_at", initial_value=None)):  # noqa: B008  # how dlt takes it
        rows = [{"id": day, "changed_at": datetime(2026, 1, day, tzinfo=UTC)} for day in days]
        yield [row for row in rows if cursor.last_value is None or row["changed_at"] > cursor.last_value]

    target = dlt_destination(catalog)
    pipeline = dlt.pipeline(lakehouse.HR_PIPELINE_NAME, destination=target.destination, dataset_name=BRONZE_SCHEMA)
    pipeline.run(employees, table_format=target.table_format).raise_on_failed_jobs()


def _rows(catalog: "IcebergCatalog", query: str) -> list[tuple]:
    with catalog.connect() as conn:
        return conn.execute(query).fetchall()


def test_reset_starts_a_new_generation(iceberg_lake, monkeypatch, tmp_path):
    """After a reset bronze holds only the new generation, and the HR pipeline goes on at its cursor."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "first"))
    _ingest(iceberg_lake.writer, [1, 2])
    _load_changes(iceberg_lake.writer, 3, SNAPSHOT_TS_MS)

    lakehouse.drop_cdc_generation(iceberg_lake.writer)

    # A new run pod has no local state, so dlt restores what the bucket still holds.
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "second"))
    _load_changes(iceberg_lake.writer, 5, SECOND_TS_MS)
    _ingest(iceberg_lake.writer, [1, 2, 3])

    changes = "SELECT _kafka_offset, _cdc_ts_ms FROM ducklake.bronze.hr_cdc_employee ORDER BY ALL"
    assert _rows(iceberg_lake.reader, changes) == [(offset, SECOND_TS_MS) for offset in range(5)]
    assert _rows(iceberg_lake.reader, "SELECT id FROM ducklake.bronze.hr_employee ORDER BY id") == [(1,), (2,), (3,)]


def test_reset_without_another_pipeline(iceberg_lake, monkeypatch, tmp_path):
    """The reset can take the last state file of the schema, and the next load still starts at offset 0."""
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path))
    _load_changes(iceberg_lake.writer, 3, SNAPSHOT_TS_MS)

    lakehouse.drop_cdc_generation(iceberg_lake.writer)

    _load_changes(iceberg_lake.writer, 4, SECOND_TS_MS)
    changes = "SELECT _kafka_offset, _cdc_ts_ms FROM ducklake.bronze.hr_cdc_employee ORDER BY ALL"
    assert _rows(iceberg_lake.reader, changes) == [(offset, SECOND_TS_MS) for offset in range(4)]


def test_reset_of_an_empty_lake_succeeds(iceberg_lake):
    """A reset before the first load finds no schema, no table and no file, and succeeds."""
    lakehouse.drop_cdc_generation(iceberg_lake.writer)

    assert iceberg_lake.keys("") == []
