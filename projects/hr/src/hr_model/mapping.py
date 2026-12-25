# SPDX-License-Identifier: MPL-2.0
"""Map current HR gold rows to OEAPI v6 `Person` and `Organisation`."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal

import polars as pl

from hr_model.models import CedaHr, HrContract, PersonExt
from hr_model.rules import (
    COST_CENTRE_CODE_TYPE,
    EMPLOYEE_ROLE,
    IDENTIFIER_TYPE,
    ORGANISATION_CODE_TYPE,
    ORGANISATION_ID_NAMESPACE,
    PERSON_ID_NAMESPACE,
    is_active,
)
from srdp.oeapi.models import IdentifierEntry, LanguageTypedString, Organisation, Person

NAME_LANGUAGE = "nl-NL"


def _active_contracts_by_employee(contracts: pl.DataFrame, reference_date: date) -> dict[str, list[HrContract]]:
    """Group the contracts that are active on the reference date by employee."""
    grouped: dict[str, list[HrContract]] = defaultdict(list)
    for row in contracts.filter(is_active(reference_date)).iter_rows(named=True):
        grouped[row["employee_id"]].append(
            HrContract(fte=float(row["fte"]), cost_centre=row["cost_centre_code"], contract_type=row["contract_type"])
        )
    return grouped


def _total_fte(contracts: list[HrContract]) -> float:
    """Sum the contract fte exactly and convert to float once."""
    return float(sum((Decimal(str(c.fte)) for c in contracts), Decimal(0)))


def to_persons(employees: pl.DataFrame, contracts: pl.DataFrame, reference_date: date) -> list[Person]:
    """Map current employee rows to OEAPI persons.

    Args:
        employees: Current rows of `hr_employee`.
        contracts: Current rows of `hr_contract`.
        reference_date: Date on which a contract counts as active.

    Returns:
        One person per employee, in the order of `employees`.
    """
    active = _active_contracts_by_employee(contracts, reference_date)
    persons: list[Person] = []
    for row in employees.iter_rows(named=True):
        employee_id = row["employee_id"]
        employee_contracts = active.get(employee_id, [])
        persons.append(
            Person(
                person_id=str(uuid.uuid5(PERSON_ID_NAMESPACE, employee_id)),
                primary_code=IdentifierEntry(code_type=IDENTIFIER_TYPE, code=employee_id),
                given_name=row["given_name"],
                surname_prefix=row["surname_prefix"],
                surname=row["surname"],
                display_name=row["display_name"],
                affiliations=[EMPLOYEE_ROLE],
                ext=PersonExt(ceda_hr=CedaHr(fte=_total_fte(employee_contracts), contracts=employee_contracts)),
            )
        )
    return persons


def to_organisations(organisations: pl.DataFrame) -> list[Organisation]:
    """Map current organisation unit rows to OEAPI organisations.

    Args:
        organisations: Current rows of `hr_organisation`.

    Returns:
        One organisation per unit, in the order of `organisations`.
    """
    result: list[Organisation] = []
    for row in organisations.iter_rows(named=True):
        parent = row["parent_org_unit_id"]
        cost_centre = row["cost_centre_code"]
        result.append(
            Organisation(
                organisation_id=str(uuid.uuid5(ORGANISATION_ID_NAMESPACE, row["org_unit_id"])),
                primary_code=IdentifierEntry(code_type=ORGANISATION_CODE_TYPE, code=row["org_unit_id"]),
                organisation_type=row["org_unit_type"],
                name=[LanguageTypedString(language=NAME_LANGUAGE, value=row["name"])],
                parent_id=None if parent is None else str(uuid.uuid5(ORGANISATION_ID_NAMESPACE, parent)),
                other_codes=[]
                if cost_centre is None
                else [IdentifierEntry(code_type=COST_CENTRE_CODE_TYPE, code=cost_centre)],
            )
        )
    return result
