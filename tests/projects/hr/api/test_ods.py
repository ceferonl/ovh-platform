# SPDX-License-Identifier: MPL-2.0
"""Tests of the ODS reader: its role, its read-only session and its connection pool."""

import threading
from concurrent.futures import ThreadPoolExecutor

import anyio
import httpx
import psycopg2
import psycopg2.errors
import pytest
from tests.projects.hr.api.conftest import FakeKeys, OdsRoles, mint, project_gold, settings

from api.auth import TokenValidator
from api.ods import POOL_SIZE, OdsReader, open_pool
from api.oeapi import build_router
from srdp.api.main import create_app
from srdp.ods.tables import connect

BURST_FACTOR = 3
WRITE_STATEMENTS = (
    "INSERT INTO hr_organisation (org_unit_id) VALUES ('x')",
    "UPDATE hr_organisation SET name = 'x'",
    "DELETE FROM hr_organisation",
    "TRUNCATE hr_organisation",
    "CREATE TABLE intruder (id int)",
)


def _gold(gold_tables) -> dict:
    return {
        "organisation": gold_tables.organisations,
        "contract": gold_tables.contracts,
        "employee": gold_tables.employees,
    }


@pytest.fixture
def reader(gold_tables, ods_roles: OdsRoles):
    """An `OdsReader` as `ods_reader` over an ODS that holds the projected seed."""
    project_gold(ods_roles.writer, _gold(gold_tables))
    pool = open_pool(ods_roles.reader)
    yield OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE))
    pool().closeall()


def test_router_reads_with_reader_role(gold_tables, ods_roles: OdsRoles, rsa_key) -> None:
    """GET /persons through OdsReader as ods_reader returns the projected employees."""
    project_gold(ods_roles.writer, _gold(gold_tables))
    pool = open_pool(ods_roles.reader)
    app = create_app(
        extra_routers=[
            build_router(
                TokenValidator(settings(), FakeKeys(rsa_key)), OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE))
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


@pytest.mark.parametrize("statement", WRITE_STATEMENTS)
def test_reader_role_cannot_write(gold_tables, ods_roles: OdsRoles, statement: str) -> None:
    """With the router's settings (ODS_PG_USER=ods_reader) a write statement fails on privileges."""
    project_gold(ods_roles.writer, _gold(gold_tables))
    conn = connect(ods_roles.reader)
    conn.autocommit = True
    try:
        with conn.cursor() as cur, pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute(statement)
    finally:
        conn.close()


def test_reader_session_is_read_only(reader: OdsReader) -> None:
    """A connection lent by OdsReader refuses a write even before the grants are checked."""
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
        reader.frame("CREATE TEMP TABLE scratch (id int)", {})


def test_reader_waits_for_a_free_connection(reader: OdsReader, ods_roles: OdsRoles) -> None:
    """3 x POOL_SIZE concurrent frame() calls all succeed and ods_reader holds at most POOL_SIZE connections."""
    query = "SELECT pg_sleep(0.05), 1 AS one"

    def burst() -> None:
        with ThreadPoolExecutor(max_workers=BURST_FACTOR * POOL_SIZE) as executor:
            frames = list(executor.map(lambda _: reader.frame(query, {}), range(BURST_FACTOR * POOL_SIZE)))
        assert all(frame["one"].to_list() == [1] for frame in frames)

    def pids() -> set[int]:
        conn = connect(ods_roles.writer)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pid FROM pg_stat_activity WHERE usename = 'ods_reader' AND datname = %s",
                    (ods_roles.reader.db,),
                )
                return {row[0] for row in cur.fetchall()}
        finally:
            conn.close()

    burst()
    first = pids()
    burst()
    assert len(first) <= POOL_SIZE
    assert pids() == first
