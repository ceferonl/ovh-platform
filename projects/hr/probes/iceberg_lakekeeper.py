# SPDX-License-Identifier: MPL-2.0
"""Probe of DuckDB, dlt and Lakekeeper with Garage for the Iceberg catalog (#382).

``just iceberg-probe-run`` runs every question, and ``just iceberg-probe-run 4 7`` runs two of them.
Each outcome is one line with RESULT, the question, the case, ``works`` or ``fails``, and the rows or the error text.
A line reports what happened. It does not judge whether that is wanted: a refused write of the reader is ``fails``.
``docs/reference/iceberg-probe.md`` holds the outcomes with their meaning.
"""

# The SQL holds only names and values that this file fixes, so no input can inject SQL.
# ruff: noqa: S608

import json
import logging
import multiprocessing
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Generator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import duckdb
from iceberg_probe_client import (
    ALIAS,
    BUCKET,
    EXTENSIONS,
    KEY_PREFIX,
    S3_REGION,
    TOKEN_URL,
    WAREHOUSE,
    Login,
    ProbeSettings,
    access_token,
    ca_statement,
    connect,
    lakekeeper_api,
    set_warehouse_grants,
)

logger = logging.getLogger(__name__)

REGISTER_SCHEMA = "_lake"
ROUNDS = 10
OVERWRITES = 60
PURGE_TIMEOUT_SECONDS = 60
PURGE = ", PURGE_REQUESTED true"
OVERWRITE = ("DELETE FROM {ref}", "INSERT INTO {ref} VALUES (3, 'c')")
TYPES = {
    "TINYINT": "1",
    "SMALLINT": "1",
    "UTINYINT": "1",
    "USMALLINT": "1",
    "UINTEGER": "1",
    "UBIGINT": "1",
    "HUGEINT": "1",
    "TIME": "'10:00'",
    "TIMESTAMP": "'2026-01-01'",
    "TIMESTAMP_MS": "'2026-01-01'",
    "TIMESTAMP_NS": "'2026-01-01'",
    "TIMESTAMPTZ": "'2026-01-01'",
    "INTERVAL": "'1 day'",
    "JSON": "'{}'",
    "ENUM('a')": "'a'",
    "INTEGER[]": "[1]",
    "STRUCT(a INTEGER)": "{'a': 1}",
}


def load_settings() -> ProbeSettings:
    """Read the secret file of the probe."""
    return ProbeSettings()


def record(question: str, case: str, outcome: str, detail: object) -> None:
    """Log one outcome."""
    line = {"question": question, "case": case, "outcome": outcome, "detail": str(detail)}
    logger.info("RESULT %s", json.dumps(line, ensure_ascii=False))


def attempt(question: str, case: str, action: Callable[[], object]) -> bool:
    """Run an action, record its result or its error text, and return whether it worked."""
    try:
        result = action()
    except Exception as err:  # noqa: BLE001 - every error is an outcome of the probe
        record(question, case, "fails", f"{type(err).__name__}: {err}")
        return False
    record(question, case, "works", result)
    return True


class Session:
    """A DuckDB connection with short calls for the probe."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Keep the connection."""
        self._conn = conn

    def rows(self, sql: str) -> list[tuple]:
        """Run one statement and return its rows."""
        return self._conn.execute(sql).fetchall()

    def table(self, sql: str) -> tuple[list[str], list[tuple]]:
        """Run one query and return its column names and its rows."""
        cursor = self._conn.execute(sql)
        return [column[0] for column in cursor.description or []], cursor.fetchall()

    def transaction(self, *statements: str) -> None:
        """Run statements in one transaction, and roll back after an error."""
        self.rows("BEGIN")
        try:
            for statement in statements:
                self.rows(statement)
            self.rows("COMMIT")
        except duckdb.Error:
            # A failed COMMIT already ended the transaction, and then ROLLBACK is an error itself.
            try:
                self.rows("ROLLBACK")
            except duckdb.TransactionException:
                logger.debug("No open transaction to roll back.")
            raise

    def snapshots(self, ref: str) -> list[int]:
        """Return the snapshot ids of a table, oldest first."""
        return [
            row[0] for row in self.rows(f"SELECT snapshot_id FROM iceberg_snapshots({ref}) ORDER BY sequence_number")
        ]

    def files(self, prefix: str) -> list[str]:
        """Return the objects in the bucket below a prefix."""
        return sorted(row[0].removeprefix(prefix) for row in self.rows(f"SELECT file FROM glob('{prefix}/**')"))

    def location(self, ref: str) -> str:
        """Return the location of a table in the bucket."""
        return self.rows(f"SELECT file_path FROM iceberg_metadata({ref}) LIMIT 1")[0][0].split("/data/")[0]


