# SPDX-License-Identifier: MPL-2.0
"""Serve the persons and absences of the ODS over HTTP, without a login."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import FastAPI, Query
from pydantic import BaseModel, Field

from srdp.ods.reader import OdsReader

_MAX_PAGE_SIZE = 100

_PERSONS_SQL = """
SELECT employee_id, given_name, surname_prefix, surname, display_name, bsn
FROM hr_employee
ORDER BY employee_id LIMIT %(limit)s OFFSET %(offset)s
"""
_CONTRACTS_SQL = """
SELECT employee_id, contract_id, scale, salary
FROM hr_contract
WHERE employee_id = ANY(%(employee_ids)s)
ORDER BY contract_id
"""
_ABSENCES_SQL = """
SELECT absence_id, employee_id, bsn, start_date, end_date, reason
FROM hr_absence
ORDER BY absence_id LIMIT %(limit)s OFFSET %(offset)s
"""


class PageQuery(BaseModel):
    """The page to return."""

    page: int = Field(1, ge=1)
    page_size: int = Field(_MAX_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE)

    def bounds(self) -> dict[str, object]:
        """Return the query parameters that fetch the page plus one row, which shows if a next page exists."""
        return {"limit": self.page_size + 1, "offset": (self.page - 1) * self.page_size}


class Page[T](BaseModel):
    """One page of rows."""

    items: list[T]
    page: int
    has_next: bool


class Contract(BaseModel):
    """The pay of one contract."""

    contract_id: str
    scale: str | None
    salary: Decimal | None


class Person(BaseModel):
    """An employee with the current contracts."""

    employee_id: str
    given_name: str | None
    surname_prefix: str | None
    surname: str
    display_name: str
    bsn: str | None
    contracts: list[Contract]


class Absence(BaseModel):
    """One absence of an employee."""

    absence_id: str
    employee_id: str
    bsn: str
    start_date: date
    end_date: date | None
    reason: str | None


def _page_of[T](query: PageQuery, rows: list[T]) -> Page[T]:
    """Build the page from at most ``page_size + 1`` rows."""
    return Page(items=rows[: query.page_size], page=query.page, has_next=len(rows) > query.page_size)


def create_app(ods: OdsReader) -> FastAPI:
    """Build the API.

    Args:
        ods: Reader of the ODS tables.

    Returns:
        An app with ``GET /persons`` and ``GET /absences``.
    """
    app = FastAPI()

    @app.get("/persons")
    def list_persons(query: Annotated[PageQuery, Query()]) -> Page[Person]:
        """Return the employees in order of ``employee_id``."""
        rows = ods.frame(_PERSONS_SQL, query.bounds()).to_dicts()
        contracts: dict[str, list[Contract]] = {row["employee_id"]: [] for row in rows}
        for row in ods.frame(_CONTRACTS_SQL, {"employee_ids": list(contracts)}).to_dicts():
            contracts[row["employee_id"]].append(Contract.model_validate(row))
        return _page_of(query, [Person(**row, contracts=contracts[row["employee_id"]]) for row in rows])

    @app.get("/absences")
    def list_absences(query: Annotated[PageQuery, Query()]) -> Page[Absence]:
        """Return the absences in order of ``absence_id``."""
        rows = ods.frame(_ABSENCES_SQL, query.bounds()).to_dicts()
        return _page_of(query, [Absence.model_validate(row) for row in rows])

    return app
