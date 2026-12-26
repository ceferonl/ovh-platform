from datetime import UTC, datetime

import polars as pl
import pytest

from seed.generate import REFERENCE_DATE, SEED, generate


@pytest.fixture(scope="module")
def tables():
    return generate()


def _active(contracts: pl.DataFrame, *, end_inclusive: bool = True) -> pl.DataFrame:
    """Keep the contracts that have started, have not ended and have an fte above zero on ``REFERENCE_DATE``."""
    end_ok = pl.col("einddatum") >= REFERENCE_DATE if end_inclusive else pl.col("einddatum") > REFERENCE_DATE
    return contracts.filter(
        (pl.col("startdatum") <= REFERENCE_DATE) & (pl.col("einddatum").is_null() | end_ok) & (pl.col("fte") > 0)
    )


def test_same_seed_gives_same_rows(tables):
    """Two runs with the default seed give equal frames."""
    again = generate(SEED)
    assert again.organisation_units.equals(tables.organisation_units)
    assert again.employees.equals(tables.employees)
    assert again.contracts.equals(tables.contracts)


def test_other_seed_gives_other_names(tables):
    """Another seed changes the names, so the seed is really used."""
    assert not generate(SEED + 1).employees.equals(tables.employees)


def test_org_units_have_root_faculties_departments(tables):
    """21 units: one root DH, five faculties and fifteen departments."""
    units = tables.organisation_units
    assert units.height == 21
    assert units.group_by("type").len().sort("type").rows() == [("department", 15), ("faculty", 5), ("root", 1)]
    assert units.filter(pl.col("type") == "root")["org_unit_id"].to_list() == ["DH"]


def test_org_units_have_unique_cost_centres(tables):
    """Every unit has its own cost centre of four digits."""
    centres = tables.organisation_units["kostenplaats"]
    assert centres.n_unique() == 21
    assert centres.str.contains(r"^\d{4}$").all()


def test_org_unit_managers_are_employees(tables):
    """Every unit has a manager that exists in employee."""
    managers = set(tables.organisation_units["leidinggevende_id"])
    assert managers <= set(tables.employees["employee_id"])


def test_employees_have_ids_and_statuses(tables):
    """200 employees, 100001 to 100200: 186 A, 9 U and 5 T."""
    employees = tables.employees
    assert employees["employee_id"].to_list() == [str(n) for n in range(100001, 100201)]
    assert employees.group_by("status").len().sort("status").rows() == [("A", 186), ("T", 5), ("U", 9)]


def test_eight_employees_have_dirty_names(tables):
    """8 names have extra spaces or are in capitals."""
    dirty = tables.employees.filter(
        (pl.col("voornaam") != pl.col("voornaam").str.strip_chars())
        | (pl.col("achternaam") != pl.col("achternaam").str.strip_chars())
        | (pl.col("voornaam") == pl.col("voornaam").str.to_uppercase())
        | (pl.col("achternaam") == pl.col("achternaam").str.to_uppercase())
    )
    assert dirty.height == 8


def test_contracts_per_employee(tables):
    """212 contracts: 188 employees with one, 12 with two."""
    contracts = tables.contracts
    assert contracts.height == 212
    assert contracts["contract_id"].n_unique() == 212
    per_employee = contracts.group_by("employee_id").len(name="contracts")
    assert per_employee.group_by("contracts").len().sort("contracts").rows() == [(1, 188), (2, 12)]


def test_six_concurrent_in_one_faculty(tables):
    """6 employees have two running contracts in two departments of one faculty."""
    parents = tables.organisation_units.select("org_unit_id", "parent_id")
    pairs = (
        tables.contracts.join(parents, on="org_unit_id")
        .group_by("employee_id")
        .agg(
            pl.len().alias("n"),
            pl.col("org_unit_id").n_unique().alias("units"),
            pl.col("parent_id").n_unique().alias("faculties"),
            pl.col("einddatum").is_null().all().alias("open"),
        )
        .filter(pl.col("n") == 2)
    )
    assert pairs.filter((pl.col("units") == 2) & (pl.col("faculties") == 1) & pl.col("open")).height == 6


def test_six_consecutive_temporary_then_permanent(tables):
    """6 employees have a temporary contract and after it a permanent one."""
    two = tables.contracts.filter(pl.col("employee_id").is_in(
        tables.contracts.group_by("employee_id").len().filter(pl.col("len") == 2)["employee_id"].implode()
    )).sort("contract_id")  # fmt: skip
    first = two.filter(pl.col("contract_id").str.ends_with("-1"))
    second = two.filter(pl.col("contract_id").str.ends_with("-2"))
    consecutive = first.join(second, on="employee_id", suffix="_2").filter(
        (pl.col("contracttype") == "T")
        & (pl.col("contracttype_2") == "V")
        & (pl.col("einddatum") < pl.col("startdatum_2"))
    )
    assert consecutive.height == 6


def test_contracts_point_to_departments(tables):
    """Contracts reference departments only."""
    departments = tables.organisation_units.filter(pl.col("type") == "department")["org_unit_id"]
    assert tables.contracts["org_unit_id"].is_in(departments.implode()).all()


def test_contract_cost_centres_exist(tables):
    """Every contract cost centre belongs to an organisation unit."""
    assert tables.contracts["kostenplaats"].is_in(tables.organisation_units["kostenplaats"].implode()).all()


def test_contract_types_split_70_30(tables):
    """About 70 % permanent, 5 spelled out, every temporary one has an end date."""
    contracts = tables.contracts
    permanent = contracts.filter(pl.col("contracttype").is_in(["V", "vast"])).height
    assert 0.65 <= permanent / contracts.height <= 0.75
    assert contracts.filter(pl.col("contracttype").is_in(["vast", "tijdelijk"])).height == 5
    assert set(contracts["contracttype"]) == {"V", "T", "vast", "tijdelijk"}
    temporary = contracts.filter(pl.col("contracttype").is_in(["T", "tijdelijk"]))
    assert temporary["einddatum"].is_not_null().all()


def test_186_active_on_reference_date(tables):
    """186 employees are active with the inclusive end date rule."""
    active = _active(tables.contracts)["employee_id"].unique()
    assert active.len() == 186
    statuses = tables.employees.filter(pl.col("employee_id").is_in(active.implode()))["status"]
    assert set(statuses) == {"A"}


def test_two_temporary_end_on_reference_date(tables):
    """2 temporary contracts end on REFERENCE_DATE, so an exclusive rule gives 184."""
    ending = tables.contracts.filter(pl.col("einddatum") == REFERENCE_DATE)
    assert ending.height == 2
    assert set(ending["contracttype"]) <= {"T", "tijdelijk"}
    assert _active(tables.contracts, end_inclusive=False)["employee_id"].n_unique() == 184


def test_mutation_contract_is_permanent_0_6_in_ict(tables):
    """100042-1 is a permanent 0.6 fte contract in TEC-ICT."""
    row = tables.contracts.filter(pl.col("contract_id") == "100042-1").row(0, named=True)
    assert (row["contracttype"], row["fte"], row["org_unit_id"]) == ("V", 0.6, "TEC-ICT")


def test_mutation_dates_lie_in_window(tables):
    """Every mutatiedatum lies from 2025-01-01 to 2026-11-30 UTC."""
    low, high = datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC)
    for frame in tables:
        assert frame["mutatiedatum"].is_between(low, high).all()