def open_session(settings: ProbeSettings, login: Login | None = None) -> Session:
    """Open a DuckDB connection to the warehouse."""
    return Session(connect(settings, login))


def drop_schema(session: Session, schema: str) -> None:
    """Drop a schema with its tables one by one, because DuckDB has no CASCADE for Iceberg."""
    query = f"SELECT table_name FROM information_schema.tables WHERE table_catalog = '{ALIAS}' AND table_schema = '{schema}'"
    for (name,) in session.rows(query):
        session.rows(f'DROP TABLE {ALIAS}.{schema}."{name}"')
    session.rows(f"DROP SCHEMA IF EXISTS {ALIAS}.{schema}")


@contextmanager
def scratch_schema(settings: ProbeSettings, name: str) -> Generator[tuple[Session, str]]:
    """Give a writer session and an empty schema, and drop the schema with its files afterwards."""
    session = open_session(settings, Login(attach_options=PURGE))
    drop_schema(session, name)
    session.rows(f"CREATE SCHEMA {ALIAS}.{name}")
    try:
        yield open_session(settings), f"{ALIAS}.{name}"
    finally:
        drop_schema(session, name)


def seed(session: Session, ref: str) -> None:
    """Create a table with two rows in one snapshot, and replace an earlier one."""
    session.rows(f"DROP TABLE IF EXISTS {ref}")
    session.rows(f"CREATE TABLE {ref} (id INTEGER, name VARCHAR)")
    session.rows(f"INSERT INTO {ref} VALUES (1, 'a'), (2, 'b')")


def question_1(settings: ProbeSettings) -> None:
    """Try each form of overwriting an existing table, and check that the first snapshot stays."""
    with scratch_schema(settings, "probe_q1") as (session, schema):
        ref = f"{schema}.t"
        delete, insert = (statement.format(ref=ref) for statement in OVERWRITE)

        def overwrite(*statements: str) -> Callable[[], object]:
            def run() -> object:
                before = session.snapshots(ref)
                session.transaction(*statements)
                kept = session.snapshots(ref)[: len(before)] == before
                return f"rows {session.table(f'SELECT * FROM {ref}')}, history kept {kept}, new snapshots {len(session.snapshots(ref)) - len(before)}"

            return run

        def separate() -> object:
            before = session.snapshots(ref)
            session.rows(delete)
            session.rows(insert)
            return f"rows {session.rows(f'FROM {ref}')}, history kept {session.snapshots(ref)[: len(before)] == before}"

        alter = f"ALTER TABLE {ref}"
        cases = {
            "CREATE OR REPLACE TABLE": overwrite(f"CREATE OR REPLACE TABLE {ref} AS SELECT 3 AS id, 'c' AS name"),
            "DROP and CREATE in one transaction": overwrite(
                f"DROP TABLE {ref}", f"CREATE TABLE {ref} AS SELECT 3 AS id"
            ),
            "DELETE and INSERT in one transaction": overwrite(delete, insert),
            "TRUNCATE and INSERT in one transaction": overwrite(f"TRUNCATE {ref}", insert),
            "DELETE and INSERT as separate statements": separate,
            "ADD COLUMN, DELETE and INSERT": overwrite(
                f"{alter} ADD COLUMN extra INTEGER", delete, f"INSERT INTO {ref} VALUES (3, 'c', 9)"
            ),
            "DROP COLUMN, DELETE and INSERT": overwrite(
                f"{alter} DROP COLUMN name", delete, f"INSERT INTO {ref} VALUES (3)"
            ),
            "DROP COLUMN, ADD COLUMN, DELETE and INSERT BY NAME": overwrite(
                f"{alter} DROP COLUMN name",
                f"{alter} ADD COLUMN day DATE",
                delete,
                f"INSERT INTO {ref} BY NAME SELECT DATE '2026-01-01' AS day, 3 AS id",
            ),
            "widen INTEGER to BIGINT, DELETE and INSERT": overwrite(
                f"{alter} ALTER COLUMN id TYPE BIGINT", delete, insert
            ),
            "change INTEGER to VARCHAR, DELETE and INSERT": overwrite(
                f"{alter} ALTER COLUMN id TYPE VARCHAR", delete, insert
            ),
            "DROP COLUMN and ADD COLUMN with the same name and another type, DELETE and INSERT BY NAME": overwrite(
                f"{alter} DROP COLUMN id",
                f"{alter} ADD COLUMN id VARCHAR",
                delete,
                f"INSERT INTO {ref} BY NAME SELECT 'c' AS name, 'x' AS id",
            ),
        }
        for case, action in cases.items():
            seed(session, ref)
            attempt("1", case, action)


