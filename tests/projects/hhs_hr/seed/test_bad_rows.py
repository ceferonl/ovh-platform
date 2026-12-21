from seed.bad_rows import BAD_CONTRACTS
from seed.generate import REFERENCE_DATE, cost_centre_of, generate


def test_bad_contracts_belong_to_active_employees():
    """Each bad contract is an extra one of an employee with status A."""
    employees = generate().employees
    statuses = dict(zip(employees["employee_id"], employees["status"], strict=True))
    assert [statuses[bad.injected.employee_id] for bad in BAD_CONTRACTS] == ["A", "A", "A"]


def test_fixed_contracts_are_valid_and_active():
    """After fix-bad each contract has an fte, a valid period and its unit's cost centre."""
    for bad in BAD_CONTRACTS:
        fixed = bad.fixed
        assert fixed.fte is not None
        assert fixed.fte > 0
        assert fixed.startdatum <= REFERENCE_DATE
        assert fixed.einddatum is None or fixed.einddatum >= REFERENCE_DATE
        assert fixed.kostenplaats == cost_centre_of(fixed.org_unit_id)


def test_each_bad_contract_changes_one_column():
    """Injected and fixed differ in exactly one column."""
    for bad in BAD_CONTRACTS:
        injected, fixed = bad.injected.model_dump(), bad.fixed.model_dump()
        assert len([column for column in injected if injected[column] != fixed[column]]) == 1
