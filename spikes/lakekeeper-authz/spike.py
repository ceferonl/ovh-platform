# SPDX-License-Identifier: MPL-2.0
"""Entry point of the Lakekeeper authorization spike (#389), in the runner container.

``python spike.py project`` prints the id of the Zitadel project on stdout. All logging goes to stderr.
``python spike.py run`` sets up an empty Lakekeeper and checks login and privileges.
``python spike.py restart`` checks after a restart that the privileges are still there.
"""

import argparse
import json
import logging
import sys
from os import environ
from urllib.parse import urlencode

import lk_catalog
import lk_checks
import lk_engines
import lk_results
import lk_zitadel

logger = logging.getLogger(__name__)

NAMESPACE = "spike"
READER_ROLE = "lezer"
RUN_STEPS = (
    "bootstrap",
    "deny-audience",
    "setup",
    "login-duckdb",
    "login-pyiceberg",
    "write",
    "whoami",
    "role-from-token",
    "role-member",
    *lk_checks.READER_STEPS,
)
RESTART_STEPS = ("grants", *lk_checks.READER_STEPS, "write")
SEED_SQL = "(1, 'ORG-ICT', 'Ada', 10), (2, 'ORG-ICT', 'Bas', 11), (3, 'ORG-FIN', 'Cor', 9), (4, 'ORG-HRM', 'Dee', 12)"
MERGE_SQL = "(3, 'ORG-FIN', 'Cor', 10), (5, 'ORG-HRM', 'Eef', 8)"
HTTP_UNAUTHORIZED = 401


def required(name: str) -> str:
    """Return the value of an environment variable of the spike.

    Raises:
        ValueError: The variable is missing, empty or ``unset``.
    """
    value = environ.get(f"LAKEKEEPER_AUTHZ_SPIKE_{name}", "")
    if value in {"", "unset"}:
        msg = f"Environment variable LAKEKEEPER_AUTHZ_SPIKE_{name} is not set"
        raise ValueError(msg)
    return value


def make_actor(project: str, name: str, s3: lk_catalog.S3Keys) -> lk_checks.Actor:
    """Give an account a new secret and a token.

    Args:
        project: The id of the Zitadel project.
        name: The name of the account. An account with the name of a project role gets that role.
        s3: The own S3 key.

    Returns:
        The account with its login and its token.
    """
    account = lk_zitadel.ensure_account(project, name, name if name in lk_zitadel.ROLES else None)
    scope = lk_zitadel.scope(project)
    return lk_checks.Actor(lk_engines.Login(account, scope, s3), lk_zitadel.access_token(account, scope))


def config_call() -> lk_checks.Call:
    """Return the first call of every Iceberg client."""
    return lk_checks.Call("GET", f"/catalog/v1/config?{urlencode({'warehouse': lk_catalog.WAREHOUSE})}")


def check_audience(reader: lk_checks.Actor) -> None:
    """Record whether Lakekeeper refuses a token without the audience of the project."""
    token = lk_zitadel.access_token(reader.login.account, "openid")
    reply = lk_checks.send(lk_checks.Actor(reader.login, token), config_call())
    detail = f"aud in the token {lk_results.jwt_claims(token).get('aud')}; HTTP {reply.status} {reply.text}"
    lk_results.record("run", "deny-audience", "works" if reply.status == HTTP_UNAUTHORIZED else "fails", detail)


def write_tables(login: lk_engines.Login) -> None:
    """Record whether the writer creates and changes the tables in DuckDB.

    Raises:
        RuntimeError: Persons does not have the end state, so the later checks prove nothing.
    """
    persons, salaries = f"lk.{lk_engines.PERSONS}", f"lk.{lk_engines.SALARIES}"
    con, _ = lk_engines.duckdb_connect(login)
    logger.info("VERSIONS %s", lk_engines.duckdb_versions(con))
    for sql in (
        f"CREATE TABLE {persons} (person_id BIGINT, org VARCHAR, name VARCHAR, scale INTEGER) PARTITIONED BY (org)",
        f"INSERT INTO {persons} VALUES {SEED_SQL}",  # noqa: S608 - fixed spike values
        (
            f"MERGE INTO {persons} AS t USING (VALUES {MERGE_SQL}) AS s(person_id, org, name, scale) "
            "ON t.person_id = s.person_id WHEN MATCHED THEN UPDATE SET scale = s.scale "
            "WHEN NOT MATCHED THEN INSERT VALUES (s.person_id, s.org, s.name, s.scale)"
        ),
        f"DELETE FROM {persons} WHERE person_id = 2",  # noqa: S608 - fixed spike names
        f"CREATE TABLE {salaries} (person_id BIGINT, salary INTEGER)",
        f"INSERT INTO {salaries} VALUES (1, 4200)",  # noqa: S608 - fixed spike names
    ):
        con.execute(sql)
    state, _ = lk_engines.duckdb_state(login)
    detail = f"CREATE, INSERT, MERGE and DELETE; count, sum = {state}, expected {lk_checks.END_STATE}"
    if state != lk_checks.END_STATE:
        raise RuntimeError(detail)
    lk_results.record("run", "write", "works", detail)


