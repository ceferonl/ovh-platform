# SPDX-License-Identifier: MPL-2.0
"""Generate the fictitious HR source rows from a fixed seed, without I/O."""

import random
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

import polars as pl
from faker import Faker

SEED = 20270118
REFERENCE_DATE = date(2027, 1, 4)
MUTATION_CONTRACT_ID = "100042-1"
MUTATION_DEPARTMENT = "TEC-ICT"

_FIRST_EMPLOYEE = 100001
_EMPLOYEE_COUNT = 200
_LEFT_IDS = frozenset(range(100187, 100196))
_FUTURE_IDS = frozenset(range(100196, 100201))
_CONCURRENT_IDS = tuple(range(100171, 100177))
_CONSECUTIVE_IDS = tuple(range(100177, 100183))
_ENDS_ON_REFERENCE_IDS = frozenset({100101, 100102})
_DIRTY_NAME_IDS = tuple(range(100031, 100039))
_SPELLED_OUT_IDS = frozenset({100011, 100022, 100033, 100044, 100055})
_MUTATION_EMPLOYEE = 100042

_FUTURE_START = date(2027, 2, 1)
_MUTATION_START = date(2019, 9, 1)
_ENDS_ON_REFERENCE_START = date(2026, 1, 5)
_HIRED_FROM, _HIRED_UNTIL = date(1995, 1, 1), date(2026, 12, 31)
_TEMPORARY_END_UNTIL = date(2028, 12, 31)
_LEFT_START_FROM, _LEFT_START_UNTIL = date(2005, 1, 1), date(2025, 6, 30)
_LEFT_END_FROM, _LEFT_END_UNTIL = date(2026, 1, 1), date(2026, 11, 30)
_CONSECUTIVE_SWITCH_FROM, _CONSECUTIVE_SWITCH_UNTIL = date(2023, 1, 1), date(2025, 12, 31)
_CONCURRENT_FROM, _CONCURRENT_UNTIL = date(2010, 1, 1), date(2025, 12, 31)
_CONCURRENT_FTE = (0.5, 0.4)
_MUTATED_FROM = datetime(2025, 1, 1, tzinfo=UTC)
_MUTATED_UNTIL = datetime(2026, 11, 30, tzinfo=UTC)
_TEMPORARY_EVERY = 10
_TEMPORARY_SLOTS = frozenset({0, 3, 6})
_SECONDED_SHARE = 0.1
_PREFIX_SHARE = 0.15
_PREFIXES = ("van", "de", "van der", "van den", "ter")
_FTE_CHOICES = (1.0, 0.8, 0.6, 0.5, 0.4, 0.2)
_FTE_WEIGHTS = (40, 25, 15, 10, 5, 5)
_SPELLED_OUT = {"V": "vast", "T": "tijdelijk"}


class OrgUnit(NamedTuple):
    """One fixed organisation unit, in the column order of ``organisation_unit``."""

    org_unit_id: str
    naam: str
    afkorting: str
    parent_id: str | None
    unit_type: str
    kostenplaats: str


ORG_UNITS = (
    OrgUnit("DH", "Demo Hogeschool", "DH", None, "root", "1000"),
    OrgUnit("TEC", "Techniek", "TEC", "DH", "faculty", "4100"),
    OrgUnit("ZOR", "Gezondheid & Zorg", "ZOR", "DH", "faculty", "4200"),
    OrgUnit("BEC", "Business & Economie", "BEC", "DH", "faculty", "4300"),
    OrgUnit("ONW", "Onderwijs", "ONW", "DH", "faculty", "4400"),
    OrgUnit("BDV", "Bedrijfsvoering", "BDV", "DH", "faculty", "4500"),
    OrgUnit("TEC-ICT", "ICT & Media", "ICT", "TEC", "department", "4110"),
    OrgUnit("TEC-WTB", "Werktuigbouwkunde", "WTB", "TEC", "department", "4120"),
    OrgUnit("TEC-BOU", "Bouwkunde", "BOU", "TEC", "department", "4130"),
    OrgUnit("ZOR-VPK", "Verpleegkunde", "VPK", "ZOR", "department", "4210"),
    OrgUnit("ZOR-FYS", "Fysiotherapie", "FYS", "ZOR", "department", "4220"),
    OrgUnit("ZOR-VED", "Voeding en Diëtetiek", "VED", "ZOR", "department", "4230"),
    OrgUnit("BEC-ACC", "Accountancy", "ACC", "BEC", "department", "4310"),
    OrgUnit("BEC-BKO", "Bedrijfskunde", "BKO", "BEC", "department", "4320"),
    OrgUnit("BEC-COM", "Communicatie", "COM", "BEC", "department", "4330"),
    OrgUnit("ONW-PAB", "Pabo", "PAB", "ONW", "department", "4410"),
    OrgUnit("ONW-LER", "Lerarenopleidingen", "LER", "ONW", "department", "4420"),
    OrgUnit("ONW-PED", "Pedagogiek", "PED", "ONW", "department", "4430"),
    OrgUnit("BDV-FIN", "Financiën", "FIN", "BDV", "department", "4510"),
    OrgUnit("BDV-HRM", "Personeelszaken", "HRM", "BDV", "department", "4520"),
    OrgUnit("BDV-INF", "Informatievoorziening", "INF", "BDV", "department", "4530"),
)
DEPARTMENTS = tuple(unit.org_unit_id for unit in ORG_UNITS if unit.unit_type == "department")
_COST_CENTRES = {unit.org_unit_id: unit.kostenplaats for unit in ORG_UNITS}
_PARENTS = {unit.org_unit_id: unit.parent_id for unit in ORG_UNITS}

