# SPDX-License-Identifier: MPL-2.0
"""Test of the OEAPI routes over the ODS, read as `ods_reader`."""

import threading

import anyio
import httpx
from tests.ods.conftest import OdsRoles
from tests.oeapi.conftest import FakeKeys, mint, settings
from tests.projects.hr.api.conftest import project_gold

from srdp.api.main import create_app
from srdp.ods.reader import POOL_SIZE, OdsReader, open_pool
from srdp.oeapi.auth import TokenValidator
from srdp.oeapi.router import build_router


def _gold(gold_tables) -> dict:
    return {
        "organisation": gold_tables.organisations,
        "contract": gold_tables.contracts,
        "employee": gold_tables.employees,
    }


def test_router_reads_with_reader_role(gold_tables, ods_roles: OdsRoles, rsa_key) -> None:
    """GET /persons through OdsReader as ods_reader returns the projected employees."""
    project_gold(ods_roles.writer, _gold(gold_tables))
    pool = open_pool(ods_roles.reader)
    app = create_app(
        extra_routers=[
            build_router(
                TokenValidator(settings(), FakeKeys(rsa_key), "hr-reader"),
                OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE)),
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
