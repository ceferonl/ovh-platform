# SPDX-License-Identifier: MPL-2.0
"""Tests of the generic OEAPI routes, against a source without a domain."""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime

import anyio
import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from tests.oeapi.conftest import ROLE_CLAIM, FakeKeys, mint, settings

from srdp.oeapi.auth import TokenValidator
from srdp.oeapi.models import IdentifierEntry, LanguageTypedString, OeapiModel, Organisation, Person
from srdp.oeapi.router import build_router, reference_date
from srdp.oeapi.source import PersonQuery, ResourceNotFoundError

ROLE = "edu-reader"
TODAY = date(2027, 1, 4)
PERSON_ID = "57da7f33-6a93-5ea8-9c97-a58ae830a9bd"
ORGANISATION_ID = "811677a5-559c-4cac-b1a9-83ea18732c98"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"

Get = Callable[..., httpx.Response]


class Programme(OeapiModel):
    """A programme in the synthetic profile."""

    programme_code: str


class StudyExt(OeapiModel):
    """Synthetic profile of a student."""

    study_load: float
    programmes: list[Programme]


STUDENT = Person(
    person_id=PERSON_ID,
    primary_code=IdentifierEntry(code_type="identifier", code="S1"),
    affiliations=["student"],
    ext=StudyExt(study_load=0.5, programmes=[Programme(programme_code="MATH")]),
)
SCHOOL = Organisation(
    organisation_id=ORGANISATION_ID,
    primary_code=IdentifierEntry(code_type="organisation_id", code="O1"),
    organisation_type="root",
    name=[LanguageTypedString(language="nl-NL", value="School")],
)


class FakeSource:
    """A source with one student and one organisation, which records every person read."""

    affiliations = frozenset({"student"})

    def __init__(self, error: Exception | None = None) -> None:
        """Store the error that every page read raises, if any."""
        self.queries: list[PersonQuery] = []
        self.dates: list[date] = []
        self._error = error

    def persons(self, query: PersonQuery) -> list[Person]:
        """Record the query and return the student."""
        self.queries.append(query)
        if self._error is not None:
            raise self._error
        return [STUDENT]

    def person(self, person_id: uuid.UUID, on: date) -> Person:
        """Record the date and return the student, only for its own uuid."""
        self.dates.append(on)
        if str(person_id) != PERSON_ID:
            raise ResourceNotFoundError(person_id)
        return STUDENT

    def organisations(self, limit: int, offset: int) -> list[Organisation]:
        """Return the requested part of the one organisation."""
        return [SCHOOL][offset : offset + limit]

    def organisation(self, organisation_id: uuid.UUID) -> Organisation:
        """Return the organisation, only for its own uuid."""
        if str(organisation_id) != ORGANISATION_ID:
            raise ResourceNotFoundError(organisation_id)
        return SCHOOL


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def get_from(rsa_key: rsa.RSAPrivateKey) -> Callable[[FakeSource], Get]:
    """Build a client that sends one GET to an app over the source, with a token that has the role."""

    def client(source: FakeSource) -> Get:
        app = FastAPI()
        app.include_router(build_router(TokenValidator(settings(), FakeKeys(rsa_key), ROLE), source))
        app.dependency_overrides[reference_date] = lambda: TODAY
        headers = {"Authorization": "Bearer " + mint({ROLE_CLAIM: {ROLE: {}}}, rsa_key)}

        def get(path: str, params: dict[str, str | int] | None = None) -> httpx.Response:
            async def run() -> httpx.Response:
                transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
                async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
                    return await http.get(path, params=params, headers=headers)

            return anyio.run(run)

        return get

    return client


@pytest.fixture
def get(get_from: Callable[[FakeSource], Get], source: FakeSource) -> Get:
    return get_from(source)


@pytest.mark.parametrize("path", [f"/persons/{UNKNOWN_ID}", f"/organisations/{UNKNOWN_ID}"])
def test_unknown_uuid_gives_404(get: Get, path: str) -> None:
    """A uuid that the source does not know gives a 404 problem without a detail."""
    response = get(path)
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {"type": "about:blank", "title": "Not Found", "status": 404}


def test_unknown_affiliation_gives_empty_page(get: Get, source: FakeSource) -> None:
    """An affiliation that the source does not have gives an empty page, without a read."""
    response = get("/persons", {"affiliations": "guest"})
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert source.queries == []


def test_page_size_error_comes_first(get: Get) -> None:
    """A bad page size gives 400, also with an affiliation that the source does not have."""
    assert get("/persons", {"pageSize": 7, "affiliations": "guest"}).status_code == 400


def test_query_reaches_the_source(get: Get, source: FakeSource) -> None:
    """The source gets one row more than the page, the start in UTC and the reference date."""
    params = {"pageSize": 20, "pageNumber": 3, "affiliations": "student", "changed_since": "2026-12-01T12:00:00"}
    assert get("/persons", params).status_code == 200
    since = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert source.queries == [PersonQuery(limit=21, offset=40, since=since, on=TODAY)]


def test_person_is_read_on_reference_date(get: Get, source: FakeSource) -> None:
    """The source gets the reference date for a single person."""
    assert get(f"/persons/{PERSON_ID}").status_code == 200
    assert source.dates == [TODAY]


def test_organisations_follow_the_page(get: Get) -> None:
    """The one organisation is on the first page and not on the second."""
    assert [item["organisationId"] for item in get("/organisations").json()["items"]] == [ORGANISATION_ID]
    assert get("/organisations", {"pageNumber": 2}).json()["items"] == []


def test_ext_of_source_is_in_body(get: Get) -> None:
    """Every field of the profile of the source is in the page and in the single person."""
    expected = {"studyLoad": 0.5, "programmes": [{"programmeCode": "MATH"}]}
    assert get("/persons").json()["items"][0]["ext"] == expected
    assert get(f"/persons/{PERSON_ID}").json()["ext"] == expected


def test_source_error_text_stays_hidden(
    get_from: Callable[[FakeSource], Get], caplog: pytest.LogCaptureFixture
) -> None:
    """An error of the source gives a 500 problem, and neither the body nor the log holds its text."""
    caplog.set_level(logging.DEBUG)
    response = get_from(FakeSource(RuntimeError("connection failed: password=s3cret")))("/persons")
    assert response.status_code == 500
    assert response.json() == {"type": "about:blank", "title": "Internal Server Error", "status": 500}
    assert "OEAPI request failed: RuntimeError" in caplog.messages
    assert "s3cret" not in caplog.text
