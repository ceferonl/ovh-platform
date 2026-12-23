# SPDX-License-Identifier: MPL-2.0
"""Write synthetic rows to the HR source of the spike."""

from datetime import date
from decimal import Decimal

import psycopg2
from psycopg2.extensions import connection
from psycopg2.extras import execute_values
from pydantic import Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

UNIT_ID = "UNIT-1"
COST_CENTRE = "K1"
MANAGER_ID = "M1"
START = date(2026, 1, 1)
BATCH_SIZE = 500
CONTRACT_COLUMNS = (
    "contract_id", "employee_id", "org_unit_id", "kostenplaats", "contracttype", "fte", "startdatum", "einddatum",
)  # fmt: skip


class SourceSettings(BaseSettings):
    """The password of the HR source, from `HR_SOURCE_PASSWORD`."""

    model_config = SettingsConfigDict(env_prefix="HR_SOURCE_", hide_input_in_errors=True)

    password: Secret[str]


def connect(settings: SourceSettings) -> connection:
    """Open an autocommit connection, so every statement is one source transaction."""
    conn = psycopg2.connect(host="hr-source", dbname="hr", user="hr", password=settings.password.get_secret_value())
    conn.autocommit = True
    return conn


def put_person(conn: connection, employee_id: str, status: str = "A") -> None:
    """Insert a person, or update its status."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO employee VALUES (%s, 'Test', NULL, 'Persoon', %s, now()) "
            "ON CONFLICT (employee_id) DO UPDATE SET status = excluded.status, mutatiedatum = now()",
            (employee_id, status),
        )


def add_contract(conn: connection, contract_id: str, **changes: object) -> None:
    """Insert a valid permanent contract of the manager, with the given columns changed."""
    row = {
        "contract_id": contract_id, "employee_id": MANAGER_ID, "org_unit_id": UNIT_ID, "kostenplaats": COST_CENTRE,
        "contracttype": "V", "fte": Decimal("0.8"), "startdatum": START, "einddatum": None, **changes,
    }  # fmt: skip
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contract VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())",
            [row[column] for column in CONTRACT_COLUMNS],
        )


def set_fte(conn: connection, contract_id: str, fte: Decimal | None) -> None:
    """Update the fte of a contract."""
    with conn.cursor() as cur:
        cur.execute("UPDATE contract SET fte = %s, mutatiedatum = now() WHERE contract_id = %s", (fte, contract_id))


def delete_contract(conn: connection, contract_id: str) -> None:
    """Delete a contract."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM contract WHERE contract_id = %s", (contract_id,))


def load_volume(conn: connection, persons: int, contracts: int, updates: int) -> None:
    """Insert persons and contracts in batches, then update every contract `updates` times."""
    ids = [(f"VC{n:06d}", f"VP{n % persons:06d}") for n in range(contracts)]
    with conn.cursor() as cur:
        execute_values(
            cur,
            "INSERT INTO employee VALUES %s",
            [(f"VP{n:06d}", "Test", None, "Volume", "A") for n in range(persons)],
            template="(%s, %s, %s, %s, %s, now())",
            page_size=BATCH_SIZE,
        )
        execute_values(
            cur,
            "INSERT INTO contract VALUES %s",
            [(contract, person, UNIT_ID, COST_CENTRE, "V", Decimal("0.5"), START, None) for contract, person in ids],
            template="(%s, %s, %s, %s, %s, %s, %s, %s, now())",
            page_size=BATCH_SIZE,
        )
        for step in range(1, updates + 1):
            cur.execute(
                "UPDATE contract SET fte = %s, mutatiedatum = now() WHERE contract_id LIKE 'VC%%'",
                (Decimal("0.5") + Decimal(step) / 10,),
            )


def current_contracts(conn: connection) -> list[tuple[object, ...]]:
    """Return every contract of the source, sorted on its key."""
    columns = ", ".join(CONTRACT_COLUMNS)
    sql = f'SELECT {columns} FROM contract ORDER BY contract_id COLLATE "C"'  # noqa: S608 - fixed names
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()
