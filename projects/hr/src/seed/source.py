# SPDX-License-Identifier: MPL-2.0
"""Create, load, check and change the three HR source tables in Postgres."""

import logging
from datetime import UTC, datetime
from decimal import Decimal

from psycopg2 import sql
from psycopg2.extensions import connection, cursor
from psycopg2.extras import execute_values

from seed.bad_rows import BAD_CONTRACTS, ContractRow
from seed.generate import MUTATION_CONTRACT_ID, SourceTables

logger = logging.getLogger(__name__)

TABLES = ("organisation_unit", "employee", "contract")
MUTATION_FTE_BEFORE = Decimal("0.6")
MUTATION_FTE_AFTER = Decimal("1.0")
CDC_DEMO_EMPLOYEE_ID = "999001"
# Below every pad A cursor, so pad A never loads the demo row.
CDC_DEMO_MUTATED_AT = datetime(2000, 1, 1, tzinfo=UTC)
CDC_STEP_EMPLOYEE_ID = "100050"
CDC_STEP_CONTRACT_ID = "100050-1"
CDC_STEP_SURNAME = "Verbeek"
# Two surnames other than CDC_STEP_SURNAME, so cdc-update still works after a toggle.
CDC_TOGGLE_SURNAMES = ("Hofstra", "Postma")
# The replication role and its publication have the same name.
CDC_ROLE = "hr_cdc"
CDC_PUBLICATION = "hr_cdc"

_DDL = (
    """CREATE TABLE IF NOT EXISTS organisation_unit (
        org_unit_id text PRIMARY KEY,
        naam text NOT NULL,
        afkorting text,
        parent_id text,
        type text NOT NULL,
        kostenplaats text NOT NULL,
        leidinggevende_id text NOT NULL,
        mutatiedatum timestamptz NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS employee (
        employee_id text PRIMARY KEY,
        voornaam text NOT NULL,
        tussenvoegsel text,
        achternaam text NOT NULL,
        status text NOT NULL,
        mutatiedatum timestamptz NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS contract (
        contract_id text PRIMARY KEY,
        employee_id text NOT NULL,
        org_unit_id text NOT NULL,
        kostenplaats text NOT NULL,
        contracttype text NOT NULL,
        fte numeric(5,4),
        startdatum date NOT NULL,
        einddatum date,
        mutatiedatum timestamptz NOT NULL
    )""",
)
_CONTRACT_VALUES = (
    "SELECT employee_id, org_unit_id, kostenplaats, contracttype, fte, startdatum, einddatum "
    "FROM contract WHERE contract_id = %s"
)


class SourceStateError(RuntimeError):
    """The source is not in the state that a command needs."""


def drop_tables(conn: connection) -> None:
    """Delete all rows of the three source tables, then drop the tables, if they exist.

    Logical replication sends no event for a ``DROP TABLE``, so the deletes go first.
    """
    with conn, conn.cursor() as cur:
        for table in TABLES:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
            if cur.fetchone()[0]:
                cur.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))
        cur.execute("DROP TABLE IF EXISTS contract, employee, organisation_unit")
    logger.info("Dropped the source tables.")


def load(conn: connection, tables: SourceTables) -> None:
    """Create the three source tables and load ``tables`` in one transaction.

    Raises:
        SourceStateError: If a source table already holds rows.
    """
    with conn, conn.cursor() as cur:
        _create_tables(cur)
        if (existing := _count_rows(cur)) > 0:
            msg = f"the source tables already hold {existing} rows; run reset first"
            raise SourceStateError(msg)
        _insert(cur, tables)
    logger.info("Loaded %s.", _summary(tables))


def load_if_empty(conn: connection, tables: SourceTables) -> bool:
    """Create the three source tables and load ``tables`` only when they hold no rows.

    Returns:
        True if it loaded the rows, False if the source already held rows.
    """
    with conn, conn.cursor() as cur:
        _create_tables(cur)
        if (existing := _count_rows(cur)) > 0:
            logger.info("The source already holds %s rows, nothing loaded.", existing)
            return False
        _insert(cur, tables)
    logger.info("Loaded %s.", _summary(tables))
    return True


def mutate_fte(conn: connection) -> None:
    """Raise the fte of the demo contract from 0.6 to 1.0.

    Raises:
        SourceStateError: If the demo contract is missing or its fte is not 0.6.
    """
    with conn, conn.cursor() as cur:
        _require_contract_table(cur)
        cur.execute("SELECT fte FROM contract WHERE contract_id = %s", (MUTATION_CONTRACT_ID,))
        row = cur.fetchone()
        if row is None or row[0] != MUTATION_FTE_BEFORE:
            msg = f"contract {MUTATION_CONTRACT_ID} must have fte {MUTATION_FTE_BEFORE}, found {row}"
            raise SourceStateError(msg)
        cur.execute(
            "UPDATE contract SET fte = %s, mutatiedatum = now() WHERE contract_id = %s",
            (MUTATION_FTE_AFTER, MUTATION_CONTRACT_ID),
        )
    logger.info("Set fte %s on contract %s.", MUTATION_FTE_AFTER, MUTATION_CONTRACT_ID)


