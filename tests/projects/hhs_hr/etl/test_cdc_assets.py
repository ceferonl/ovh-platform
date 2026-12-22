# SPDX-License-Identifier: MPL-2.0
import json
from pathlib import Path

import dagster as dg
import pytest

from etl.cdc import make_cdc_assets
from etl.ingest import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.ducklake import DuckLakeSettings, ducklake_io_manager, setup_ducklake

FIXTURES = Path(__file__).parent / "fixtures" / "debezium"


def _messages(table: str) -> list[tuple[bytes, bytes]]:
    rows = json.loads((FIXTURES / f"{table}.json").read_text())
    return [(json.dumps(row["key"]).encode(), json.dumps(row["value"]).encode()) for row in rows]


@pytest.fixture
def consumers(fake_consumer):
    """Consumers over the recorded employee and contract messages, one per run."""
    made = []

    def connect():
        made.append(
            fake_consumer(
                {
                    "hr-cdc.public.employee": _messages("employee"),
                    "hr-cdc.public.contract": _messages("contract"),
                    "hr-cdc.public.organisation_unit": [],
                }
            )
        )
        return made[-1]

    connect.made = made
    return connect


def _materialize(consumers, settings: DuckLakeSettings) -> dg.ExecuteInProcessResult:
    assets = make_cdc_assets(consumers, settings, None)
    resources = {"io_manager": ducklake_io_manager, BRONZE_IO_MANAGER_KEY: DltBronzeIOManager()}
    return dg.materialize(assets, resources=resources, raise_on_error=True)


def _rows(settings: DuckLakeSettings, query: str) -> list[tuple]:
    with setup_ducklake(settings) as conn:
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


def test_second_run_appends_nothing(consumers, ducklake_settings):
    """A run after a run without new messages leaves bronze as it was."""
    _materialize(consumers, ducklake_settings)
    _materialize(consumers, ducklake_settings)

    assert _rows(ducklake_settings, "SELECT count(*) FROM ducklake.bronze.hr_cdc_employee") == [(4,)]
    assert _rows(ducklake_settings, "SELECT count(*) FROM ducklake.bronze.hr_cdc_contract") == [(2,)]