def check_whoami(reader: lk_checks.Actor, project: str) -> None:
    """Record which user Lakekeeper sees in the token of the reader."""
    # Lakekeeper registers a user at the first accepted config call, also when that call ends in a 404.
    config = lk_checks.send(reader, config_call())
    reply = lk_checks.send(reader, lk_checks.Call("GET", "/management/v1/whoami"))
    seen = json.loads(reply.text).get("id") if reply.ok else f"HTTP {reply.status} {reply.text}"
    claims = lk_results.jwt_claims(reader.token)
    role_claim = f"urn:zitadel:iam:org:project:{project}:roles"
    shown = {name: claims.get(name) for name in ("iss", "aud", "sub", role_claim)}
    detail = f"id {seen}; claims {json.dumps(shown)}; GET config: HTTP {config.status}"
    expected = lk_catalog.user_id(reader.login.account.subject)
    lk_results.record("run", "whoami", "works" if seen == expected else "fails", detail)


def create_reader_role(catalog: lk_catalog.Catalog) -> tuple[str, str]:
    """Create the role of the reader, with Zitadel as its provider when Lakekeeper accepts that.

    Returns:
        The id of the role, and how Lakekeeper took the role.
    """
    try:
        return catalog.create_role(READER_ROLE, provider="oidc"), "role with provider-id oidc accepted"
    except RuntimeError as err:
        return catalog.create_role(READER_ROLE), f"role with a name only, because provider-id oidc gives: {err}"


def check_token_role(reader: lk_checks.Actor, project: str, created: str, persons: lk_checks.Call) -> None:
    """Record whether the role in the token alone lets the reader read persons."""
    claim = f"urn:zitadel:iam:org:project:{project}:roles"
    shape = lk_results.claim_shape(lk_results.jwt_claims(reader.token).get(claim))
    reply = lk_checks.send(reader, persons)
    try:
        state, _ = lk_engines.duckdb_state(reader.login)
        engine, worked = f"reads {state}", state == lk_checks.END_STATE
    except Exception as err:  # noqa: BLE001 - an engine error is the finding of this step
        engine, worked = f"{type(err).__name__}: {err}", False
    detail = (
        f"{created}; reader is no member; OPENID_ROLES_CLAIM {claim}, in the token: {shape}; "
        f"GET persons: HTTP {reply.status}; DuckDB: {engine}"
    )
    lk_results.record("run", "role-from-token", "works" if worked else "fails", detail)


