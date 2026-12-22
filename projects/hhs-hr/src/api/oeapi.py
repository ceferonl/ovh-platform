# SPDX-License-Identifier: MPL-2.0
"""OEAPI v6 routes for persons and organisations, read from the HR gold layer."""

import http
import logging
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import duckdb
import polars as pl
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from api.auth import OeapiProblemError, TokenValidator
from api.mapping import to_organisations, to_persons
from api.models import Organisation, Page, Person, Problem
from etl.rules import EMPLOYEE_ROLE, ORGANISATION_ID_NAMESPACE, PERSON_ID_NAMESPACE, stable_uuid
from srdp.api.main import get_connection

logger = logging.getLogger(__name__)

OEAPI_MEDIA_TYPE = "application/vnd.oeapi+json"
PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE = "about:blank"
PAGE_SIZES = frozenset({10, 20, 50, 100, 250})
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_NUMBER = 2**31 - 1
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_INTERNAL_ERROR = 500

EMPLOYEE_PAGE_SQL = """
SELECT employee_id, given_name, surname_prefix, surname, display_name
FROM ducklake.gold.hr_employee
WHERE is_current AND (CAST(? AS TIMESTAMPTZ) IS NULL OR modified_at >= ?)
ORDER BY employee_id LIMIT ? OFFSET ?
"""
EMPLOYEE_BY_KEY_SQL = """
SELECT employee_id, given_name, surname_prefix, surname, display_name
FROM ducklake.gold.hr_employee
WHERE is_current AND employee_id = ?
"""
EMPLOYEE_KEYS_SQL = "SELECT employee_id FROM ducklake.gold.hr_employee WHERE is_current"
CONTRACTS_OF_SQL = """
SELECT employee_id, fte, cost_centre_code, contract_type, start_date, end_date
FROM ducklake.gold.hr_contract
WHERE is_current AND list_contains(?, employee_id)
ORDER BY contract_id
"""
ORGANISATION_PAGE_SQL = """
SELECT org_unit_id, name, parent_org_unit_id, org_unit_type, cost_centre_code
FROM ducklake.gold.hr_organisation
WHERE is_current
ORDER BY org_unit_id LIMIT ? OFFSET ?
"""
ORGANISATION_BY_KEY_SQL = """
SELECT org_unit_id, name, parent_org_unit_id, org_unit_type, cost_centre_code
FROM ducklake.gold.hr_organisation
WHERE is_current AND org_unit_id = ?
"""
ORGANISATION_KEYS_SQL = "SELECT org_unit_id FROM ducklake.gold.hr_organisation WHERE is_current"

type Affiliation = Literal["student", "employee", "guest"]


class PageQuery(BaseModel):
    """Paging query parameters (`parameters/pageSize.yaml`, `parameters/pageNumber.yaml`)."""

    page_size: int = Field(DEFAULT_PAGE_SIZE, alias="pageSize")
    page_number: int = Field(1, ge=1, le=MAX_PAGE_NUMBER, alias="pageNumber")

    def bounds(self) -> tuple[int, int]:
        """Return the LIMIT and OFFSET that fetch the page plus one row to detect a next page.

        Raises:
            OeapiProblemError: 400 when `page_size` is not an OEAPI page size.
        """
        if self.page_size not in PAGE_SIZES:
            raise OeapiProblemError(HTTP_BAD_REQUEST, "Bad Request")
        return self.page_size + 1, (self.page_number - 1) * self.page_size

    def envelope[T](self, items: list[T]) -> Page[T]:
        """Build the page envelope from at most `page_size + 1` items."""
        return Page[T](
            page_size=self.page_size,
            page_number=self.page_number,
            has_previous_page=self.page_number > 1,
            has_next_page=len(items) > self.page_size,
            items=items[: self.page_size],
        )


class OeapiResponse(JSONResponse):
    """JSON response with the OEAPI media type."""

    media_type = OEAPI_MEDIA_TYPE


class ProblemResponse(JSONResponse):
    """JSON response with the problem media type."""

    media_type = PROBLEM_MEDIA_TYPE


def problem_response(status: int, headers: dict[str, str] | None = None) -> ProblemResponse:
    """Build an RFC 7807 problem response without a detail.

    Args:
        status: HTTP status code.
        headers: Extra response headers, such as `WWW-Authenticate`.

    Returns:
        A response with `type`, `title` and `status`.
    """
    problem = Problem(type=PROBLEM_TYPE, title=http.HTTPStatus(status).phrase, status=status)
    return ProblemResponse(problem.model_dump(mode="json", exclude_none=True), status_code=status, headers=headers)