def inject_bad(conn: connection) -> None:
    """Add the three invalid contracts.

    Raises:
        SourceStateError: If one of them already exists.
    """
    ids = [bad.injected.contract_id for bad in BAD_CONTRACTS]
    with conn, conn.cursor() as cur:
        _require_contract_table(cur)
        cur.execute("SELECT contract_id FROM contract WHERE contract_id = ANY(%s) ORDER BY contract_id", (ids,))
        if existing := [row[0] for row in cur.fetchall()]:
            msg = f"the bad contracts {existing} already exist"
            raise SourceStateError(msg)
        execute_values(
            cur,
            "INSERT INTO contract (contract_id, employee_id, org_unit_id, kostenplaats, contracttype, fte,"
            " startdatum, einddatum, mutatiedatum) VALUES %s",
            [_values(bad.injected) for bad in BAD_CONTRACTS],
            template="(%s, %s, %s, %s, %s, %s, %s, %s, now())",
        )
    logger.info("Injected the bad contracts %s.", ", ".join(ids))


def fix_bad(conn: connection) -> None:
    """Repair the three invalid contracts, so they become valid and active.

    Raises:
        SourceStateError: If one of them is missing or no longer in its injected state.
    """
    with conn, conn.cursor() as cur:
        _require_contract_table(cur)
        for bad in BAD_CONTRACTS:
            cur.execute(_CONTRACT_VALUES, (bad.injected.contract_id,))
            if (found := cur.fetchone()) != _values(bad.injected)[1:]:
                msg = f"contract {bad.injected.contract_id} must be in its injected state, found {found}"
                raise SourceStateError(msg)
        for bad in BAD_CONTRACTS:
            cur.execute(
                "UPDATE contract SET employee_id = %s, org_unit_id = %s, kostenplaats = %s, contracttype = %s,"
                " fte = %s, startdatum = %s, einddatum = %s, mutatiedatum = now() WHERE contract_id = %s",
                (*_values(bad.fixed)[1:], bad.fixed.contract_id),
            )
    logger.info("Fixed the bad contracts.")


def cdc_demo(conn: connection) -> None:
    """Insert, update and delete demo employee ``CDC_DEMO_EMPLOYEE_ID``, each in its own transaction.

    Raises:
        SourceStateError: If ``init`` has not run yet.
    """
    with conn, conn.cursor() as cur:
        _require_table(cur, "employee")
        cur.execute(
            "INSERT INTO employee (employee_id, voornaam, tussenvoegsel, achternaam, status, mutatiedatum)"
            " VALUES (%s, 'Cees', 'van', 'Dijk', 'A', %s)",
            (CDC_DEMO_EMPLOYEE_ID, CDC_DEMO_MUTATED_AT),
        )
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE employee SET achternaam = 'Berg' WHERE employee_id = %s", (CDC_DEMO_EMPLOYEE_ID,))
    with conn, conn.cursor() as cur:
        cur.execute("DELETE FROM employee WHERE employee_id = %s", (CDC_DEMO_EMPLOYEE_ID,))
    logger.info("Inserted, updated and deleted employee %s.", CDC_DEMO_EMPLOYEE_ID)


def cdc_update(conn: connection) -> None:
    """Change the surname of employee ``CDC_STEP_EMPLOYEE_ID`` and keep its ``mutatiedatum``.

    Raises:
        SourceStateError: If the employee is missing or already has the new surname.
    """
    with conn, conn.cursor() as cur:
        _require_table(cur, "employee")
        cur.execute("SELECT achternaam FROM employee WHERE employee_id = %s", (CDC_STEP_EMPLOYEE_ID,))
        row = cur.fetchone()
        if row is None or row[0] == CDC_STEP_SURNAME:
            msg = f"employee {CDC_STEP_EMPLOYEE_ID} must exist without surname {CDC_STEP_SURNAME}, found {row}"
            raise SourceStateError(msg)
        cur.execute(
            "UPDATE employee SET achternaam = %s WHERE employee_id = %s", (CDC_STEP_SURNAME, CDC_STEP_EMPLOYEE_ID)
        )
    logger.info("Set surname %s on employee %s.", CDC_STEP_SURNAME, CDC_STEP_EMPLOYEE_ID)