def run(project: str, s3: lk_catalog.S3Keys) -> None:
    """Set up an empty Lakekeeper, then check login and privileges.

    Args:
        project: The id of the Zitadel project.
        s3: The own S3 key.

    Raises:
        lk_checks.StepError: A step broke off.
    """
    with lk_checks.step("bootstrap"):
        admin, reader, writer = (make_actor(project, name, s3) for name in ("beheerder", "lezer", "schrijver"))
        catalog = lk_catalog.Catalog(admin.token)
        catalog.bootstrap()
        lk_results.record("run", "bootstrap", "works", "account beheerder, without a role in Zitadel")
    with lk_checks.step("deny-audience"):
        check_audience(reader)
    with lk_checks.step("setup"):
        catalog.create_warehouse(s3)
        writer_id = lk_catalog.user_id(writer.login.account.subject)
        catalog.grant_namespace(catalog.create_namespace(NAMESPACE), writer_id, ["create", "modify"])
        tables = f"{catalog.prefix()}/namespaces/{NAMESPACE}/tables"
        lk_results.record("run", "setup", "works", "warehouse, namespace, and create and modify for schrijver")
    for name, connect, first in (
        ("login-duckdb", lk_engines.duckdb_connect, lk_engines.DUCKDB_LOGIN),
        ("login-pyiceberg", lk_engines.pyiceberg_catalog, lk_engines.PYICEBERG_LOGIN),
    ):
        try:
            _, form = connect(writer.login)
        except lk_engines.LoginError as err:
            lk_results.record("run", name, "fails", str(err))
        else:
            lk_results.record("run", name, "works" if form == first else "works-with-workaround", form)
    with lk_checks.step("write"):
        write_tables(writer.login)
    with lk_checks.step("whoami"):
        check_whoami(reader, project)
    persons = lk_checks.Call("GET", f"{tables}/persons")
    with lk_checks.step("role-from-token"):
        role, created = create_reader_role(catalog)
        catalog.grant_table(catalog.table_id(NAMESPACE, "persons"), role, "select")
        check_token_role(reader, project, created, persons)
    with lk_checks.step("role-member"):
        catalog.add_member(role, lk_catalog.user_id(reader.login.account.subject))
        status = lk_checks.send(reader, persons).status
        outcome: lk_results.Outcome = "works" if status == lk_results.HTTP_OK else "fails"
        lk_results.record("run", "role-member", outcome, f"GET persons as lezer: HTTP {status}")
    lk_checks.check_reader("run", lk_checks.Scene(reader, writer, tables))


def restart(project: str, s3: lk_catalog.S3Keys) -> None:
    """Check the privileges after a restart, without giving any privilege again.

    Args:
        project: The id of the Zitadel project.
        s3: The own S3 key.

    Raises:
        lk_checks.StepError: A step broke off.
    """
    with lk_checks.step("grants"):
        admin, reader, writer = (make_actor(project, name, s3) for name in ("beheerder", "lezer", "schrijver"))
        catalog = lk_catalog.Catalog(admin.token)
        found = catalog.table_assignments(catalog.table_id(NAMESPACE, "persons"))
        missing = lk_results.missing_grants(found, {("select", catalog.role_id(READER_ROLE))})
        tables = f"{catalog.prefix()}/namespaces/{NAMESPACE}/tables"
        detail = f"assignments {json.dumps(found)}; missing {sorted(missing)}"
        lk_results.record("restart", "grants", "fails" if missing else "works", detail)
    lk_checks.check_reader("restart", lk_checks.Scene(reader, writer, tables))
    with lk_checks.step("write"):
        count_sql = f"SELECT count(*) FROM lk.{lk_engines.SALARIES}"  # noqa: S608 - fixed name
        con, _ = lk_engines.duckdb_connect(writer.login)
        before = con.execute(count_sql).fetchall()[0][0]
        con.execute(f"INSERT INTO lk.{lk_engines.SALARIES} VALUES (3, 3900)")  # noqa: S608 - fixed name
        fresh, _ = lk_engines.duckdb_connect(writer.login)
        after = fresh.execute(count_sql).fetchall()[0][0]
        written: lk_results.Outcome = "works" if after == before + 1 else "fails"
        lk_results.record("restart", "write", written, f"rows in salaries before/after the INSERT {before}/{after}")


PHASES = {"run": (RUN_STEPS, run), "restart": (RESTART_STEPS, restart)}


def main(argv: list[str]) -> int:
    """Run one phase of the spike.

    Args:
        argv: The command line arguments, without the program name.

    Returns:
        The exit code: 1 when a step broke off, and 0 when every check has an outcome.
    """
    parser = argparse.ArgumentParser(description="Lakekeeper authorization spike")
    parser.add_argument("phase", choices=["project", *PHASES])
    phase = parser.parse_args(argv).phase
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    if phase == "project":
        sys.stdout.write(f"{lk_zitadel.ensure_project()}\n")
        return 0
    steps, check = PHASES[phase]
    s3 = lk_catalog.S3Keys(required("S3_ACCESS_KEY_ID"), required("S3_SECRET_ACCESS_KEY"))
    try:
        check(required("ZITADEL_PROJECT_ID"), s3)
    except lk_checks.StepError as err:
        lk_results.record(phase, err.step, "fails", str(err))
        for name in lk_results.steps_after(steps, err.step):
            lk_results.record(phase, name, "not-reached", f"after {err.step} failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
