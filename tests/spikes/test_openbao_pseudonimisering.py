# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the OpenBao pseudonymisation spike (#380)."""

import hmac
import importlib
import re
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from faker.providers.person.nl_NL import Provider as DutchPerson

from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA, generate

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "spikes" / "openbao-pseudonimisering" / "runner"


def load(name: str) -> ModuleType:
    """Import a module of the spike runner."""
    sys.path.insert(0, str(RUNNER))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(RUNNER))


treatment = load("ps_treatment")

MUTATED = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
EMPLOYEE = {
    "employee_id": "100042",
    "voornaam": "Anna",
    "tussenvoegsel": "van",
    "achternaam": "Zorvik",
    "status": "A",
    "mutatiedatum": MUTATED,
    "bsn": "12345678",
}
CONTRACT = {
    "contract_id": "100042-1",
    "employee_id": "100042",
    "org_unit_id": "TEC-ICT",
    "kostenplaats": "4110",
    "contracttype": "V",
    "fte": 0.6,
    "startdatum": date(2019, 9, 1),
    "einddatum": None,
    "mutatiedatum": MUTATED,
    "salaris": Decimal("3456.37"),
    "schaal": next(iter(treatment.SCALES)),
}
ORG_UNIT = {
    "org_unit_id": "TEC",
    "naam": "Techniek",
    "afkorting": "TEC",
    "parent_id": "DH",
    "type": "faculty",
    "kostenplaats": "4100",
    "leidinggevende_id": "100042",
    "mutatiedatum": MUTATED,
}
ABSENCE = {
    "verzuim_id": "V-0001",
    "bsn": "12345678",
    "startdatum": date(2026, 3, 2),
    "einddatum": date(2026, 3, 13),
    "mutatiedatum": MUTATED,
    "reden": "kwibbelgriep",
}
NAME_COLUMNS = {"voornaam": "FIRST_NAMES", "tussenvoegsel": "PREFIXES", "achternaam": "SURNAMES"}


def fake_hmac(values):
    return [hmac.digest(b"k", v.encode(), "sha256") for v in values]


def treat_one(table, row):
    (treated,) = treatment.treat_page(table, [row], fake_hmac)
    return treated


def test_every_source_column_has_a_treatment() -> None:
    assert set(treatment.TREATMENTS["employee"]) == {*EMPLOYEE_SCHEMA, "bsn"}
    assert set(treatment.TREATMENTS["contract"]) == {*CONTRACT_SCHEMA, "salaris", "schaal"}
    assert set(treatment.TREATMENTS["organisation_unit"]) == set(ORG_UNIT_SCHEMA)
    assert set(treatment.TREATMENTS["verzuim"]) == {
        "verzuim_id", "bsn", "startdatum", "einddatum", "mutatiedatum", "reden"}  # fmt: skip


def test_unknown_column_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match=r"employee.*iban") as error:
        treatment.treat_page("employee", [{**EMPLOYEE, "iban": "NL00SECRET"}], fake_hmac)
    assert "NL00SECRET" not in str(error.value)


def test_unknown_table_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match="payroll"):
        treatment.treat_page("payroll", [EMPLOYEE], fake_hmac)


@pytest.mark.parametrize("bsn", ["012345678", "12345678", "  12345678 "])
def test_bsn_forms_share_a_pseudonym(bsn: str) -> None:
    row = treat_one("employee", {**EMPLOYEE, "bsn": bsn})
    assert row["bsn"] == treatment.pseudonym("bsn", fake_hmac(["bsn:012345678"])[0])
    assert re.fullmatch(r"bsn_[0-9a-f]{32}", row["bsn"])


@pytest.mark.parametrize("blank", [None, "  "])
def test_blank_value_stays_blank(blank: str | None) -> None:
    """``None`` stays ``None`` and spaces become the empty string, also for names."""
    row = treat_one("employee", {**EMPLOYEE, "bsn": blank, "tussenvoegsel": blank})
    expected = None if blank is None else ""
    assert row["bsn"] == expected
    assert row["tussenvoegsel"] == expected


