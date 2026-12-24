# SPDX-License-Identifier: MPL-2.0
"""Login and table actions of DuckDB and PyIceberg for the Lakekeeper authorization spike (#389)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import duckdb
import lk_catalog
import lk_results
import lk_zitadel

if TYPE_CHECKING:
    # The repo environment has no PyIceberg; only the runner container installs it.
    from pyiceberg.catalog.rest import RestCatalog  # ty: ignore[import-not-found]

CATALOG_API = f"{lk_catalog.LAKEKEEPER_URL}/catalog"
TOKEN_URL = f"{lk_zitadel.ZITADEL_URL}/oauth/v2/token"
PERSONS = "spike.persons"
SALARIES = "spike.salaries"
DUCKDB_LOGIN = "secret with CLIENT_ID, CLIENT_SECRET, OAUTH2_SERVER_URI and OAUTH2_SCOPE"
PYICEBERG_LOGIN = "credential with oauth2-server-uri and scope"


class LoginError(RuntimeError):
    """No login form of an engine works."""


@dataclass(frozen=True)
class Login:
    """What an engine needs to log in and to reach the storage.

    Attributes:
        account: The account of Zitadel.
        scope: The scope of its tokens.
        s3: The own S3 key, because Lakekeeper gives no storage access.
    """

    account: lk_zitadel.Account
    scope: str
    s3: lk_catalog.S3Keys = field(repr=False)


def first_form[C](forms: tuple[tuple[str, Callable[[], C]], ...]) -> tuple[C, str]:
    """Try login forms in order.

    Args:
        forms: The name of each form and the function that logs in with it.

    Returns:
        The result of the first form that works, and its name with the errors of the earlier forms.

    Raises:
        LoginError: No form works.
    """
    errors: list[str] = []
    for name, connect in forms:
        try:
            found = connect()
        except Exception as err:  # noqa: BLE001 - each engine has its own error types, and every error is recorded
            errors.append(f"{name} failed: {type(err).__name__}: {err}")
        else:
            return found, ", after ".join((name, *errors))
    raise LoginError("; ".join(errors))


def login_outcome(form: str) -> lk_results.Outcome:
    """Return ``works`` when the text of a login names the first form, and otherwise that a workaround was needed."""
    return "works" if form in {DUCKDB_LOGIN, PYICEBERG_LOGIN} else "works-with-workaround"


def _duckdb_attach(login: Login, secret: str, values: list[str]) -> duckdb.DuckDBPyConnection:
    """Return a new DuckDB connection with the warehouse attached as ``lk``."""
    con = duckdb.connect()
    con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs;")
    con.execute(f"CREATE SECRET lakekeeper_login (TYPE iceberg, {secret})", values)
    con.execute(
        "CREATE SECRET own_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'path', USE_SSL false, SCOPE ?)",
        [
            login.s3.access_key_id,
            login.s3.secret_access_key,
            lk_catalog.S3_REGION,
            lk_catalog.S3_ENDPOINT.removeprefix("http://"),
            f"s3://{lk_catalog.BUCKET}/",
        ],
    )
    con.execute(
        f"ATTACH '{lk_catalog.WAREHOUSE}' AS lk (TYPE iceberg, ENDPOINT '{CATALOG_API}', "
        "SECRET lakekeeper_login, ACCESS_DELEGATION_MODE 'none')"
    )
    return con


def duckdb_connect(login: Login) -> tuple[duckdb.DuckDBPyConnection, str]:
    """Attach Lakekeeper in a new DuckDB connection.

    Args:
        login: The account and the S3 key.

    Returns:
        The connection, and the login form that worked with the errors of the earlier forms.

    Raises:
        LoginError: No login form works.
    """
    account = login.account
    return first_form(
        (
            (
                DUCKDB_LOGIN,
                lambda: _duckdb_attach(
                    login,
                    "CLIENT_ID ?, CLIENT_SECRET ?, OAUTH2_SERVER_URI ?, OAUTH2_SCOPE ?",
                    [account.client_id, account.client_secret, TOKEN_URL, login.scope],
                ),
            ),
            (
                "secret with an own TOKEN",
                lambda: _duckdb_attach(login, "TOKEN ?", [lk_zitadel.access_token(account, login.scope)]),
            ),
        )
    )


def _rest_catalog(login: Login, auth: dict[str, object]) -> "RestCatalog":
    """Return a PyIceberg catalog on the warehouse that uses the own S3 key."""
    from pyiceberg.catalog.rest import RestCatalog  # noqa: PLC0415  # ty: ignore[import-not-found]

    properties: dict[str, object] = {
        "uri": CATALOG_API,
        "warehouse": lk_catalog.WAREHOUSE,
        "py-io-impl": "pyiceberg.io.pyarrow.PyArrowFileIO",
        "s3.endpoint": lk_catalog.S3_ENDPOINT,
        "s3.region": lk_catalog.S3_REGION,
        "s3.access-key-id": login.s3.access_key_id,
        "s3.secret-access-key": login.s3.secret_access_key,
        "s3.force-virtual-addressing": "false",
        "header.X-Iceberg-Access-Delegation": "",
    }
    return RestCatalog("lakekeeper", **properties, **auth)


def pyiceberg_catalog(login: Login) -> tuple["RestCatalog", str]:
    """Open Lakekeeper in PyIceberg.

    Args:
        login: The account and the S3 key.

    Returns:
        The catalog, and the login form that worked with the errors of the earlier forms.

    Raises:
        LoginError: No login form works.
    """
    account = login.account
    oauth2: dict[str, object] = {
        "client_id": account.client_id,
        "client_secret": account.client_secret,
        "token_url": TOKEN_URL,
        "scope": login.scope,
    }
    return first_form(
        (
            (
                PYICEBERG_LOGIN,
                lambda: _rest_catalog(
                    login,
                    {
                        "credential": f"{account.client_id}:{account.client_secret}",
                        "oauth2-server-uri": TOKEN_URL,
                        "scope": login.scope,
                    },
                ),
            ),
            (
                "auth of type oauth2 with HTTP Basic",
                lambda: _rest_catalog(login, {"auth": {"type": "oauth2", "oauth2": oauth2}}),
            ),
            ("own token", lambda: _rest_catalog(login, {"token": lk_zitadel.access_token(account, login.scope)})),
        )
    )


def duckdb_versions(con: duckdb.DuckDBPyConnection) -> str:
    """Return the version of DuckDB and of its extensions, which come from the network without a pin."""
    loaded = con.execute(
        "SELECT extension_name, extension_version FROM duckdb_extensions() WHERE extension_name IN ('iceberg', 'httpfs')"
    ).fetchall()
    return f"duckdb {duckdb.__version__}, extensions {dict(loaded)}"


def duckdb_state(login: Login) -> tuple[tuple[int, int], str]:
    """Read the row count and the sum of ``scale`` of persons in a new DuckDB connection.

    Args:
        login: The account and the S3 key.

    Returns:
        The count and the sum, and the login form.

    Raises:
        LoginError: No login form works.
        duckdb.Error: The read fails.
    """
    con, form = duckdb_connect(login)
    ((count, total),) = con.execute(f"SELECT count(*), sum(scale) FROM lk.{PERSONS}").fetchall()  # noqa: S608 - fixed name
    return (int(count), int(total or 0)), form


def pyiceberg_state(login: Login) -> tuple[tuple[int, int], str]:
    """Read the row count and the sum of ``scale`` of persons with a new PyIceberg catalog.

    Args:
        login: The account and the S3 key.

    Returns:
        The count and the sum, and the login form.

    Raises:
        LoginError: No login form works.
    """
    catalog, form = pyiceberg_catalog(login)
    rows = catalog.load_table(PERSONS).scan().to_arrow()
    return (rows.num_rows, sum(value or 0 for value in rows.column("scale").to_pylist())), form


def try_duckdb(login: Login, sql: str) -> tuple[bool, str]:
    """Run one statement in a new DuckDB connection.

    Args:
        login: The account and the S3 key.
        sql: The statement.

    Returns:
        Whether DuckDB failed, and its error or its rows.

    Raises:
        LoginError: No login form works, so the statement did not run.
    """
    con, _ = duckdb_connect(login)
    try:
        rows = con.execute(sql).fetchall()
    except duckdb.Error as err:
        return True, f"{type(err).__name__}: {err}"
    return False, f"got through, rows {rows}"


def read_table(catalog: "RestCatalog", table: str) -> str:
    """Read a table with PyIceberg and return its row count as text."""
    return f"{catalog.load_table(table).scan().to_arrow().num_rows} rows"


def append_person(catalog: "RestCatalog", table: str) -> str:
    """Append one row to persons with PyIceberg."""
    import pyarrow as pa  # noqa: PLC0415 - heavy import, only this action needs it

    target = catalog.load_table(table)
    row = {"person_id": 9, "org": "ORG-ICT", "name": "Ivo", "scale": 5}
    target.append(pa.Table.from_pylist([row], schema=target.schema().as_arrow()))
    return "appended"


def try_pyiceberg(login: Login, action: Callable[["RestCatalog", str], str], table: str) -> tuple[bool, str]:
    """Run one action on a table with a new PyIceberg catalog.

    Args:
        login: The account and the S3 key.
        action: The action, such as ``read_table``.
        table: The namespace and name of the table.

    Returns:
        Whether PyIceberg failed, and its error or the result of the action.

    Raises:
        LoginError: No login form works, so the action did not run.
    """
    catalog, _ = pyiceberg_catalog(login)
    try:
        return False, f"got through, {action(catalog, table)}"
    except Exception as err:  # noqa: BLE001 - PyIceberg has no common error type, and the text is recorded
        return True, f"{type(err).__name__}: {err}"
