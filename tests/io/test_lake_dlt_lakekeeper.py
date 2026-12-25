"""Tests of the dlt destination on Iceberg against the probe stack. Run them with ``just iceberg-probe-test``."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import dlt
import pytest

from srdp.io.lake_dlt import dlt_destination

if TYPE_CHECKING:
    from iceberg_probe_client import ProbeSettings

    from srdp.io.iceberg import IcebergCatalog

pytestmark = pytest.mark.lakekeeper

ORDERS = "ducklake.bronze.orders"
type Row = dict[str, object]


def _order(order_id: int) -> Row:
    return {"id": order_id, "changed_at": datetime(2026, 1, order_id, tzinfo=UTC)}


def _load(catalog: "IcebergCatalog", source: Sequence[Row], state: Path) -> dlt.Pipeline:
    """Append the rows of the source that are newer than the cursor, with the local dlt state in ``state``."""

    @dlt.resource(name="orders", write_disposition="append")
    def orders(cursor=dlt.sources.incremental("changed_at", initial_value=None)):  # noqa: B008  # how dlt takes it
        yield [row for row in source if cursor.last_value is None or row["changed_at"] > cursor.last_value]

    target = dlt_destination(catalog)
    pipeline = dlt.pipeline("orders", destination=target.destination, dataset_name="bronze", pipelines_dir=str(state))
    pipeline.run(orders, table_format=target.table_format).raise_on_failed_jobs()
    return pipeline


def _ids(catalog: "IcebergCatalog") -> list[int]:
    with catalog.connect() as conn:
        return [order_id for (order_id,) in conn.execute(f"SELECT id FROM {ORDERS} ORDER BY id").fetchall()]


def test_reader_reads_what_dlt_appends(iceberg_lake, tmp_path):
    """The rows of a dlt load are a table in the warehouse, with its files in the directory of the schema."""
    _load(iceberg_lake.writer, [_order(1), _order(2)], tmp_path)

    assert _ids(iceberg_lake.reader) == [1, 2]
    assert any(key.startswith("bronze/orders/metadata/") for key in iceberg_lake.keys("bronze"))


def test_second_load_continues_at_the_cursor(iceberg_lake, tmp_path):
    """A second load adds only the rows after the cursor, also when the local dlt state is gone."""
    _load(iceberg_lake.writer, [_order(1), _order(2)], tmp_path / "first")
    _load(iceberg_lake.writer, [_order(1), _order(2), _order(3)], tmp_path / "first")
    assert _ids(iceberg_lake.reader) == [1, 2, 3]

    _load(iceberg_lake.writer, [_order(2), _order(3), _order(4)], tmp_path / "second")
    assert _ids(iceberg_lake.reader) == [1, 2, 3, 4]


def test_load_after_a_reset_starts_empty(iceberg_lake, tmp_path):
    """Right after drop_schemas, a load with a new local state holds only its own rows and a new cursor."""
    _load(iceberg_lake.writer, [_order(2), _order(3)], tmp_path / "first")
    with iceberg_lake.writer.connect() as conn:
        iceberg_lake.writer.drop_schemas(conn, ["bronze"])

    # The row is older than the cursor of the first load.
    _load(iceberg_lake.writer, [_order(1)], tmp_path / "second")

    assert _ids(iceberg_lake.reader) == [1]


def test_load_keeps_secrets_to_itself(iceberg_lake, lakekeeper: "ProbeSettings", tmp_path, caplog, capfd):
    """No secret of the catalog or the bucket ends up in the logs, the local dlt files or the bucket."""
    with caplog.at_level(logging.WARNING):
        pipeline = _load(iceberg_lake.writer, [_order(1)], tmp_path)

    secrets = [
        lakekeeper.clients["writer"].client_secret.get_secret_value(),
        lakekeeper.s3_writer_secret.get_secret_value(),
    ]
    local = b"".join(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())
    stored = b"".join(iceberg_lake.read(key) for key in iceberg_lake.keys(""))
    printed = "".join(capfd.readouterr())
    texts = [caplog.text, printed, pipeline.last_trace.asstr(verbosity=2), str(pipeline.state)]
    # A bool per place, so that a failure does not print the secret.
    leaks = [
        *(secret in text for secret in secrets for text in texts),
        *(secret.encode() in data for secret in secrets for data in (local, stored)),
    ]
    assert not any(leaks), leaks
