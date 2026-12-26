import anyio
import duckdb
import httpx
import pytest

from srdp.api import main

# Table tNN holds NN + 1 rows. The schemas differ, so a response that holds another request's result does not match.
TABLES = {"alpha": 3, "beta": 40}


def _catalog() -> duckdb.DuckDBPyConnection:
    """Stand in for the DuckLake catalog with an in-memory database attached as ``ducklake``."""
    conn = duckdb.connect()
    conn.execute("ATTACH ':memory:' AS ducklake")
    for schema, count in TABLES.items():
        conn.execute(f"CREATE SCHEMA ducklake.{schema}")
        for i in range(count):
            conn.execute(f"CREATE TABLE ducklake.{schema}.t{i:02d} AS SELECT range AS x FROM range({i + 1})")
    return conn


@pytest.fixture
def setup_calls(monkeypatch):
    """Make the API open the stand-in catalog, and record each connection it opens."""
    calls: list[duckdb.DuckDBPyConnection] = []

    def open_lake() -> duckdb.DuckDBPyConnection:
        calls.append(_catalog())
        return calls[-1]

    monkeypatch.setattr(main, "open_lake", open_lake)
    monkeypatch.setattr(main, "_conn", None)
    yield calls
    for conn in calls:
        conn.close()


def _get_all(requests: list[tuple[str, dict]]) -> list[httpx.Response]:
    """Send every request to the API at the same time, as concurrent clients do.

    FastAPI runs each sync handler on a worker thread, so the handlers run in parallel.
    """
    responses: list[httpx.Response] = [None] * len(requests)

    async def run() -> None:
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:

            async def get(i: int, path: str, params: dict) -> None:
                responses[i] = await client.get(path, params=params)

            async with anyio.create_task_group() as tg:
                for i, (path, params) in enumerate(requests):
                    tg.start_soon(get, i, path, params)

    anyio.run(run)
    return responses


def _cases() -> list[tuple[str, dict, dict]]:
    """Return requests with the response each must get: a table list, a table's info and its preview."""
    cases = []
    for schema, count in TABLES.items():
        names = [f"t{i:02d}" for i in range(count)]
        last = names[-1]
        cases += [
            (
                "/catalog/tables",
                {"schema": schema},
                {"tables": [{"schema": schema, "table": name} for name in names]},
            ),
            (
                f"/catalog/tables/{schema}/{last}",
                {},
                {"schema": schema, "table": last, "row_count": count, "columns": [{"name": "x", "type": "BIGINT"}]},
            ),
            (
                f"/catalog/tables/{schema}/{last}/preview",
                {"limit": 100},
                {"schema": schema, "table": last, "rows": [{"x": x} for x in range(count)]},
            ),
        ]
    return cases


def test_concurrent_requests_get_own_results(setup_calls):
    """300 requests at the same time for two schemas each get the response of their own request."""
    cases = _cases() * 50
    responses = _get_all([(path, params) for path, params, _ in cases])

    wrong = [
        f"{path} {params}: {response.status_code} {response.text[:200]}"
        for (path, params, expected), response in zip(cases, responses, strict=True)
        if response.status_code != httpx.codes.OK or response.json() != expected
    ]
    assert not wrong, f"{len(wrong)} of {len(cases)} responses wrong or failed, first: {wrong[0]}"


def test_one_request_at_a_time_gets_its_result(setup_calls):
    """Table list, info and preview of an existing table each return 200 and the expected result."""
    for path, params, expected in _cases():
        response = _get_all([(path, params)])[0]

        assert response.status_code == httpx.codes.OK, f"{path}: {response.status_code} {response.text[:200]}"
        assert response.json() == expected


def test_missing_table_returns_404(setup_calls):
    """Info and preview of a table that does not exist, one after the other, return the catalog's 404."""
    for path in ["/catalog/tables/alpha/nope", "/catalog/tables/alpha/nope/preview"]:
        response = _get_all([(path, {})])[0]

        assert response.status_code == httpx.codes.NOT_FOUND, path
        assert response.json() == {"detail": "Table alpha.nope not found"}