def cdc_toggle(conn: connection) -> None:
    """Give employee ``CDC_STEP_EMPLOYEE_ID`` the other surname of ``CDC_TOGGLE_SURNAMES`` and keep its ``mutatiedatum``.

    Raises:
        SourceStateError: If the employee is missing.
    """
    first, second = CDC_TOGGLE_SURNAMES
    with conn, conn.cursor() as cur:
        _require_table(cur, "employee")
        cur.execute(
            "UPDATE employee SET achternaam = CASE WHEN achternaam = %s THEN %s ELSE %s END"
            " WHERE employee_id = %s RETURNING achternaam",
            (first, second, first, CDC_STEP_EMPLOYEE_ID),
        )
        row = cur.fetchone()
        if row is None:
            msg = f"employee {CDC_STEP_EMPLOYEE_ID} does not exist"
            raise SourceStateError(msg)
    logger.info("Set surname %s on employee %s.", row[0], CDC_STEP_EMPLOYEE_ID)


def cdc_delete(conn: connection) -> None:
    """Delete employee ``CDC_STEP_EMPLOYEE_ID`` and leave its contract.

    Raises:
        SourceStateError: If the employee or contract ``CDC_STEP_CONTRACT_ID`` is missing.
    """
    with conn, conn.cursor() as cur:
        _require_table(cur, "employee")
        _require_contract_table(cur)
        cur.execute("SELECT count(*) FROM employee WHERE employee_id = %s", (CDC_STEP_EMPLOYEE_ID,))
        if cur.fetchone()[0] == 0:
            msg = f"employee {CDC_STEP_EMPLOYEE_ID} does not exist"
            raise SourceStateError(msg)
        cur.execute("SELECT count(*) FROM contract WHERE contract_id = %s", (CDC_STEP_CONTRACT_ID,))
        if cur.fetchone()[0] == 0:
            msg = f"contract {CDC_STEP_CONTRACT_ID} does not exist"
            raise SourceStateError(msg)
        cur.execute("DELETE FROM employee WHERE employee_id = %s", (CDC_STEP_EMPLOYEE_ID,))
    logger.info("Deleted employee %s and kept contract %s.", CDC_STEP_EMPLOYEE_ID, CDC_STEP_CONTRACT_ID)


def ensure_cdc_publication(conn: connection) -> None:
    """Give role ``CDC_ROLE`` read access to the source and publish the three source tables.

    Run it as the owner of the database and the tables.

    Raises:
        SourceStateError: If the role or a source table does not exist.
    """
    role = sql.Identifier(CDC_ROLE)
    publication = sql.Identifier(CDC_PUBLICATION)
    tables = sql.SQL(", ").join(map(sql.Identifier, TABLES))
    with conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (CDC_ROLE,))
        if cur.fetchone() is None:
            msg = f"role {CDC_ROLE} does not exist, run just padc-apply dev"
            raise SourceStateError(msg)
        for table in TABLES:
            _require_table(cur, table)
        database = sql.Identifier(conn.info.dbname)
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
        cur.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(tables, role))
        cur.execute("SELECT 1 FROM pg_publication WHERE pubname = %s", (CDC_PUBLICATION,))
        statement = (
            "CREATE PUBLICATION {} FOR TABLE {}" if cur.fetchone() is None else "ALTER PUBLICATION {} SET TABLE {}"
        )
        cur.execute(sql.SQL(statement).format(publication, tables))
    logger.info("Published %s in publication %s.", ", ".join(TABLES), CDC_PUBLICATION)


def _create_tables(cur: cursor) -> None:
    """Create the three source tables if they do not exist."""
    for ddl in _DDL:
        cur.execute(ddl)


def _count_rows(cur: cursor) -> int:
    """Return the number of rows in the three source tables together."""
    cur.execute(
        "SELECT (SELECT count(*) FROM organisation_unit) + (SELECT count(*) FROM employee)"
        " + (SELECT count(*) FROM contract)"
    )
    return cur.fetchone()[0]


def _insert(cur: cursor, tables: SourceTables) -> None:
    """Insert the rows of ``tables`` into the three source tables."""
    for table, frame in zip(TABLES, tables, strict=True):
        insert = sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
            sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, frame.columns))
        )
        execute_values(cur, insert, frame.rows())


def _summary(tables: SourceTables) -> str:
    """Return the row count of each table as text."""
    return ", ".join(f"{frame.height} {table} rows" for table, frame in zip(TABLES, tables, strict=True))


def _values(row: ContractRow) -> tuple[object, ...]:
    """Return the column values of ``row`` in table order."""
    return tuple(row.model_dump().values())


def _require_contract_table(cur: cursor) -> None:
    """Fail when ``init`` has not run yet."""
    _require_table(cur, "contract")


def _require_table(cur: cursor, table: str) -> None:
    """Fail when ``init`` has not created ``table`` yet."""
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    if not cur.fetchone()[0]:
        msg = f"the source has no {table} table; run init first"
        raise SourceStateError(msg)