ORG_UNIT_SCHEMA = pl.Schema({
    "org_unit_id": pl.String, "naam": pl.String, "afkorting": pl.String, "parent_id": pl.String,
    "type": pl.String, "kostenplaats": pl.String, "leidinggevende_id": pl.String,
    "mutatiedatum": pl.Datetime("us", "UTC"),
})  # fmt: skip
EMPLOYEE_SCHEMA = pl.Schema({
    "employee_id": pl.String, "voornaam": pl.String, "tussenvoegsel": pl.String, "achternaam": pl.String,
    "status": pl.String, "mutatiedatum": pl.Datetime("us", "UTC"),
})  # fmt: skip
CONTRACT_SCHEMA = pl.Schema({
    "contract_id": pl.String, "employee_id": pl.String, "org_unit_id": pl.String, "kostenplaats": pl.String,
    "contracttype": pl.String, "fte": pl.Float64, "startdatum": pl.Date, "einddatum": pl.Date,
    "mutatiedatum": pl.Datetime("us", "UTC"),
})  # fmt: skip


class SourceTables(NamedTuple):
    """The three source tables as Polars frames."""

    organisation_units: pl.DataFrame
    employees: pl.DataFrame
    contracts: pl.DataFrame


def cost_centre_of(org_unit_id: str) -> str:
    """Return the cost centre of an organisation unit.

    Raises:
        KeyError: If ``org_unit_id`` is not one of ``ORG_UNITS``.
    """
    return _COST_CENTRES[org_unit_id]


def generate(seed: int = SEED) -> SourceTables:
    """Build the three source tables. The same ``seed`` always gives the same rows."""
    rng = random.Random(seed)  # noqa: S311 - fictitious demo data, not security
    fake = Faker("nl_NL")
    fake.seed_instance(seed)
    employee_ids = range(_FIRST_EMPLOYEE, _FIRST_EMPLOYEE + _EMPLOYEE_COUNT)
    return SourceTables(
        organisation_units=_organisation_units(rng),
        employees=_employees(employee_ids, rng, fake),
        contracts=_contracts(employee_ids, rng),
    )


def _mutated_at(rng: random.Random) -> datetime:
    """Draw a ``mutatiedatum`` in the fixed window, so every demo ``now()`` is later."""
    span = int((_MUTATED_UNTIL - _MUTATED_FROM).total_seconds())
    return _MUTATED_FROM + timedelta(seconds=rng.randrange(span))


def _day_between(rng: random.Random, first: date, last: date) -> date:
    """Draw a date from ``first`` to ``last``, both inclusive."""
    return first + timedelta(days=rng.randrange((last - first).days + 1))


def _organisation_units(rng: random.Random) -> pl.DataFrame:
    rows = [(*unit, str(_FIRST_EMPLOYEE + index), _mutated_at(rng)) for index, unit in enumerate(ORG_UNITS)]
    return pl.DataFrame(rows, schema=ORG_UNIT_SCHEMA, orient="row")


def _status(employee_id: int) -> str:
    if employee_id in _LEFT_IDS:
        return "U"
    if employee_id in _FUTURE_IDS:
        return "T"
    return "A"


def _surname(fake: Faker) -> str:
    """Draw a Faker surname without a prefix, a second part or capitals only, such as ``VI``."""
    while " " in (surname := fake.last_name()) or surname.isupper():
        pass
    return surname


def _employees(employee_ids: range, rng: random.Random, fake: Faker) -> pl.DataFrame:
    rows = []
    for employee_id in employee_ids:
        first_name, surname = fake.first_name(), _surname(fake)
        prefix = rng.choice(_PREFIXES) if rng.random() < _PREFIX_SHARE else None
        if employee_id in _DIRTY_NAME_IDS:
            if _DIRTY_NAME_IDS.index(employee_id) % 2 == 0:
                first_name = f"  {first_name} "
            else:
                surname = surname.upper()
        rows.append((str(employee_id), first_name, prefix, surname, _status(employee_id), _mutated_at(rng)))
    return pl.DataFrame(rows, schema=EMPLOYEE_SCHEMA, orient="row")


def _department(employee_id: int) -> str:
    if employee_id == _MUTATION_EMPLOYEE:
        return MUTATION_DEPARTMENT
    return DEPARTMENTS[(employee_id - _FIRST_EMPLOYEE) % len(DEPARTMENTS)]


