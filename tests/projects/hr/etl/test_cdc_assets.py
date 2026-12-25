# SPDX-License-Identifier: MPL-2.0
import json
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock

import dagster as dg
import dlt
import pytest
from dlt.common.schema.typing import TTableSchema
from tests.lake_connection import connect_lake

from etl.cdc import HR_CDC
from srdp.cdc import make_cdc_assets
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.ducklake import DuckLakeSettings, ducklake_catalog_from_env
from srdp.io.io_manager import lake_io_manager
from srdp.io.lake import LakeCatalog
from srdp.io.lake_dlt import DltWriteTarget

FIXTURES = Path(__file__).parent / "fixtures" / "debezium"


def _messages(table: str) -> list[tuple[bytes, bytes]]:
    rows = json.loads((FIXTURES / f"{table}.json").read_text())
    return [(json.dumps(row["key"]).encode(), json.dumps(row["value"]).encode()) for row in rows]


def _without_delete_key(messages: list[tuple[bytes, bytes]]) -> list[tuple[bytes | None, bytes]]:
    """Return the messages with no key on each delete, as Debezium writes a delete of a dropped table."""
    return [(None if json.loads(value)["payload"]["op"] == "d" else key, value) for key, value in messages]


def _consumers(fake_consumer, employees: Sequence[tuple[bytes | None, bytes]]):
    """Return a connect function over the employee and recorded contract messages, one consumer per run."""
    made = []

    def connect():
        made.append(
            fake_consumer(
                {
                    "hr-cdc.public.employee": employees,
                    "hr-cdc.public.contract": _messages("contract"),
                    "hr-cdc.public.organisation_unit": [],
                }
            )
        )
        return made[-1]

    connect.made = made
    return connect


@pytest.fixture
def consumers(fake_consumer):
    """Consumers over the recorded employee and contract messages, one per run."""
    return _consumers(fake_consumer, _messages("employee"))


def _materialize(consumers, settings: DuckLakeSettings) -> dg.ExecuteInProcessResult:
    assets = make_cdc_assets(HR_CDC, consumers, ducklake_catalog_from_env())
    resources = {"io_manager": lake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()}
    return dg.materialize(assets, resources=resources, raise_on_error=True)


def _rows(settings: DuckLakeSettings, query: str) -> list[tuple]:
    with connect_lake(settings) as conn:
        return conn.execute(query).fetchall()


def test_run_loads_insert_update_delete(consumers, ducklake_settings):
    """One run puts the insert, update and delete of 999001 in bronze with op and LSN."""
    _materialize(consumers, ducklake_settings)

    rows = _rows(
        ducklake_settings,
        "SELECT _cdc_op, _cdc_lsn FROM ducklake.bronze.hr_cdc_employee WHERE employee_id = '999001' ORDER BY _kafka_offset",
    )
    assert [op for op, _ in rows] == ["c", "u", "d"]
    assert all(lsn > 0 for _, lsn in rows)
    assert consumers.made[-1].closed


def test_silver_shows_deleted_employee(consumers, ducklake_settings):
    """After the run silver has 999001 as deleted and 100001 as live."""
    _materialize(consumers, ducklake_settings)

    rows = _rows(
        ducklake_settings,
        "SELECT employee_id, achternaam, is_deleted FROM ducklake.silver.hr_cdc_employee ORDER BY employee_id",
    )
    assert rows == [("100001", "Jansen", False), ("999001", "Berg", True)]


def test_delete_without_message_key_loads(fake_consumer, ducklake_settings):
    """A delete without a message key still lands in bronze, and silver flags the row as deleted."""
    _materialize(_consumers(fake_consumer, _without_delete_key(_messages("employee"))), ducklake_settings)

    rows = _rows(
        ducklake_settings,
        "SELECT employee_id, is_deleted FROM ducklake.silver.hr_cdc_employee ORDER BY employee_id",
    )
    assert rows == [("100001", False), ("999001", True)]


def test_second_run_appends_nothing(consumers, ducklake_settings):
    """A run after a run without new messages leaves bronze as it was."""
    _materialize(consumers, ducklake_settings)
    _materialize(consumers, ducklake_settings)

    assert _rows(ducklake_settings, "SELECT count(*) FROM ducklake.bronze.hr_cdc_employee") == [(4,)]
    assert _rows(ducklake_settings, "SELECT count(*) FROM ducklake.bronze.hr_cdc_contract") == [(2,)]


def test_bronze_uses_the_table_format(consumers, monkeypatch):
    """The bronze asset passes the table format of the destination to dlt, for each table with changes."""
    formats = {}

    @dlt.destination
    def sink(_items: str, table: TTableSchema) -> None:
        formats[table["name"]] = table.get("table_format")

    target = DltWriteTarget(destination=sink(), table_format="iceberg")
    monkeypatch.setattr("srdp.cdc.dlt_destination", lambda _catalog: target)
    bronze, *_ = make_cdc_assets(HR_CDC, consumers, MagicMock(spec=LakeCatalog))

    dg.materialize([bronze], resources={BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()})

    assert formats == {"hr_cdc_employee": "iceberg", "hr_cdc_contract": "iceberg"}
