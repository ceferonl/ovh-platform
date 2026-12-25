# SPDX-License-Identifier: MPL-2.0
"""OEAPI v6 routes for persons and organisations, read from an `OeapiSource`."""

import http
import logging
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from srdp.oeapi.auth import OeapiProblemError, TokenValidator
from srdp.oeapi.models import Organisation, Page, Person, Problem
from srdp.oeapi.source import OeapiSource, PersonQuery, ResourceNotFoundError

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
            except ResourceNotFoundError:
                return problem_response(HTTP_NOT_FOUND)
            except Exception as err:  # noqa: BLE001
                # Logs the type only: the text of a database error can hold the connection password.
                logger.error("OEAPI request failed: %s", type(err).__name__)  # noqa: TRY400
                return problem_response(HTTP_INTERNAL_ERROR)

        return handle


def reference_date() -> date:
    """Return today in UTC, the date for which a source gives its data."""
    return datetime.now(UTC).date()


def _utc(moment: datetime | None) -> datetime | None:
    """Read a timestamp without a zone as UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def build_router(validator: TokenValidator, source: OeapiSource) -> APIRouter:
    """Build the OEAPI router; every route requires a token that the validator accepts.

    Args:
        validator: Validator of the bearer token.
        source: Persons and organisations to serve.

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
        """List persons, in the order of the source."""
        limit, offset = paging.bounds()
        if affiliations is not None and affiliations not in source.affiliations:
            return paging.envelope([])
        query = PersonQuery(limit=limit, offset=offset, since=_utc(changed_since), on=on)
        return paging.envelope(source.persons(query))

    @router.get("/persons/{person_id}", response_class=OeapiResponse, response_model_exclude_none=True)
    def get_person(person_id: uuid.UUID, on: Annotated[date, Depends(reference_date)]) -> Person:
        """Return one person."""
        return source.person(person_id, on)

    @router.get("/organisations", response_class=OeapiResponse, response_model_exclude_none=True)
    def list_organisations(paging: Annotated[PageQuery, Query()]) -> Page[Organisation]:
        """List organisations, in the order of the source."""
        limit, offset = paging.bounds()
        return paging.envelope(source.organisations(limit, offset))

    @router.get("/organisations/{organisation_id}", response_class=OeapiResponse, response_model_exclude_none=True)
    def get_organisation(organisation_id: uuid.UUID) -> Organisation:
        """Return one organisation."""
        return source.organisation(organisation_id)

    return router