class OeapiRoute(APIRoute):
    """Route that turns every error into an `application/problem+json` response."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[object, object, Response]]:
        """Wrap the FastAPI handler so that no error leaves the route as FastAPI's default body.

        Returns:
            The wrapped request handler.
        """
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except OeapiProblemError as err:
                return problem_response(err.status, err.headers)
            except RequestValidationError:
                return problem_response(HTTP_BAD_REQUEST)
            except Exception as err:  # noqa: BLE001
                # Logs the type only: the text of a catalog error holds the catalog password.
                logger.error("OEAPI request failed: %s", type(err).__name__)  # noqa: TRY400
                return problem_response(HTTP_INTERNAL_ERROR)

        return handle


def reference_date() -> date:
    """Return today in UTC, the date on which a contract counts as active."""
    return datetime.now(UTC).date()


def _key_for(cur: duckdb.DuckDBPyConnection, keys_sql: str, namespace: uuid.UUID, resource_id: uuid.UUID) -> str:
    """Find the business key whose stable uuid is `resource_id`.

    Raises:
        OeapiProblemError: 404 when no current row has that uuid.
    """
    keys = cur.sql(keys_sql).pl().to_series()
    by_uuid = dict(zip(stable_uuid(namespace, keys).to_list(), keys.to_list(), strict=True))
    key = by_uuid.get(str(resource_id))
    if key is None:
        raise OeapiProblemError(HTTP_NOT_FOUND, "Not Found")
    return key


def _persons_of(cur: duckdb.DuckDBPyConnection, employees: pl.DataFrame, on: date) -> list[Person]:
    """Map employee rows with their current contracts to persons."""
    contracts = cur.sql(CONTRACTS_OF_SQL, params=[employees["employee_id"].to_list()]).pl()
    return to_persons(employees, contracts, on)


def _utc(moment: datetime | None) -> datetime | None:
    """Read a timestamp without a zone as UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def build_router(validator: TokenValidator) -> APIRouter:
    """Build the OEAPI router; every route requires a token with the HR role.

    Args:
        validator: Validator of the bearer token.

    Returns:
        A router with `GET /persons`, `/persons/{person_id}`, `/organisations`
        and `/organisations/{organisation_id}`.
    """

    def authorize(request: Request) -> None:
        validator.authorize(request.headers.get("authorization"))

    router = APIRouter(route_class=OeapiRoute, dependencies=[Depends(authorize)], tags=["oeapi"])

    @router.get("/persons", response_class=OeapiResponse, response_model_exclude_none=True)
    def list_persons(
        paging: Annotated[PageQuery, Query()],
        on: Annotated[date, Depends(reference_date)],
        affiliations: Affiliation | None = None,
        changed_since: datetime | None = None,
    ) -> Page[Person]:
        """List employees as persons, ordered by employee number."""
        limit, offset = paging.bounds()
        if affiliations not in {None, EMPLOYEE_ROLE}:
            return paging.envelope([])
        since = _utc(changed_since)
        with get_connection() as cur:
            employees = cur.sql(EMPLOYEE_PAGE_SQL, params=[since, since, limit, offset]).pl()
            persons = _persons_of(cur, employees, on)
        return paging.envelope(persons)

    @router.get("/persons/{person_id}", response_class=OeapiResponse, response_model_exclude_none=True)
    def get_person(person_id: uuid.UUID, on: Annotated[date, Depends(reference_date)]) -> Person:
        """Return one employee as a person."""
        with get_connection() as cur:
            employee_id = _key_for(cur, EMPLOYEE_KEYS_SQL, PERSON_ID_NAMESPACE, person_id)
            employees = cur.sql(EMPLOYEE_BY_KEY_SQL, params=[employee_id]).pl()
            persons = _persons_of(cur, employees, on)
        return persons[0]

    @router.get("/organisations", response_class=OeapiResponse, response_model_exclude_none=True)
    def list_organisations(paging: Annotated[PageQuery, Query()]) -> Page[Organisation]:
        """List organisation units as organisations, ordered by unit code."""
        limit, offset = paging.bounds()
        with get_connection() as cur:
            organisations = cur.sql(ORGANISATION_PAGE_SQL, params=[limit, offset]).pl()
        return paging.envelope(to_organisations(organisations))

    @router.get("/organisations/{organisation_id}", response_class=OeapiResponse, response_model_exclude_none=True)
    def get_organisation(organisation_id: uuid.UUID) -> Organisation:
        """Return one organisation unit as an organisation."""
        with get_connection() as cur:
            org_unit_id = _key_for(cur, ORGANISATION_KEYS_SQL, ORGANISATION_ID_NAMESPACE, organisation_id)
            organisations = cur.sql(ORGANISATION_BY_KEY_SQL, params=[org_unit_id]).pl()
        return to_organisations(organisations)[0]

    return router