def test_domains_differ() -> None:
    employee = treat_one("employee", {**EMPLOYEE, "employee_id": "100042", "bsn": "100042"})
    absence = treat_one("verzuim", {**ABSENCE, "verzuim_id": "100042"})
    digests = {
        employee["employee_id"].removeprefix("persnr_"),
        employee["bsn"].removeprefix("bsn_"),
        absence["verzuim_id"].removeprefix("verzuim_"),
    }
    assert len(digests) == 3


def test_contract_id_keeps_its_number() -> None:
    row = treat_one("contract", CONTRACT)
    assert row["contract_id"] == f"{row['employee_id']}-1"


@pytest.mark.parametrize("value", ["100042", "100042-geheim", "100042-1-2"])
def test_odd_contract_id_leaves_nothing(value: str) -> None:
    row = treat_one("contract", {**CONTRACT, "contract_id": value})
    assert re.fullmatch(r"persnr_[0-9a-f]{32}", row["contract_id"])


def test_names_come_from_the_lists() -> None:
    """Spaces and capitals in the source do not change the fictitious name."""
    rows = [{**EMPLOYEE, **dict.fromkeys(NAME_COLUMNS, value)} for value in ("  Anna ", "ANNA", "Anna")]
    treated = treatment.treat_page("employee", rows, fake_hmac)
    for column, names in NAME_COLUMNS.items():
        assert treated[0][column] in getattr(treatment, names)
        assert {row[column] for row in treated} == {treated[0][column]}


@pytest.mark.parametrize(
    ("names", "column", "pools"),
    [
        ("FIRST_NAMES", "voornaam", ("first_names", "first_names_male", "first_names_female")),
        ("SURNAMES", "achternaam", ("last_names",)),
    ],
)
def test_fictitious_names_are_not_source_names(names: str, column: str, pools: tuple[str, ...]) -> None:
    """No name of the list occurs in the generated source or in the Faker pool it draws from."""
    source = {name for pool in pools for name in getattr(DutchPerson, pool, ())}
    assert source
    source |= set(generate().employees[column])
    fictitious = {name.casefold() for name in getattr(treatment, names)}
    assert not fictitious & {name.strip().casefold() for name in source}


def test_new_name_changes_the_result() -> None:
    old = treat_one("employee", EMPLOYEE)
    new = treat_one("employee", {**EMPLOYEE, "achternaam": "Quellby"})
    assert new["achternaam"] != old["achternaam"]
    assert new["voornaam"] == old["voornaam"]


@pytest.mark.parametrize("scale", sorted(treatment.SCALES))
def test_salary_stays_in_scale(scale: str) -> None:
    rows = [{**CONTRACT, "schaal": scale, "salaris": Decimal(f"{2000 + i}.37")} for i in range(100)]
    low, high = treatment.SCALES[scale]
    salaries = [row["salaris"] for row in treatment.treat_page("contract", rows, fake_hmac)]
    assert all(salary == int(salary) and low <= salary <= high for salary in salaries)
    assert len(set(salaries)) > 1


def test_empty_salary_stays_empty() -> None:
    assert treat_one("contract", {**CONTRACT, "salaris": None, "schaal": None})["salaris"] is None


def test_unknown_scale_stops() -> None:
    with pytest.raises(treatment.TreatmentError, match=r"contract.*schaal.*1 value") as error:
        treatment.treat_page("contract", [CONTRACT, {**CONTRACT, "schaal": "X99"}], fake_hmac)
    assert "3456" not in str(error.value)
    assert "X99" not in str(error.value)


@pytest.mark.parametrize(
    ("table", "row", "column"),
    [("contract", CONTRACT, "salaris"), ("verzuim", ABSENCE, "startdatum")],
)
def test_wrong_type_stops(table: str, row: dict, column: str) -> None:
    """A salary or date as text stops with the column name and without the text."""
    with pytest.raises(treatment.TreatmentError, match=rf"{table}.*{column}") as error:
        treatment.treat_page(table, [{**row, column: "SECRET"}], fake_hmac)
    assert "SECRET" not in str(error.value)


