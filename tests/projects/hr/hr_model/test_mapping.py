# SPDX-License-Identifier: MPL-2.0
import json
import uuid
from datetime import date

import polars as pl
import pytest

from hr_model.mapping import to_organisations, to_persons
from hr_model.rules import ORGANISATION_ID_NAMESPACE, PERSON_ID_NAMESPACE
from seed.generate import REFERENCE_DATE

TODAY = date(2026, 6, 1)


def _employees(*ids: str) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "employee_id": list(ids),
            "given_name": ["Anna"] * len(ids),
            "surname_prefix": [None] * len(ids),
            "surname": ["Jansen"] * len(ids),
            "display_name": ["Anna Jansen"] * len(ids),
        },
        schema_overrides={"surname_prefix": pl.String},
    )


def _contracts(rows: list[tuple[str, str, float, date, date | None]]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "employee_id": [r[0] for r in rows],
            "contract_type": [r[1] for r in rows],
            "cost_centre_code": ["CC-1"] * len(rows),
            "fte": [r[2] for r in rows],
            "start_date": [r[3] for r in rows],
            "end_date": [r[4] for r in rows],
        },
        schema_overrides={"end_date": pl.Date},
    )


def _dump(model) -> dict:
    return model.model_dump(mode="json", exclude_none=True)


def test_person_validates_against_v6(gold_tables, oeapi_schema):
    """Every person built from the seed passes the OEAPI v6 Person schema."""
    validator = oeapi_schema("schemas/Person.yaml", "")
    persons = to_persons(gold_tables.employees, gold_tables.contracts, REFERENCE_DATE)
    assert persons
    for person in persons:
        validator.validate(_dump(person))


def test_person_has_required_codes(gold_tables):
    """The first person has a stable uuid, the identifier code and the employee affiliation."""
    persons = to_persons(gold_tables.employees, gold_tables.contracts, REFERENCE_DATE)
    employee_id = gold_tables.employees["employee_id"][0]
    dumped = _dump(persons[0])
    assert dumped["personId"] == str(uuid.uuid5(PERSON_ID_NAMESPACE, employee_id))
    assert dumped["primaryCode"] == {"codeType": "identifier", "code": employee_id}
    assert dumped["activeEnrolment"] is False
    assert dumped["affiliations"] == ["employee"]


def test_ceda_hr_sums_active_contracts():
    """FTE is the sum of the active contracts and an ended contract is left out."""
    contracts = _contracts(
        [
            ("E1", "permanent", 0.5, date(2025, 1, 1), None),
            ("E1", "temporary", 0.3, date(2026, 1, 1), date(2026, 12, 31)),
            ("E1", "temporary", 0.2, date(2024, 1, 1), date(2025, 12, 31)),
        ]
    )
    dumped = _dump(to_persons(_employees("E1"), contracts, TODAY)[0])
    ceda_hr = dumped["ext"]["x-ceda-hr"]
    assert ceda_hr["fte"] == pytest.approx(0.8)
    assert len(ceda_hr["contracts"]) == 2
    assert all(c["costCentre"] and c["contractType"] for c in ceda_hr["contracts"])


def test_fte_sum_is_exact():
    """Fte 0.4 and 0.2 sum to exactly 0.6 in the JSON."""
    contracts = _contracts(
        [("E1", "permanent", 0.4, date(2025, 1, 1), None), ("E1", "temporary", 0.2, date(2025, 1, 1), None)]
    )
    dumped = _dump(to_persons(_employees("E1"), contracts, TODAY)[0])
    assert json.dumps(dumped["ext"]["x-ceda-hr"]["fte"]) == "0.6"


def test_no_active_contract_gives_zero_fte():
    """An employee with only a future contract stays in the list with fte 0."""
    contracts = _contracts([("E1", "permanent", 1.0, date(2027, 1, 1), None)])
    dumped = _dump(to_persons(_employees("E1"), contracts, TODAY)[0])
    assert dumped["ext"]["x-ceda-hr"] == {"fte": 0, "contracts": []}


def test_organisation_validates_against_v6(gold_tables, oeapi_schema):
    """Every organisation built from the seed passes the OEAPI v6 Organisation schema."""
    validator = oeapi_schema("schemas/Organisation.yaml", "")
    organisations = to_organisations(gold_tables.organisations)
    assert organisations
    for organisation in organisations:
        validator.validate(_dump(organisation))


def test_organisation_codes(gold_tables):
    """Codes, name and parent follow the mapping, and the top has no parent."""
    rows = gold_tables.organisations.iter_rows(named=True)
    for row, organisation in zip(rows, to_organisations(gold_tables.organisations), strict=True):
        dumped = _dump(organisation)
        assert dumped["primaryCode"] == {"codeType": "organisation_id", "code": row["org_unit_id"]}
        assert dumped["otherCodes"] == [{"codeType": "x-cost_centre", "code": row["cost_centre_code"]}]
        assert dumped["name"] == [{"language": "nl-NL", "value": row["name"]}]
        parent = row["parent_org_unit_id"]
        if parent is None:
            assert "parentId" not in dumped
        else:
            assert dumped["parentId"] == str(uuid.uuid5(ORGANISATION_ID_NAMESPACE, parent))