def test_cold_burst_opens_one_catalog_connection(setup_calls):
    """30 requests at the same time on an API without a connection open the catalog connection once."""
    responses = _get_all([("/catalog/schemas", {})] * 30)

    assert [response.status_code for response in responses] == [httpx.codes.OK] * 30
    assert len(setup_calls) == 1


def test_requests_share_one_catalog_connection(setup_calls):
    """Two requests one after the other open the catalog connection once."""
    first, second = (_get_all([request])[0] for request in [("/catalog/schemas", {}), ("/catalog/tables", {})])

    assert first.json()["schemas"] == ["alpha", "beta", "main"]
    assert len(second.json()["tables"]) == sum(TABLES.values())
    assert len(setup_calls) == 1


@pytest.fixture
def api_lake(setup_calls) -> duckdb.DuckDBPyConnection:
    """The API's catalog connection, with a table in the technical schema ``_lake``."""
    main.get_connection().close()
    conn = setup_calls[0]
    conn.execute("CREATE SCHEMA ducklake._lake")
    conn.execute('CREATE TABLE ducklake._lake."p__t" (i INT)')
    return conn


def test_catalog_lists_skip_technical_schema(api_lake):
    """Schema list, table lists, table info and preview never show ``_lake``."""
    schemas, tables, filtered, info, preview = _get_all(
        [
            ("/catalog/schemas", {}),
            ("/catalog/tables", {}),
            ("/catalog/tables", {"schema": "_lake"}),
            ("/catalog/tables/_lake/p__t", {}),
            ("/catalog/tables/_lake/p__t/preview", {}),
        ]
    )

    assert schemas.json()["schemas"] == ["alpha", "beta", "main"]
    assert {t["schema"] for t in tables.json()["tables"]} == set(TABLES)
    assert filtered.json() == {"tables": []}
    assert info.status_code == httpx.codes.NOT_FOUND
    assert preview.status_code == httpx.codes.NOT_FOUND


def _get_token_page() -> httpx.Response:
    """Open the token page as a signed-in user, with a Host header that the caller chose."""

    async def get() -> httpx.Response:
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://chosen-by-caller.test") as client:
            return await client.get("/token", headers={"X-Auth-Request-Access-Token": "synthetic-token"})

    return anyio.run(get)


def test_token_page_names_own_domain(monkeypatch):
    """The curl example uses the configured domain, and ignores the Host header of the request."""
    monkeypatch.setenv("SRDP_DOMAIN", "dev.example.test")
    response = _get_token_page()
    assert response.status_code == 200
    assert "https://api.dev.example.test/catalog/tables" in response.text
    assert "chosen-by-caller.test" not in response.text


@pytest.mark.parametrize("domain", [None, ""])
def test_token_page_fails_without_domain(monkeypatch, domain):
    """A missing or empty domain gives an error, and no example with a wrong address."""
    if domain is None:
        monkeypatch.delenv("SRDP_DOMAIN", raising=False)
    else:
        monkeypatch.setenv("SRDP_DOMAIN", domain)
    assert _get_token_page().status_code == 500


def test_dagster_url_comes_from_the_setting(monkeypatch):
    """The API sends its GraphQL queries to the configured address."""
    urls = []

    async def post(_client, url, **_kwargs) -> httpx.Response:
        urls.append(url)
        return httpx.Response(200, json={"data": {"assetsOrError": {"nodes": []}}}, request=httpx.Request("POST", url))

    monkeypatch.setenv("DAGSTER_GRAPHQL_URL", "http://dagster.example.test/graphql")
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    [response] = _get_all([("/dagster/assets", {})])
    assert response.json() == {"assets": []}
    assert urls == ["http://dagster.example.test/graphql"]
