# SPDX-License-Identifier: MPL-2.0
"""OEAPI persons and organisations of HR, read from the ODS."""

import uuid
from datetime import date

import polars as pl

from hr_model.mapping import to_organisations, to_persons
from hr_model.rules import EMPLOYEE_ROLE, ORGANISATION_ID_NAMESPACE, PERSON_ID_NAMESPACE
from srdp.ods.reader import OdsReader
from srdp.oeapi.identifiers import stable_uuid
from srdp.oeapi.models import Organisation, Person
from srdp.oeapi.source import PersonQuery, ResourceNotFoundError

EMPLOYEE_PAGE_SQL = """
SELECT employee_id, given_name, surname_prefix, surname, display_name
FROM hr_employee
WHERE (%(since)s::timestamptz IS NULL OR modified_at >= %(since)s)
ORDER BY employee_id LIMIT %(limit)s OFFSET %(offset)s
"""
EMPLOYEE_BY_KEY_SQL = """
SELECT employee_id, given_name, surname_prefix, surname, display_name
FROM hr_employee
WHERE employee_id = %(key)s
"""
EMPLOYEE_KEYS_SQL = "SELECT employee_id FROM hr_employee"
CONTRACTS_OF_SQL = """
SELECT employee_id, fte, cost_centre_code, contract_type, start_date, end_date
FROM hr_contract
WHERE employee_id = ANY(%(employee_ids)s)
ORDER BY contract_id
"""
ORGANISATION_PAGE_SQL = """
SELECT org_unit_id, name, parent_org_unit_id, org_unit_type, cost_centre_code
FROM hr_organisation
ORDER BY org_unit_id LIMIT %(limit)s OFFSET %(offset)s
"""
ORGANISATION_BY_KEY_SQL = """
SELECT org_unit_id, name, parent_org_unit_id, org_unit_type, cost_centre_code
FROM hr_organisation
WHERE org_unit_id = %(key)s
"""
ORGANISATION_KEYS_SQL = "SELECT org_unit_id FROM hr_organisation"


class HrOeapiSource:
    """Serves employees as persons and organisation units as organisations."""

    affiliations = frozenset({EMPLOYEE_ROLE})

    def __init__(self, ods: OdsReader) -> None:
        """Store the reader of the ODS tables."""
        self._ods = ods

    def persons(self, query: PersonQuery) -> list[Person]:
        """Return a page of employees with their active contracts, ordered by employee number.

        Args:
            query: Row limit, row offset, start of the changes and reference date.

        Returns:
            At most `query.limit` persons.
        """
        employees = self._ods.frame(
            EMPLOYEE_PAGE_SQL, {"since": query.since, "limit": query.limit, "offset": query.offset}
        )
        return self._persons_of(employees, query.on)

    def person(self, person_id: uuid.UUID, on: date) -> Person:
        """Return one employee with the contracts that are active on the reference date.

        Args:
            person_id: Stable uuid of the employee.
            on: Reference date.

        Returns:
            The employee as a person.

        Raises:
            ResourceNotFoundError: No current employee has that uuid.
        """
        employee_id = self._key_for(EMPLOYEE_KEYS_SQL, PERSON_ID_NAMESPACE, person_id)
        employees = self._ods.frame(EMPLOYEE_BY_KEY_SQL, {"key": employee_id})
        if employees.is_empty():
            raise ResourceNotFoundError(person_id)
        return self._persons_of(employees, on)[0]

    def organisations(self, limit: int, offset: int) -> list[Organisation]:
        """Return a page of organisation units, ordered by unit code.

        Args:
            limit: Highest number of units to return.
            offset: Number of units to skip.

        Returns:
            At most `limit` organisations.
        """
        return to_organisations(self._ods.frame(ORGANISATION_PAGE_SQL, {"limit": limit, "offset": offset}))

    def organisation(self, organisation_id: uuid.UUID) -> Organisation:
        """Return one organisation unit.

        Args:
            organisation_id: Stable uuid of the unit.

        Returns:
            The unit as an organisation.

        Raises:
            ResourceNotFoundError: No current unit has that uuid.
        """
        org_unit_id = self._key_for(ORGANISATION_KEYS_SQL, ORGANISATION_ID_NAMESPACE, organisation_id)
        organisations = self._ods.frame(ORGANISATION_BY_KEY_SQL, {"key": org_unit_id})
        if organisations.is_empty():
            raise ResourceNotFoundError(organisation_id)
        return to_organisations(organisations)[0]

    def _key_for(self, keys_sql: str, namespace: uuid.UUID, resource_id: uuid.UUID) -> str:
        """Find the business key whose stable uuid is `resource_id`.

        Raises:
            ResourceNotFoundError: No current row has that uuid.
        """
        keys = self._ods.frame(keys_sql, {}).to_series()
        by_uuid = dict(zip(stable_uuid(namespace, keys).to_list(), keys.to_list(), strict=True))
        key = by_uuid.get(str(resource_id))
        if key is None:
            raise ResourceNotFoundError(resource_id)
        return key

    def _persons_of(self, employees: pl.DataFrame, on: date) -> list[Person]:
        """Map employee rows with their current contracts to persons."""
        contracts = self._ods.frame(CONTRACTS_OF_SQL, {"employee_ids": employees["employee_id"].to_list()})
        return to_persons(employees, contracts, on)