def test_absence_shifts_whole_weeks() -> None:
    row = treat_one("verzuim", ABSENCE)
    shift = row["startdatum"] - ABSENCE["startdatum"]
    assert shift.days % 7 == 0
    assert 28 <= abs(shift.days) <= 182
    assert row["einddatum"] - ABSENCE["einddatum"] == shift
    assert row["mutatiedatum"] - ABSENCE["mutatiedatum"] == shift
    assert "reden" not in row


@pytest.mark.parametrize("bsn", [None, "", "  "])
def test_absence_without_bsn_still_shifts(bsn: str | None) -> None:
    row = treat_one("verzuim", {**ABSENCE, "bsn": bsn})
    assert row["startdatum"] != ABSENCE["startdatum"]
    assert not row["bsn"]


def test_shift_covers_both_directions() -> None:
    rows = [{**ABSENCE, "bsn": str(100_000_000 + i)} for i in range(1000)]
    treated = treatment.treat_page("verzuim", rows, fake_hmac)
    weeks = {(row["startdatum"] - ABSENCE["startdatum"]).days // 7 for row in treated}
    assert weeks == {*range(-26, -3), *range(4, 27)}


@pytest.mark.parametrize(
    ("table", "row", "changed"),
    [
        ("organisation_unit", ORG_UNIT, {"leidinggevende_id"}),
        ("employee", EMPLOYEE, {"employee_id", "bsn", "voornaam", "tussenvoegsel", "achternaam"}),
        ("contract", CONTRACT, {"contract_id", "employee_id", "salaris"}),
    ],
)
def test_other_columns_stay_equal(table: str, row: dict, changed: set[str]) -> None:
    treated = treat_one(table, row)
    assert list(treated) == list(row)
    assert {column for column in row if treated[column] != row[column]} == changed


def test_page_sends_equal_input_once() -> None:
    """One call for the whole page, without duplicate values."""
    calls = []

    def recording(values):
        calls.append(list(values))
        return fake_hmac(values)

    treatment.treat_page("contract", [CONTRACT, CONTRACT], recording)
    (values,) = calls
    assert sorted(values) == ["persnr:100042", "salaris:100042-1:3456.37"]


@pytest.mark.parametrize(
    ("table", "row", "expected"),
    [
        ("employee", {"employee_id": " 100042", "achternaam": " Zorvik "}, {"naam:achternaam:100042:zorvik"}),
        ("verzuim", {"bsn": "12345678", "startdatum": date(2026, 3, 2)}, {"verschuiving:012345678"}),
        ("verzuim", {"verzuim_id": "V-1", "startdatum": date(2026, 3, 2)}, {"verschuiving:verzuim:V-1"}),
    ],
)
def test_derivation_input(table: str, row: dict, expected: set[str]) -> None:
    """Each derivation sends the fixed HMAC input of its domain."""
    sent = []

    def recording(values):
        sent.extend(values)
        return fake_hmac(values)

    treatment.treat_page(table, [row], recording)
    assert expected <= set(sent)


def test_failed_hmac_names_the_column() -> None:
    """Only the BSN values fail: the message names table, column and count."""

    def failing(values):
        reason = "item error"
        raise treatment.HmacError(reason, tuple(i for i, v in enumerate(values) if v.startswith("bsn:")))

    with pytest.raises(treatment.TreatmentError, match=r"employee.*bsn.*1 value") as error:
        treatment.treat_page("employee", [EMPLOYEE], failing)
    assert "12345678" not in str(error.value)
    assert "12345678" not in str(error.value.__cause__)
    assert "voornaam" not in str(error.value)


def test_failed_batch_names_all_columns() -> None:
    """Without failed positions, the whole batch counts as failed."""

    def failing(values):
        reason = "sealed"
        raise treatment.HmacError(reason, ())

    with pytest.raises(treatment.TreatmentError, match=r"contract.*contract_id.*salaris.*3 value.*sealed"):
        treatment.treat_page("contract", [{**CONTRACT, "employee_id": "100043"}], failing)