def _sibling_department(department: str) -> str:
    """Return the next department of the same faculty."""
    siblings = [unit for unit in DEPARTMENTS if _PARENTS[unit] == _PARENTS[department]]
    return siblings[(siblings.index(department) + 1) % len(siblings)]


def _cost_centre(department: str, rng: random.Random) -> str:
    """Return the department's cost centre, or for about 10 % another existing one."""
    if rng.random() < _SECONDED_SHARE:
        return rng.choice([centre for unit, centre in _COST_CENTRES.items() if unit != department])
    return _COST_CENTRES[department]


def _fte(rng: random.Random) -> float:
    return rng.choices(_FTE_CHOICES, weights=_FTE_WEIGHTS)[0]


def _contract_type(employee_id: int) -> str:
    """Give three in ten employees a temporary contract."""
    return "T" if employee_id % _TEMPORARY_EVERY in _TEMPORARY_SLOTS else "V"


class _Contract(NamedTuple):
    sequence: int
    department: str
    cost_centre: str
    contract_type: str
    fte: float
    start: date
    end: date | None


def _contracts_of(employee_id: int, rng: random.Random) -> list[_Contract]:
    """Plan the contracts of one employee from the fixed groups of the spec."""
    department = _department(employee_id)
    if employee_id == _MUTATION_EMPLOYEE:
        return [_Contract(1, department, cost_centre_of(department), "V", 0.6, _MUTATION_START, None)]
    cost_centre = _cost_centre(department, rng)
    if employee_id in _CONSECUTIVE_IDS:
        return _consecutive(department, cost_centre, rng)
    if employee_id in _CONCURRENT_IDS:
        return _concurrent(department, cost_centre, rng)
    return [_single(employee_id, department, cost_centre, rng)]


def _consecutive(department: str, cost_centre: str, rng: random.Random) -> list[_Contract]:
    """Plan a temporary contract that ended, and a permanent one from the next day."""
    first_end = _day_between(rng, _CONSECUTIVE_SWITCH_FROM, _CONSECUTIVE_SWITCH_UNTIL)
    fte = _fte(rng)
    return [
        _Contract(1, department, cost_centre, "T", fte, first_end - timedelta(days=365), first_end),
        _Contract(2, department, cost_centre, "V", fte, first_end + timedelta(days=1), None),
    ]


def _concurrent(department: str, cost_centre: str, rng: random.Random) -> list[_Contract]:
    """Plan two running permanent contracts in two departments of one faculty."""
    start = _day_between(rng, _CONCURRENT_FROM, _CONCURRENT_UNTIL)
    sibling = _sibling_department(department)
    return [
        _Contract(1, department, cost_centre, "V", _CONCURRENT_FTE[0], start, None),
        _Contract(2, sibling, cost_centre_of(sibling), "V", _CONCURRENT_FTE[1], start, None),
    ]


def _single(employee_id: int, department: str, cost_centre: str, rng: random.Random) -> _Contract:
    """Plan the one contract of an employee outside the fixed groups with two."""
    contract_type = "T" if employee_id in _ENDS_ON_REFERENCE_IDS else _contract_type(employee_id)
    start, end = _period(employee_id, contract_type, rng)
    return _Contract(1, department, cost_centre, contract_type, _fte(rng), start, end)


def _period(employee_id: int, contract_type: str, rng: random.Random) -> tuple[date, date | None]:
    """Draw start and end date, so that the status and the active rule agree."""
    if employee_id in _ENDS_ON_REFERENCE_IDS:
        return _ENDS_ON_REFERENCE_START, REFERENCE_DATE
    if employee_id in _FUTURE_IDS:
        return _FUTURE_START, _FUTURE_START + timedelta(days=364) if contract_type == "T" else None
    if employee_id in _LEFT_IDS:
        return _day_between(rng, _LEFT_START_FROM, _LEFT_START_UNTIL), _day_between(
            rng, _LEFT_END_FROM, _LEFT_END_UNTIL
        )
    start = _day_between(rng, _HIRED_FROM, _HIRED_UNTIL)
    if contract_type == "V":
        return start, None
    return start, _day_between(rng, REFERENCE_DATE + timedelta(days=1), _TEMPORARY_END_UNTIL)


def _contracts(employee_ids: range, rng: random.Random) -> pl.DataFrame:
    rows = [
        (
            f"{employee_id}-{contract.sequence}", str(employee_id), contract.department, contract.cost_centre,
            _SPELLED_OUT[contract.contract_type] if employee_id in _SPELLED_OUT_IDS else contract.contract_type,
            contract.fte, contract.start, contract.end, _mutated_at(rng),
        )
        for employee_id in employee_ids
        for contract in _contracts_of(employee_id, rng)
    ]  # fmt: skip
    return pl.DataFrame(rows, schema=CONTRACT_SCHEMA, orient="row")
