# SPDX-License-Identifier: MPL-2.0
"""Tests of the OEAPI routes over the HR source: v6 contract, paging, filters and problem responses."""

import logging
import math
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime

import anyio
import duckdb
import httpx
import jwt
import polars as pl
import psycopg2
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from pydantic import SecretStr
from tests.ods.conftest import OdsRoles
from tests.oeapi.conftest import ROLE_CLAIM, FakeKeys, mint, settings
from tests.projects.hr.hr_model.conftest import project_gold

import srdp.ods.reader as ods_module
from hr_model.oeapi_source import HrOeapiSource
from hr_model.rules import ORGANISATION_ID_NAMESPACE, PERSON_ID_NAMESPACE
from seed.generate import REFERENCE_DATE
from srdp.api import main
from srdp.api.main import create_app
from srdp.ods.reader import POOL_SIZE, OdsReader, open_pool
from srdp.ods.tables import OdsSettings
from srdp.oeapi.auth import TokenValidator
from srdp.oeapi.identifiers import stable_uuid
from srdp.oeapi.router import build_router, reference_date

COLLECTION_SCHEMA = "/get/responses/200/content/application~1vnd.oeapi+json/schema"
LATEST_CHANGE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
CHANGED_EMPLOYEE_INDEX = 5
REQUIRED_ROLE = "hr-reader"
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"

Get = Callable[..., httpx.Response]


def _sorted_current(frame: pl.DataFrame, key: str) -> pl.DataFrame:
    return frame.filter(pl.col("is_current")).sort(key)


@pytest.fixture
def ods(gold_tables, ods_roles: OdsRoles, monkeypatch) -> OdsSettings:
    """Gold tables projected into the test ODS, which the API reads as `ods_reader`.

    One employee alone has the latest `modified_at`. A non-current older version of
    another employee is added, which the projection drops. The session zone is
    Europe/Amsterdam, so a naive `changed_since` has to count as UTC.
    """
    employees = _sorted_current(gold_tables.employees, "employee_id")
    changed_id = employees["employee_id"][CHANGED_EMPLOYEE_INDEX]
    employees = employees.with_columns(
        pl.when(pl.col("employee_id") == changed_id)
        .then(pl.lit(LATEST_CHANGE))
        .otherwise(pl.col("modified_at"))
        .alias("modified_at")
    )
    old_version = employees.head(1).with_columns(
        pl.lit("Oud").alias("given_name"), pl.lit(value=False).alias("is_current")
    )
    project_gold(
        ods_roles.writer,
        {
            "employee": pl.concat([employees, old_version]),
            "contract": gold_tables.contracts,
            "organisation": gold_tables.organisations,
        },
    )
    monkeypatch.setenv("PGTZ", "Europe/Amsterdam")
    return ods_roles.reader


def source_of(settings: OdsSettings) -> HrOeapiSource:
    """An `HrOeapiSource` over a lazily built pool for the settings."""
    return HrOeapiSource(OdsReader(open_pool(settings), threading.BoundedSemaphore(POOL_SIZE)))


@pytest.fixture
def app(rsa_key: rsa.RSAPrivateKey, ods: OdsSettings) -> Iterator[FastAPI]:
    """Core app with the OEAPI router, a fake key source and the seed reference date."""
    pool = open_pool(ods)
    source = HrOeapiSource(OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE)))
    app = create_app(extra_routers=[build_router(TokenValidator(settings(), FakeKeys(rsa_key), REQUIRED_ROLE), source)])
    app.dependency_overrides[reference_date] = lambda: REFERENCE_DATE
    yield app
    pool().closeall()


@pytest.fixture
def core_catalog(monkeypatch) -> Iterator[duckdb.DuckDBPyConnection]:
    """An empty in-memory `ducklake` catalog for the core routes of the app."""
    conn = duckdb.connect()
    conn.execute("ATTACH ':memory:' AS ducklake")
    monkeypatch.setattr(main, "open_lake", lambda: conn)
    monkeypatch.setattr(main, "_conn", None)
    yield conn
    conn.close()


