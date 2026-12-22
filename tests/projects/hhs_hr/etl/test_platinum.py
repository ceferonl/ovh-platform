# SPDX-License-Identifier: MPL-2.0
from datetime import date
from decimal import Decimal

import polars as pl

from etl.platinum import FTE_PER_OU_COLUMNS, build_fte_per_ou
from seed.generate import REFERENCE_DATE

REFERENCE = date(2027, 1, 4)
OPEN_START = date(2020, 1, 1)
FTE_TYPE = pl.Decimal(5, 4)
UNIT_ROWS = [
    ("ROOT", "Root", 0, None),
    ("FAC", "Faculty", 1, "ROOT"),
    ("DEP-A", "Department A", 2, "FAC"),
    ("DEP-B", "Department B", 2, "FAC"),
    ("DEP-C", "Department C", 2, "FAC"),
]


def _units() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "org_unit_id": [row[0] for row in UNIT_ROWS],
            "name": [row[1] for row in UNIT_ROWS],
            "hierarchy_level": [row[2] for row in UNIT_ROWS],
            "parent_org_unit_id": [row[3] for row in UNIT_ROWS],
            "is_current": [True] * len(UNIT_ROWS),
        },
        schema_overrides={"hierarchy_level": pl.Int32},
    )


def _contract(
    contract_id: str,
    employee_id: str,
    org_unit_id: str,
    fte: str,
    *,
    start_date: date = OPEN_START,
    end_date: date | None = None,
    is_current: bool = True,
) -> dict[str, object]:
    return {
        "contract_id": contract_id,
        "employee_id": employee_id,
        "org_unit_id": org_unit_id,
        "fte": Decimal(fte),
        "start_date": start_date,
        "end_date": end_date,
        "is_current": is_current,
    }


def _contracts(rows: list[dict[str, object]]) -> pl.DataFrame:
    return pl.DataFrame(
        rows,
        schema={
            "contract_id": pl.String,
            "employee_id": pl.String,
            "org_unit_id": pl.String,
            "fte": FTE_TYPE,
            "start_date": pl.Date,
            "end_date": pl.Date,
            "is_current": pl.Boolean,
        },
    )


def _by_unit(frame: pl.DataFrame) -> dict[str, tuple[int, Decimal]]:
    return {row["org_unit_id"]: (row["active_employees"], row["total_fte"]) for row in frame.to_dicts()}


def test_concurrent_employee_counts_once():
    """Two active contracts of one employee in two departments count once at the faculty."""
    contracts = _contracts([_contract("C1", "E1", "DEP-A", "0.5"), _contract("C2", "E1", "DEP-B", "0.3")])
    result = _by_unit(build_fte_per_ou(contracts, _units(), REFERENCE))
    assert result["DEP-A"] == (1, Decimal("0.5"))
    assert result["DEP-B"] == (1, Decimal("0.3"))
    assert result["FAC"] == (1, Decimal("0.8"))
    assert result["ROOT"] == (1, Decimal("0.8"))


def test_unit_without_contracts_is_zero():
    """A current unit without active contracts has 0 employees and 0 fte."""
    contracts = _contracts([_contract("C1", "E1", "DEP-A", "0.5")])
    assert _by_unit(build_fte_per_ou(contracts, _units(), REFERENCE))["DEP-C"] == (0, Decimal(0))


def test_end_on_reference_date_counts():
    """A contract ending on the reference date counts; one starting after it does not."""
    contracts = _contracts(
        [
            _contract("C2", "E2", "DEP-A", "1.0", end_date=REFERENCE),
            _contract("C3", "E3", "DEP-A", "1.0", start_date=date(2027, 2, 1)),
        ]
    )
    assert _by_unit(build_fte_per_ou(contracts, _units(), REFERENCE))["DEP-A"] == (1, Decimal("1.0"))


def test_only_current_versions_count():
    """A closed SCD2 version of a contract adds nothing."""
    contracts = _contracts(
        [_contract("C1", "E1", "DEP-A", "0.6", is_current=False), _contract("C1", "E1", "DEP-A", "1.0")]
    )
    assert _by_unit(build_fte_per_ou(contracts, _units(), REFERENCE))["DEP-A"] == (1, Decimal("1.0"))


def test_unknown_unit_is_dropped():
    """A contract whose unit has no current gold row adds no row and no count."""
    contracts = _contracts([_contract("C1", "E1", "GHOST", "1.0")])
    result = build_fte_per_ou(contracts, _units(), REFERENCE)
    assert result["org_unit_id"].to_list() == ["DEP-A", "DEP-B", "DEP-C", "FAC", "ROOT"]
    assert result["active_employees"].sum() == 0


def test_columns_and_reference_date():
    """The frame has the platinum columns and carries the reference date on every row."""
    contracts = _contracts([_contract("C1", "E1", "DEP-A", "1.0")])
    result = build_fte_per_ou(contracts, _units(), REFERENCE)
    assert result.columns == list(FTE_PER_OU_COLUMNS)
    assert result["reference_date"].unique().to_list() == [REFERENCE]
    assert result.schema["active_employees"] == pl.Int64
    assert isinstance(result.schema["total_fte"], pl.Decimal)


def test_seed_counts_on_reference_date(gold_tables):
    """The seed root counts 186 active employees; departments count 6 people twice."""
    result = build_fte_per_ou(gold_tables.contracts, gold_tables.organisations, REFERENCE_DATE)
    root = result.filter(pl.col("hierarchy_level") == 0)
    departments = result.filter(pl.col("hierarchy_level") == 2)
    assert root["active_employees"].to_list() == [186]
    assert departments["active_employees"].sum() == 186 + 6
    assert departments["total_fte"].sum() == root["total_fte"].item()