def question_2(settings: ProbeSettings) -> None:
    """Count the snapshots of one overwrite, and measure what repeated overwrites do to a table."""
    with scratch_schema(settings, "probe_q2") as (session, schema):
        ref = f"{schema}.t"
        session.rows(f"CREATE TABLE {ref} AS SELECT 1 AS i")
        record("2", "CREATE TABLE AS", "works", f"snapshots {len(session.snapshots(ref))}")
        for case, source in (
            ("rows over rows", "SELECT 2"),
            ("no rows over rows", "SELECT 1 WHERE false"),
            ("no rows over no rows", "SELECT 1 WHERE false"),
            ("rows over no rows", "SELECT 3"),
        ):
            before = len(session.snapshots(ref))
            session.rows("BEGIN")
            session.rows(f"DELETE FROM {ref}")
            session.rows(f"INSERT INTO {ref} {source}")
            inside = len(session.snapshots(ref)) - before
            session.rows("COMMIT")
            detail = f"new snapshots {len(session.snapshots(ref)) - before}, visible before COMMIT {inside}"
            record("2", f"DELETE and INSERT, {case}", "works", detail)
        source = "SELECT range AS i, 'name' || range AS n FROM range(100000)"
        session.rows(f"DROP TABLE {ref}")
        session.rows(f"CREATE TABLE {ref} AS {source}")
        for done in range(1, OVERWRITES + 1):
            start = time.monotonic()
            session.transaction(f"DELETE FROM {ref}", f"INSERT INTO {ref} {source}")
            write = time.monotonic() - start
            if done in {1, OVERWRITES // 2, OVERWRITES}:
                start = time.monotonic()
                session.rows(f"SELECT sum(i), max(n) FROM {ref}")
                read = time.monotonic() - start
                files = session.rows(f"SELECT content, count(*) FROM iceberg_metadata({ref}) GROUP BY ALL ORDER BY ALL")
                record(
                    "2",
                    f"{done} overwrites of 100000 rows",
                    "works",
                    f"write {write:.2f} s, read {read:.2f} s, files {files}",
                )
        session.rows(f"CALL set_iceberg_table_properties({ref}, {{'write.delete.mode': 'copy-on-write'}})")
        attempt("2", "DELETE with copy-on-write", lambda: session.rows(f"DELETE FROM {ref}"))


def question_3(settings: ProbeSettings) -> None:
    """Read each older snapshot after the table got a column and lost another one."""
    with scratch_schema(settings, "probe_q3") as (session, schema):
        ref = f"{schema}.t"
        seed(session, ref)
        session.transaction(
            f"ALTER TABLE {ref} ADD COLUMN extra INTEGER",
            f"DELETE FROM {ref}",
            f"INSERT INTO {ref} VALUES (3, 'c', 9)",
        )
        session.transaction(
            f"ALTER TABLE {ref} DROP COLUMN name",
            f"DELETE FROM {ref}",
            f"INSERT INTO {ref} VALUES (4, 8)",
        )
        types = session.rows(f"SELECT DISTINCT typeof(snapshot_id), typeof(timestamp_ms) FROM iceberg_snapshots({ref})")
        record("3", "types of snapshot_id and timestamp_ms", "works", types)
        reader = open_session(settings, Login(account="reader", s3_key="reader"))
        for number, snapshot in enumerate(session.snapshots(ref), start=1):
            query = f"SELECT * FROM {ref} AT (VERSION => {snapshot})"
            attempt("3", f"AT snapshot {number}, as reader", lambda query=query: reader.table(query))
        attempt("3", "AT an unknown snapshot", lambda: session.rows(f"SELECT * FROM {ref} AT (VERSION => 42)"))


def _overwrite_in_rounds(
    ref: str, register: str, statements: tuple[str, ...], barrier: threading.Barrier
) -> dict[str, int]:
    """Commit in step with another process, write the new snapshot to a register table, and count the outcomes."""
    session = open_session(load_settings())
    outcomes: Counter[str] = Counter()
    for number in range(ROUNDS):
        try:
            session.rows("BEGIN")
            for statement in statements:
                session.rows(statement.format(ref=ref, number=number))
            barrier.wait()
            session.rows("COMMIT")
            session.rows(f"INSERT INTO {register} VALUES ({session.snapshots(ref)[-1]})")
            outcomes["committed"] += 1
        except duckdb.Error as err:
            outcomes[f"{type(err).__name__}: {re.sub(r'[0-9]{6,}', '<id>', str(err))}"] += 1
        barrier.wait()
    return dict(outcomes)


def question_4(settings: ProbeSettings) -> None:
    """Let two processes commit at the same time, on two tables and on one table."""
    overwrite = ("DELETE FROM {ref}", "INSERT INTO {ref} VALUES ({number})")
    context = multiprocessing.get_context("spawn")
    with scratch_schema(settings, "probe_q4") as (session, schema):
        session.rows(f"CREATE SCHEMA IF NOT EXISTS {ALIAS}.{REGISTER_SCHEMA}")
        registers = [f'{ALIAS}.{REGISTER_SCHEMA}."probe_q4__{name}"' for name in "ab"]
        for case, names, statements in (
            ("overwrite of two tables", "ab", overwrite),
            ("append to one table", "aa", overwrite[1:]),
            ("overwrite of one table", "aa", overwrite),
        ):
            for name, register in zip("ab", registers, strict=True):
                session.rows(f"DROP TABLE IF EXISTS {schema}.{name}")
                session.rows(f"CREATE TABLE {schema}.{name} AS SELECT 0 AS i")
                session.rows(f"DROP TABLE IF EXISTS {register}")
                session.rows(f"CREATE TABLE {register} (snapshot_id BIGINT)")
            with context.Manager() as manager, ProcessPoolExecutor(2, mp_context=context) as pool:
                barrier = manager.Barrier(2)
                jobs = [
                    pool.submit(_overwrite_in_rounds, f"{schema}.{name}", register, statements, barrier)
                    for name, register in zip(names, registers, strict=True)
                ]
                counts = [job.result() for job in jobs]
            failed = any(set(count) != {"committed"} for count in counts)
            record("4", f"{case}, each with its own register table", "fails" if failed else "works", counts)
        for register in registers:
            session.rows(f"DROP TABLE {register}")


def question_5(settings: ProbeSettings) -> None:
    """Log in with each form of TLS trust and scope, and let the reader try every write."""
    ca = ca_statement(settings)
    httplib, verify = "SET httpfs_client_implementation = 'httplib'", "SET enable_server_cert_verification = true"
    logins = {
        "login without the CA": Login(settings_sql=()),
        "login with ca_cert_file": Login(settings_sql=(ca,)),
        "login without a scope": Login(with_scope=False),
        "login with httplib, without the CA": Login(settings_sql=(httplib,)),
        "login with httplib and verification, without the CA": Login(settings_sql=(httplib, verify)),
        "login with httplib, verification and ca_cert_file": Login(settings_sql=(httplib, verify, ca)),
    }
    for case, login in logins.items():
        attempt("5", case, lambda login=login: connect(settings, login) and "attached")
    header, payload = (_jwt_part(settings, number) for number in range(2))
    kept = {key: payload[key] for key in ("iss", "aud", "sub")} | {"lifetime": payload["exp"] - payload["iat"]}
    record("5", "token of the writer", "works", {**header, **kept})
    with scratch_schema(settings, "probe_q5") as (session, schema):
        ref = f"{schema}.t"
        readers = {key: open_session(settings, Login(account="reader", s3_key=key)) for key in ("reader", "writer")}
        # The table is made after the grant on the warehouse and after both logins.
        seed(session, ref)
        tables = f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{schema.split('.')[1]}'"
        for key, reader in readers.items():
            for case, statement in {
                "list": tables,
                "read": f"SELECT * FROM {ref}",
                "INSERT": f"INSERT INTO {ref} VALUES (9, 'x')",
                "DELETE": f"DELETE FROM {ref}",
                "ALTER TABLE": f"ALTER TABLE {ref} ADD COLUMN extra INTEGER",
                "CREATE TABLE": f"CREATE TABLE {schema}.other (i INTEGER)",
                "DROP TABLE": f"DROP TABLE {ref}",
                "CREATE SCHEMA": f"CREATE SCHEMA {schema}_other",
                "DROP SCHEMA": f"DROP SCHEMA {schema}",
            }.items():
                attempt(
                    "5",
                    f"reader with the S3 key of the {key}, {case}",
                    lambda sql=statement, reader=reader: reader.rows(sql),
                )
        record("5", "table after the refused writes", "works", session.rows(f"FROM {ref}"))


def _jwt_part(settings: ProbeSettings, number: int) -> dict:
    """Return the header (0) or the claims (1) of an access token of the writer."""
    import base64  # noqa: PLC0415 - only for this check

    part = access_token(settings, "writer").get_secret_value().split(".")[number]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def question_6(settings: ProbeSettings) -> None:
    """Give one account each set of privileges on the warehouse, and try the work of the writer on own and foreign tables."""
    admin = lakekeeper_api(settings, "admin")
    user = settings.clients["candidate"].lakekeeper_id
    own = f"{ALIAS}.probe_q6_own"
    with scratch_schema(settings, "probe_q6") as (session, schema):
        steps = {
            "create a schema": f"CREATE SCHEMA {own}",
            "create in it": f"CREATE TABLE {own}.t AS SELECT 1 AS id, 'a' AS name",
            "overwrite it": f"BEGIN; DELETE FROM {own}.t; INSERT INTO {own}.t VALUES (3, 'c'); COMMIT",
            "drop the table": f"DROP TABLE {own}.t",
            "drop the schema": f"DROP SCHEMA {own}",
            "read a foreign table": f"SELECT * FROM {schema}.t",
            "create in a foreign schema": f"CREATE TABLE {schema}.other AS SELECT 1 AS i",
            "overwrite a foreign table": f"BEGIN; DELETE FROM {schema}.t; INSERT INTO {schema}.t VALUES (3, 'c'); COMMIT",
            "drop a foreign table": f"DROP TABLE {schema}.t",
        }
        for relations in (
            ("describe",),
            ("select",),
            ("modify",),
            ("create",),
            ("create", "select"),
            ("create", "modify"),
            ("ownership",),
        ):
            set_warehouse_grants(admin, user, relations)
            seed(session, f"{schema}.t")
            candidate = open_session(settings, Login(account="candidate"))
            refused = []
            for step, statement in steps.items():
                try:
                    candidate.rows(statement)
                except duckdb.Error:
                    refused.append(step)
                    # A failed multi-statement leaves its transaction open.
                    candidate = open_session(settings, Login(account="candidate"))
            allowed = [step for step in steps if step not in refused]
            record(
                "6", " and ".join(relations), "fails" if refused else "works", {"allowed": allowed, "refused": refused}
            )
            session.rows(f"DROP TABLE IF EXISTS {schema}.other")
    set_warehouse_grants(admin, user, ())


def question_7(settings: ProbeSettings) -> None:
    """Drop tables and schemas, and look at the history and the files that stay."""
    with scratch_schema(settings, "probe_q7") as (session, schema):
        ref = f"{schema}.t"
        seed(session, ref)
        old, location = session.snapshots(ref), session.location(ref)
        attempt("7", "DROP SCHEMA with a table in it", lambda: session.rows(f"DROP SCHEMA {schema}"))
        attempt("7", "DROP SCHEMA CASCADE", lambda: session.rows(f"DROP SCHEMA {schema} CASCADE"))
        attempt("7", "DROP TABLE", lambda: session.rows(f"DROP TABLE {ref}"))
        record("7", "files after DROP TABLE", "works", session.files(location))
        session.rows(f"CREATE TABLE {ref} AS SELECT 'x' AS other")
        record(
            "7", "new table with the same name", "works", f"old snapshots {old}, new snapshots {session.snapshots(ref)}"
        )
        attempt("7", "AT an old snapshot", lambda: session.rows(f"SELECT * FROM {ref} AT (VERSION => {old[0]})"))
        purging = open_session(settings, Login(attach_options=PURGE))
        location = session.location(ref)
        start = time.monotonic()
        attempt("7", "DROP TABLE with PURGE_REQUESTED", lambda: purging.rows(f"DROP TABLE {ref}"))
        while session.files(location) and time.monotonic() - start < PURGE_TIMEOUT_SECONDS:
            time.sleep(0.2)
        record(
            "7", "files after the purge", "works", f"{session.files(location)} after {time.monotonic() - start:.1f} s"
        )
        attempt("7", "DROP SCHEMA after its tables", lambda: session.rows(f"DROP SCHEMA {schema}"))
        session.rows(f"CREATE SCHEMA {schema}")


def question_8(settings: ProbeSettings) -> None:
    """Create the same schema and the same table from two connections at the same time."""
    with scratch_schema(settings, "probe_q8") as (session, schema):
        sessions = [open_session(settings) for _ in range(2)]
        for case, statement in (
            ("CREATE SCHEMA IF NOT EXISTS", f"CREATE SCHEMA IF NOT EXISTS {schema}_race"),
            ("CREATE TABLE IF NOT EXISTS", f"CREATE TABLE IF NOT EXISTS {schema}.race (i INTEGER)"),
        ):
            undo = statement.split(" (")[0].replace("CREATE", "DROP").replace("IF NOT EXISTS", "IF EXISTS")
            errors = []
            for _ in range(ROUNDS):
                barrier = threading.Barrier(2)

                def create(racer: Session, barrier: threading.Barrier = barrier, sql: str = statement) -> str:
                    barrier.wait()
                    try:
                        racer.rows(sql)
                    except duckdb.Error as err:
                        return f"{type(err).__name__}: {err}"
                    return ""

                with ThreadPoolExecutor(2) as pool:
                    errors += [error for error in pool.map(create, sessions) if error]
                session.rows(undo)
            detail = f"{len(errors)} errors in {ROUNDS} rounds, the last one: {errors[-1] if errors else None}"
            record("8", f"{case} from two connections", "fails" if errors else "works", detail)


def _dlt_load(
    rows: list[dict[str, object]], changes: dict[str, object], environment: dict[str, str], work_dir: str
) -> str:
    """Append rows to ``probe_q9.t`` with dlt, in an own process because dlt and requests keep global state.

    Args:
        rows: The rows to append.
        changes: Changes of the catalog configuration. A None removes the key.
        environment: Extra environment variables.
        work_dir: The directory with the local state of the dlt pipeline.

    Returns:
        An empty text, or the error at the root of the failure.
    """
    os.environ.update({"RUNTIME__LOG_LEVEL": "CRITICAL", **environment})
    import dlt  # noqa: PLC0415 - reads the environment at its import
    from dlt.common.configuration.specs import AwsCredentials  # noqa: PLC0415 - as above
    from dlt.destinations import filesystem  # noqa: PLC0415 - as above

    settings = load_settings()
    writer = settings.clients["writer"]
    endpoint, secret = f"http://{settings.s3_endpoint}", settings.s3_writer_secret.get_secret_value()
    config: dict[str, object] = {
        "type": "rest",
        "uri": settings.catalog_url,
        "warehouse": WAREHOUSE,
        "credential": f"{writer.client_id}:{writer.client_secret.get_secret_value()}",
        "oauth2-server-uri": TOKEN_URL,
        "scope": settings.scope,
        "s3.endpoint": endpoint,
        "s3.region": S3_REGION,
        "s3.access-key-id": settings.s3_writer_key_id,
        "s3.secret-access-key": secret,
        "s3.force-virtual-addressing": "false",
        "header.X-Iceberg-Access-Delegation": "",
    } | changes
    dlt.secrets["iceberg_catalog.iceberg_catalog_type"] = "rest"
    dlt.secrets["iceberg_catalog.iceberg_catalog_config"] = {k: v for k, v in config.items() if v is not None}
    credentials = AwsCredentials(
        aws_access_key_id=settings.s3_writer_key_id,
        aws_secret_access_key=secret,
        endpoint_url=endpoint,
        region_name=S3_REGION,
    )
    pipeline = dlt.pipeline(
        "iceberg_probe",
        destination=filesystem(bucket_url=f"s3://{BUCKET}/{KEY_PREFIX}", credentials=credentials),
        dataset_name="probe_q9",
        pipelines_dir=work_dir,
    )
    try:
        info = pipeline.run(rows, table_name="t", write_disposition="append", table_format="iceberg")
        info.raise_on_failed_jobs()
    except Exception as err:  # noqa: BLE001 - the root cause is the outcome
        root: BaseException = err
        while cause := root.__cause__ or root.__context__:
            root = cause
        return f"{type(root).__name__}: {root}"
    return ""


def question_9(settings: ProbeSettings) -> None:
    """Append with dlt through PyIceberg, and read the table with DuckDB."""
    ref = f"{ALIAS}.probe_q9.t"
    bundle = {"REQUESTS_CA_BUNDLE": str(settings.ca_file)}
    context = multiprocessing.get_context("spawn")

    def load(
        row: dict[str, object],
        work_dir: str,
        changes: dict[str, object] | None = None,
        environment: dict[str, str] = bundle,
    ) -> str:
        with ProcessPoolExecutor(1, mp_context=context) as pool:
            return pool.submit(_dlt_load, [row], changes or {}, environment, work_dir).result()

    with scratch_schema(settings, "probe_q9") as (session, _):

        def case(name: str, error: str) -> None:
            # A new session, so its view of the catalog has the schema that dlt made.
            detail = error or open_session(settings, Login(account="reader", s3_key="reader")).table(
                f"SELECT * EXCLUDE (_dlt_load_id, _dlt_id) FROM {ref}"
            )
            record("9", name, "fails" if error else "works", detail)

        # Only the token call needs the CA, so each trust and configuration case can stop there.
        cases: tuple[tuple[str, dict[str, object], dict[str, str]], ...] = (
            ("without the CA", {}, {}),
            ("SSL_CERT_FILE", {}, {"SSL_CERT_FILE": str(settings.ca_file)}),
            ("without scope", {"scope": None}, bundle),
            ("without type in the config", {"type": None}, bundle),
            ("ssl.cabundle in the config", {"ssl": {"cabundle": str(settings.ca_file)}}, {}),
        )
        for name, changes, environment in cases:
            with tempfile.TemporaryDirectory() as work_dir:
                case(name, load({"id": 0, "name": name}, work_dir, changes, environment))
        purging = open_session(settings, Login(attach_options=PURGE))
        purging.rows(f"DROP TABLE IF EXISTS {ref}")
        time.sleep(PURGE_TIMEOUT_SECONDS / 2)
        with tempfile.TemporaryDirectory() as work_dir:
            case("REQUESTS_CA_BUNDLE, first append", load({"id": 1, "name": "a"}, work_dir))
            case("second append with a new column", load({"id": 2, "name": "b", "extra": 7}, work_dir))
            session.rows(f"DROP TABLE {ref}")
            case("append after DROP TABLE", load({"id": 3, "name": "c"}, work_dir))
            purging.rows(f"DROP TABLE {ref}")
            time.sleep(PURGE_TIMEOUT_SECONDS / 2)
            case("append after DROP TABLE with PURGE_REQUESTED", load({"id": 4, "name": "d"}, work_dir))
        prefix = f"s3://{BUCKET}/{KEY_PREFIX}/probe_q9"
        folders = sorted({name.split("/")[1] for name in session.files(prefix)})
        record("9", "folders of the dataset in the bucket", "works", folders)


def extensions(settings: ProbeSettings) -> None:
    """Load the iceberg extension from directories with fewer extensions, without automatic installs."""
    for names in (("iceberg",), ("iceberg", "avro"), EXTENSIONS):
        directory = Path(tempfile.mkdtemp())
        try:
            conn = duckdb.connect()
            conn.execute(f"SET extension_directory = '{directory}'")
            conn.execute("SET autoinstall_known_extensions = false; SET autoload_known_extensions = false")
            for name in names:
                conn.execute(f"INSTALL {name}")
            loaded = attempt(
                "extensions",
                f"LOAD iceberg with {', '.join(names)}",
                lambda conn=conn: conn.execute("LOAD iceberg") and "loaded",
            )
            if loaded:
                attempt(
                    "extensions",
                    f"SET ca_cert_file with {', '.join(names)}, httpfs not loaded",
                    lambda conn=conn: conn.execute(ca_statement(settings)) and "set",
                )
        finally:
            shutil.rmtree(directory)
    versions = open_session(settings).rows(
        f"SELECT extension_name, extension_version FROM duckdb_extensions() WHERE extension_name IN {EXTENSIONS} ORDER BY 1"
    )
    record("extensions", "versions", "works", {"duckdb": duckdb.__version__, **dict(versions)})


def s3_secret(settings: ProbeSettings) -> None:
    """Write a table with an S3 secret that misses one option."""
    options = {"REGION": f"'{S3_REGION}'", "URL_STYLE": "'path'", "USE_SSL": "false"}
    with scratch_schema(settings, "probe_s3") as (_, schema):
        for left_out in ("nothing", *options):
            text = "".join(f", {key} {value}" for key, value in options.items() if key != left_out)
            session = open_session(settings, Login(s3_options=text))
            attempt(
                "s3",
                f"S3 secret without {left_out}",
                lambda session=session, name=left_out: session.rows(f"CREATE TABLE {schema}.{name} AS SELECT 1 AS i"),
            )


def types(settings: ProbeSettings) -> None:
    """Write one column of each type that a Polars or DuckDB source can have."""
    with scratch_schema(settings, "probe_types") as (session, schema):
        for number, (name, value) in enumerate(TYPES.items()):
            ref = f"{schema}.t{number}"

            def write(ref: str = ref, name: str = name, value: str = value) -> object:
                session.rows(f"CREATE TABLE {ref} AS SELECT ({value})::{name} AS c")
                return session.rows(f"SELECT typeof(c) FROM {ref}")

            attempt("types", name, write)


def container(settings: ProbeSettings) -> None:
    """Log in from a container, where the name of the issuer is a network alias and not loopback."""
    ca = ca_statement(settings)
    httplib, verify = "SET httpfs_client_implementation = 'httplib'", "SET enable_server_cert_verification = true"
    for case, statements in {
        "default HTTP client": (ca,),
        "httplib, without the CA": (httplib,),
        "httplib and verification, without the CA": (httplib, verify),
        "httplib, verification and ca_cert_file": (httplib, verify, ca),
    }.items():
        attempt(
            "container",
            case,
            lambda sql=statements: len(open_session(settings, Login(settings_sql=sql)).rows("SHOW ALL TABLES")) >= 0,
        )


QUESTIONS: dict[str, Callable[[ProbeSettings], None]] = {
    "1": question_1,
    "2": question_2,
    "3": question_3,
    "4": question_4,
    "5": question_5,
    "6": question_6,
    "7": question_7,
    "8": question_8,
    "9": question_9,
    "extensions": extensions,
    "s3": s3_secret,
    "types": types,
}


def main() -> int:
    """Run the questions that the arguments name, or all of them."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    known = {**QUESTIONS, "container": container}
    names = sys.argv[1:] or list(QUESTIONS)
    if unknown := set(names) - set(known):
        logger.error("Unknown questions %s, choose from %s", sorted(unknown), ", ".join(known))
        return 2
    settings = load_settings()
    for name in names:
        known[name](settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