@pytest.fixture
def client(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> Get:
    """Send one GET to the app, by default with a token that has the role."""
    role_token = "Bearer " + mint(None, rsa_key)

    def get(path: str, params: dict[str, str | int] | None = None, authorization: str | None = role_token):
        headers = {} if authorization is None else {"Authorization": authorization}

        async def run() -> httpx.Response:
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
                return await http.get(path, params=params, headers=headers)

        return anyio.run(run)

    return get


def _assert_problem(response: httpx.Response, status: int, oeapi_schema) -> None:
    assert response.status_code == status
    assert response.headers["content-type"].startswith("application/problem+json")
    oeapi_schema("schemas/Problem.yaml", "").validate(response.json())
    assert response.json()["status"] == status


def test_persons_page_validates_v6(client: Get, oeapi_schema):
    """GET /persons with the role gives a v6 page of ten persons."""
    response = client("/persons", {"affiliations": "employee"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.oeapi+json")
    body = response.json()
    oeapi_schema("paths/PersonCollection.yaml", COLLECTION_SCHEMA).validate(body)
    assert len(body["items"]) == 10


def test_person_response_has_ceda_hr(client: Get) -> None:
    """The HTTP body holds the fte of the x-ceda-hr profile, which UC3 reads."""
    items = client("/persons").json()["items"]
    assert items
    assert all(isinstance(item["ext"]["x-ceda-hr"]["fte"], float) for item in items)


def test_person_by_id_validates_v6(client: Get, oeapi_schema):
    """GET /persons/{id} of a listed person gives that person in v6 form."""
    listed = client("/persons").json()["items"][0]
    response = client(f"/persons/{listed['personId']}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.oeapi+json")
    oeapi_schema("paths/PersonInstance.yaml", COLLECTION_SCHEMA).validate(response.json())
    assert response.json() == listed


def test_organisations_validate_v6(client: Get, oeapi_schema):
    """GET /organisations gives a v6 page of ten organisations."""
    response = client("/organisations")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.oeapi+json")
    body = response.json()
    oeapi_schema("paths/OrganisationCollection.yaml", COLLECTION_SCHEMA).validate(body)
    assert len(body["items"]) == 10


def test_organisation_by_id_validates_v6(client: Get, oeapi_schema):
    """GET /organisations/{id} of a listed organisation gives it in v6 form."""
    listed = client("/organisations").json()["items"][0]
    response = client(f"/organisations/{listed['organisationId']}")
    assert response.status_code == 200
    oeapi_schema("paths/OrganisationInstance.yaml", COLLECTION_SCHEMA).validate(response.json())
    assert response.json() == listed


def test_broken_person_fails_the_schema(client: Get, oeapi_schema):
    """A served person without primaryCode fails the v6 Person schema."""
    validator = oeapi_schema("paths/PersonInstance.yaml", COLLECTION_SCHEMA)
    person = client("/persons").json()["items"][0]
    assert validator.is_valid(person) is True
    del person["primaryCode"]
    assert validator.is_valid(person) is False


def test_old_versions_are_skipped(client: Get, gold_tables):
    """Only current employee rows become persons, once each."""
    items = client("/persons", {"pageSize": 250}).json()["items"]
    current = _sorted_current(gold_tables.employees, "employee_id")
    assert [item["primaryCode"]["code"] for item in items] == current["employee_id"].to_list()
    assert "Oud" not in {item.get("givenName") for item in items}


def test_last_page_has_no_next(client: Get, gold_tables):
    """The last full page has items, a previous page and no next page."""
    count = _sorted_current(gold_tables.employees, "employee_id").height
    body = client("/persons", {"pageNumber": math.ceil(count / 10)}).json()
    assert len(body["items"]) == count - (math.ceil(count / 10) - 1) * 10
    assert body["hasNextPage"] is False
    assert body["hasPreviousPage"] is True


def test_first_page_has_next(client: Get):
    """The first page has a next page and no previous page."""
    body = client("/persons").json()
    assert body["hasNextPage"] is True
    assert body["hasPreviousPage"] is False


def test_page_past_end_is_empty(client: Get, gold_tables):
    """A page past the end gives 200 with no items."""
    count = _sorted_current(gold_tables.employees, "employee_id").height
    response = client("/persons", {"pageNumber": math.ceil(count / 10) + 1})
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["hasNextPage"] is False
    assert body["hasPreviousPage"] is True


def test_invalid_page_size_is_400(client: Get, oeapi_schema):
    """PageSize 7 is outside the OEAPI page sizes and gives 400."""
    _assert_problem(client("/persons", {"pageSize": 7}), 400, oeapi_schema)


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/persons", {"pageNumber": 0}),
        ("/persons", {"pageNumber": 2147483648}),
        ("/organisations", {"pageNumber": 2**63}),
        ("/persons", {"affiliations": "alien"}),
        ("/persons", {"changed_since": "yesterday"}),
        ("/organisations", {"pageSize": "ten"}),
        ("/persons/not-a-uuid", None),
    ],
)
def test_invalid_query_is_400(client: Get, oeapi_schema, path, params):
    """A bad query or path parameter gives a 400 problem, never 422."""
    _assert_problem(client(path, params), 400, oeapi_schema)


def test_valid_page_size_is_used(client: Get, gold_tables):
    """PageSize 20 is echoed and fills the page."""
    body = client("/persons", {"pageSize": 20}).json()
    count = _sorted_current(gold_tables.employees, "employee_id").height
    assert body["pageSize"] == 20
    assert len(body["items"]) == min(20, count)


@pytest.mark.parametrize("affiliation", ["student", "guest"])
def test_other_affiliation_is_empty(client: Get, affiliation):
    """A valid affiliation other than employee gives no items."""
    response = client("/persons", {"affiliations": affiliation})
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_changed_since_is_inclusive(client: Get, gold_tables):
    """changed_since equal to the latest modified_at gives that one person."""
    changed_id = _sorted_current(gold_tables.employees, "employee_id")["employee_id"][CHANGED_EMPLOYEE_INDEX]
    items = client("/persons", {"changed_since": "2026-12-01T12:00:00Z"}).json()["items"]
    assert [item["primaryCode"]["code"] for item in items] == [changed_id]


def test_naive_changed_since_is_utc(client: Get):
    """changed_since without a zone counts as UTC, also in another session zone."""
    items = client("/persons", {"changed_since": "2026-12-01T12:00:01"}).json()["items"]
    assert items == []


def test_unknown_person_is_404(client: Get, oeapi_schema):
    """An unknown person uuid gives a 404 problem."""
    _assert_problem(client(f"/persons/{UNKNOWN_ID}"), 404, oeapi_schema)


def test_unknown_organisation_is_404(client: Get, oeapi_schema):
    """An unknown organisation uuid gives a 404 problem."""
    _assert_problem(client(f"/organisations/{UNKNOWN_ID}"), 404, oeapi_schema)


class VanishingReader(OdsReader):
    """An `OdsReader` whose by-key reads give no rows, as after a delete between two reads."""

    def frame(self, query: str, params: Mapping[str, object]) -> pl.DataFrame:
        """Run the query, and return its frame without rows when it reads by key."""
        result = super().frame(query, params)
        return result.clear() if "= %(key)s" in query else result


@pytest.fixture
def app_with_vanishing(rsa_key: rsa.RSAPrivateKey, ods: OdsSettings) -> Iterator[FastAPI]:
    """App whose by-key reads find no row, after the key lookup found one."""
    pool = open_pool(ods)
    source = HrOeapiSource(VanishingReader(pool, threading.BoundedSemaphore(POOL_SIZE)))
    app = create_app(extra_routers=[build_router(TokenValidator(settings(), FakeKeys(rsa_key), REQUIRED_ROLE), source)])
    app.dependency_overrides[reference_date] = lambda: REFERENCE_DATE
    yield app
    pool().closeall()


def _get_with(app: FastAPI, rsa_key: rsa.RSAPrivateKey, path: str) -> httpx.Response:
    token = "Bearer " + mint(None, rsa_key)

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get(path, headers={"Authorization": token})

    return anyio.run(run)


def test_person_gone_between_reads_is_404(app_with_vanishing, rsa_key, oeapi_schema):
    """A person row removed after the key lookup gives a 404 problem."""
    person_id = stable_uuid(PERSON_ID_NAMESPACE, pl.Series(["100050"]))[0]
    _assert_problem(_get_with(app_with_vanishing, rsa_key, f"/persons/{person_id}"), 404, oeapi_schema)


def test_unit_gone_between_reads_is_404(app_with_vanishing, rsa_key, oeapi_schema, gold_tables):
    """An organisation row removed after the key lookup gives a 404 problem."""
    unit = gold_tables.organisations.filter(pl.col("is_current"))["org_unit_id"][0]
    unit_id = stable_uuid(ORGANISATION_ID_NAMESPACE, pl.Series([unit]))[0]
    _assert_problem(_get_with(app_with_vanishing, rsa_key, f"/organisations/{unit_id}"), 404, oeapi_schema)


def _project_employees(ods_roles: OdsRoles, gold_tables, employees: pl.DataFrame) -> None:
    project_gold(
        ods_roles.writer,
        {
            "employee": employees,
            "contract": gold_tables.contracts,
            "organisation": gold_tables.organisations,
        },
    )


def test_updated_person_shows_new_name(client: Get, gold_tables, ods_roles: OdsRoles):
    """A projected Gold row with a new surname is served by GET /persons/{id}."""
    employees = gold_tables.employees.with_columns(
        pl.when(pl.col("employee_id") == "100050").then(pl.lit("Verbeek")).otherwise(pl.col("surname")).alias("surname")
    )
    _project_employees(ods_roles, gold_tables, employees)
    person_id = stable_uuid(PERSON_ID_NAMESPACE, pl.Series(["100050"]))[0]
    response = client(f"/persons/{person_id}")
    assert response.status_code == 200
    assert response.json()["surname"] == "Verbeek"


def test_deleted_person_is_404(client: Get, gold_tables, ods_roles: OdsRoles, oeapi_schema):
    """A person without a current Gold row gives a 404 problem."""
    employees = gold_tables.employees.with_columns(
        pl.when(pl.col("employee_id") == "100050")
        .then(pl.lit(value=False))
        .otherwise(pl.col("is_current"))
        .alias("is_current")
    )
    _project_employees(ods_roles, gold_tables, employees)
    person_id = stable_uuid(PERSON_ID_NAMESPACE, pl.Series(["100050"]))[0]
    _assert_problem(client(f"/persons/{person_id}"), 404, oeapi_schema)


def test_no_token_is_401_problem(client: Get, oeapi_schema):
    """No token gives a 401 problem with a Bearer challenge."""
    response = client("/persons", authorization=None)
    _assert_problem(response, 401, oeapi_schema)
    assert response.headers["www-authenticate"] == "Bearer"


def test_no_role_is_403_problem(client: Get, oeapi_schema, rsa_key: rsa.RSAPrivateKey):
    """A valid token without hr-reader gives a 403 problem."""
    token = mint({ROLE_CLAIM: {"other": {}}}, rsa_key)
    _assert_problem(client("/organisations", authorization="Bearer " + token), 403, oeapi_schema)


def test_ods_error_is_a_problem(oeapi_schema, rsa_key, caplog, monkeypatch):
    """A database error that carries the password gives a 500 problem, and neither body nor log holds it."""

    def failing_pool(*args: object, **kwargs: object) -> None:
        del args, kwargs
        message = "connection failed: host=db user=ods_reader password=s3cret dbname=ods"
        raise psycopg2.OperationalError(message)

    monkeypatch.setattr(ods_module, "ThreadedConnectionPool", failing_pool)
    unreachable = OdsSettings(host="127.0.0.1", port=1, user="ods_reader", password=SecretStr("s3cret"))
    app = create_app(
        extra_routers=[
            build_router(TokenValidator(settings(), FakeKeys(rsa_key), REQUIRED_ROLE), source_of(unreachable))
        ]
    )
    token = "Bearer " + mint(None, rsa_key)

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get("/persons", headers={"Authorization": token})

    caplog.set_level(logging.DEBUG)
    response = anyio.run(run)
    _assert_problem(response, 500, oeapi_schema)
    assert "detail" not in response.json()
    assert "s3cret" not in response.text
    assert caplog.records
    for record in caplog.records:
        assert "s3cret" not in record.getMessage()
        assert "s3cret" not in (record.exc_text or "")
        assert record.exc_info is None


def test_reader_session_zone_is_amsterdam(ods: OdsSettings):
    """The reader's session runs in Europe/Amsterdam, so the naive changed_since test uses a non-UTC session."""
    pool = open_pool(ods)
    try:
        zone = OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE)).frame("SHOW TimeZone", {})
    finally:
        pool().closeall()
    assert zone["TimeZone"].to_list() == ["Europe/Amsterdam"]


def test_core_routes_keep_their_errors(client: Get, core_catalog):
    """A core catalog route still gives the FastAPI error body."""
    response = client("/catalog/tables/nope/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"detail": "Table nope.nope not found"}


def test_unreachable_keys_give_503_problem(ods, oeapi_schema):
    """A key source that cannot connect gives a 503 problem."""
    keys = FakeKeys(error=jwt.PyJWKClientConnectionError("down"))
    app = create_app(extra_routers=[build_router(TokenValidator(settings(), keys, REQUIRED_ROLE), source_of(ods))])

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get("/persons", headers={"Authorization": "Bearer abc"})

    _assert_problem(anyio.run(run), 503, oeapi_schema)


def test_router_reads_with_reader_role(gold_tables, ods_roles: OdsRoles, rsa_key) -> None:
    """GET /persons through OdsReader as ods_reader returns the projected employees."""
    _project_employees(ods_roles, gold_tables, gold_tables.employees)
    pool = open_pool(ods_roles.reader)
    app = create_app(
        extra_routers=[
            build_router(
                TokenValidator(settings(), FakeKeys(rsa_key), REQUIRED_ROLE),
                HrOeapiSource(OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE))),
            )
        ]
    )
    token = "Bearer " + mint(None, rsa_key)

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get("/persons", params={"pageSize": 250}, headers={"Authorization": token})

    try:
        response = anyio.run(run)
    finally:
        pool().closeall()
    assert response.status_code == 200
    codes = {item["primaryCode"]["code"] for item in response.json()["items"]}
    assert codes == set(gold_tables.employees.filter("is_current")["employee_id"])
