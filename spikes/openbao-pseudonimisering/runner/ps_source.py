# SPDX-License-Identifier: MPL-2.0
"""Build the synthetic HR source of the spike, and write it to Postgres."""

import logging
import random
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count
from typing import NamedTuple

import polars as pl
from ps_treatment import SCALES
from psycopg2 import sql
from psycopg2.extensions import connection, cursor
from psycopg2.extras import execute_values

from seed.bad_rows import BAD_CONTRACTS
from seed.generate import CONTRACT_SCHEMA, EMPLOYEE_SCHEMA, ORG_UNIT_SCHEMA, SourceTables, generate
from seed.source import load

logger = logging.getLogger(__name__)

TABLES = ("organisation_unit", "employee", "contract", "verzuim")

_SEED = 380
_BAD_AT = datetime(2026, 12, 1, tzinfo=UTC)
_CHANGED_AT = datetime(2026, 12, 2, tzinfo=UTC)
_BAD_EMPLOYEE_ID = "100201"
_BAD_EMPLOYEE_STATUS = "X"
_CHANGED_EMPLOYEE_ID = "100050"
_CHANGED_CONTRACT_ID = "100050-1"

# A made-up word is the prefix of its kind and four syllables, so all words are equally long.
_SYLLABLES = tuple(consonant + vowel for consonant in "bkmz" for vowel in "aiou")
_SYLLABLES_PER_WORD = 4
_FIRST_NAME_PREFIX = "qy"
_SURNAME_PREFIX = "xu"
_REASON_PREFIX = "jy"
_ID_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ID_LENGTH = 4

_ELEVEN_WEIGHTS = (9, 8, 7, 6, 5, 4, 3, 2, -1)
_BSN_DIGITS = len(_ELEVEN_WEIGHTS)
_LEADING_ZERO_EVERY = 5
_CENTS = Decimal("0.37")

_ABSENCE_ROWS = 120
_ABSENTEE_EVERY = 3
_SPACED_BSN_EVERY = 10
_OPEN_ABSENCE_EVERY = 9
_ABSENCE_FROM = date(2025, 1, 1)
_ABSENCE_START_DAYS = 660
_ABSENCE_MAX_DAYS = 30
_MUTATION_HOUR = 8

_EMPLOYEE_SCHEMA = pl.Schema({**EMPLOYEE_SCHEMA, "bsn": pl.String})
_CONTRACT_SCHEMA = pl.Schema({**CONTRACT_SCHEMA, "salaris": pl.Decimal(10, 2), "schaal": pl.String})
_ABSENCE_SCHEMA = pl.Schema({
    "verzuim_id": pl.String, "bsn": pl.String, "startdatum": pl.Date, "einddatum": pl.Date,
    "mutatiedatum": pl.Datetime("us", "UTC"), "reden": pl.String,
})  # fmt: skip

_ADD_COLUMNS = (
    "ALTER TABLE employee ADD COLUMN bsn text",
    "ALTER TABLE contract ADD COLUMN schaal text, ADD COLUMN salaris numeric(10,2)",
)
_CREATE_ABSENCE = """CREATE TABLE verzuim (
    verzuim_id text PRIMARY KEY,
    bsn text NOT NULL,
    startdatum date NOT NULL,
    einddatum date,
    mutatiedatum timestamptz NOT NULL,
    reden text NOT NULL
)"""


class SpikeSource(NamedTuple):
    """The four source tables with all their columns, in the order of ``TABLES``."""

    organisation_units: pl.DataFrame
    employees: pl.DataFrame
    contracts: pl.DataFrame
    absences: pl.DataFrame


class SecretValues(NamedTuple):
    """The source values that must not be readable after pseudonymisation."""

    names: frozenset[str]
    reasons: frozenset[str]
    bsns: frozenset[str]
    employee_ids: frozenset[str]
    salaries: frozenset[str]
    absences: dict[str, tuple[date, date | None]]


def build_source() -> SpikeSource:
    """Build the source tables, including the rows that the pipeline must reject."""
    rng = random.Random(_SEED)  # noqa: S311 - synthetic data, not security
    generated = generate()
    employees = _employees(generated.employees, rng)
    contracts = _contracts(generated.contracts, rng)
    return SpikeSource(
        generated.organisation_units,
        pl.DataFrame(employees, schema=_EMPLOYEE_SCHEMA),
        pl.DataFrame(contracts, schema=_CONTRACT_SCHEMA),
        pl.DataFrame(_absences(employees, rng), schema=_ABSENCE_SCHEMA),
    )


def build_changes() -> SpikeSource:
    """Build one new surname, one new salary and one new absence, with a later ``mutatiedatum``."""
    built = build_source()
    (employee,) = built.employees.filter(employee_id=_CHANGED_EMPLOYEE_ID).to_dicts()
    (contract,) = built.contracts.filter(contract_id=_CHANGED_CONTRACT_ID).to_dicts()
    surname = _word(_SURNAME_PREFIX, built.employees.height)
    low, high = SCALES[contract["schaal"]]
    salary = low + (int(contract["salaris"]) - low + 1) % (high - low) + _CENTS
    absence = {
        "verzuim_id": _absence_id(built.absences.height),
        "bsn": employee["bsn"],
        "startdatum": _CHANGED_AT.date(),
        "einddatum": None,
        "mutatiedatum": _CHANGED_AT,
        "reden": _word(_REASON_PREFIX, built.absences.height),
    }
    employee |= {"achternaam": _styled(surname, employee["achternaam"]), "mutatiedatum": _CHANGED_AT}
    contract |= {"salaris": salary, "mutatiedatum": _CHANGED_AT}
    return SpikeSource(
        pl.DataFrame(schema=ORG_UNIT_SCHEMA),
        pl.DataFrame([employee], schema=_EMPLOYEE_SCHEMA),
        pl.DataFrame([contract], schema=_CONTRACT_SCHEMA),
        pl.DataFrame([absence], schema=_ABSENCE_SCHEMA),
    )


def secret_values(*sources: SpikeSource) -> SecretValues:
    """Collect the secret values of the sources, with names, reasons and BSNs without outer spaces."""
    employees = pl.concat([source.employees for source in sources])
    contracts = pl.concat([source.contracts for source in sources])
    absences = pl.concat([source.absences for source in sources])
    managers = pl.concat([source.organisation_units for source in sources])["leidinggevende_id"]
    bsns = {bsn.strip() for bsn in (*employees["bsn"], *absences["bsn"])}
    return SecretValues(
        names=frozenset(name.strip() for name in (*employees["voornaam"], *employees["achternaam"])),
        reasons=frozenset(reason.strip() for reason in absences["reden"]),
        bsns=frozenset(bsns | {bsn.zfill(_BSN_DIGITS) for bsn in bsns} | {bsn.removeprefix("0") for bsn in bsns}),
        employee_ids=frozenset((*employees["employee_id"], *contracts["employee_id"], *managers)),
        salaries=frozenset(str(salary) for salary in contracts["salaris"].drop_nulls()),
        absences={row["verzuim_id"]: (row["startdatum"], row["einddatum"]) for row in absences.to_dicts()},
    )


def source_moments(*sources: SpikeSource) -> dict[str, frozenset[datetime]]:
    """Return every ``mutatiedatum`` of each absence, by ``verzuim_id``."""
    rows = [row for source in sources for row in source.absences.select("verzuim_id", "mutatiedatum").rows()]
    return {key: frozenset(moment for other, moment in rows if other == key) for key, _ in rows}


def split_source(source: SpikeSource) -> tuple[SourceTables, SpikeSource]:
    """Split the source into the rows that ``seed.source.load`` writes and the rows that the spike adds.

    Returns:
        The generated rows with the base columns, and the rejected rows with all absences.
    """
    added = pl.col("mutatiedatum") == _BAD_AT
    base = SourceTables(
        source.organisation_units,
        source.employees.filter(~added).select(EMPLOYEE_SCHEMA.names()),
        source.contracts.filter(~added).select(CONTRACT_SCHEMA.names()),
    )
    extra = SpikeSource(
        source.organisation_units.clear(),
        source.employees.filter(added),
        source.contracts.filter(added),
        source.absences,
    )
    return base, extra


def load_source(conn: connection, source: SpikeSource) -> None:
    """Load ``source`` into an empty database.

    Raises:
        seed.source.SourceStateError: If a source table already holds rows.
    """
    base, extra = split_source(source)
    load(conn, base)
    with conn, conn.cursor() as cur:
        for statement in (*_ADD_COLUMNS, _CREATE_ABSENCE):
            cur.execute(statement)
        execute_values(
            cur,
            "UPDATE employee SET bsn = new.bsn FROM (VALUES %s) AS new (id, bsn) WHERE employee_id = new.id",
            source.employees.select("employee_id", "bsn").rows(),
        )
        execute_values(
            cur,
            "UPDATE contract SET schaal = new.schaal, salaris = new.salaris"
            " FROM (VALUES %s) AS new (id, schaal, salaris) WHERE contract_id = new.id",
            source.contracts.select("contract_id", "schaal", "salaris").rows(),
        )
        _insert(cur, "employee", extra.employees)
        _insert(cur, "contract", extra.contracts)
        _insert(cur, "verzuim", extra.absences)
    logger.info(
        "Added %s employees, %s contracts and %s absences.",
        extra.employees.height,
        extra.contracts.height,
        extra.absences.height,
    )


def apply_changes(conn: connection, changes: SpikeSource) -> None:
    """Write the changed surnames and salaries, and add the new absences, in one transaction."""
    with conn, conn.cursor() as cur:
        for row in changes.employees.to_dicts():
            cur.execute(
                "UPDATE employee SET achternaam = %s, mutatiedatum = %s WHERE employee_id = %s",
                (row["achternaam"], row["mutatiedatum"], row["employee_id"]),
            )
        for row in changes.contracts.to_dicts():
            cur.execute(
                "UPDATE contract SET salaris = %s, mutatiedatum = %s WHERE contract_id = %s",
                (row["salaris"], row["mutatiedatum"], row["contract_id"]),
            )
        _insert(cur, "verzuim", changes.absences)
    logger.info(
        "Changed %s employees and %s contracts, added %s absences.",
        changes.employees.height,
        changes.contracts.height,
        changes.absences.height,
    )


def _insert(cur: cursor, table: str, frame: pl.DataFrame) -> None:
    insert = sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, frame.columns))
    )
    execute_values(cur, insert, frame.rows())


def _word(prefix: str, number: int) -> str:
    """Return the made-up word of one kind for ``number``."""
    base = len(_SYLLABLES)
    return prefix + "".join(_SYLLABLES[number // base**place % base] for place in range(_SYLLABLES_PER_WORD))


def _styled(word: str, original: str) -> str:
    """Give ``word`` the outer spaces and the capitals of ``original``."""
    core = original.strip()
    return original.replace(core, word.upper() if core.isupper() else word.title())


def _absence_id(number: int) -> str:
    base = len(_ID_LETTERS)
    return "VZ-" + "".join(_ID_LETTERS[number // base**place % base] for place in reversed(range(_ID_LENGTH)))


def _bsns(rng: random.Random) -> Iterator[str]:
    """Yield unique BSNs that fail the eleven test. Every fifth one starts with one zero."""
    seen: set[str] = set()
    for index in count():
        lowest = 10 ** (_BSN_DIGITS - (2 if index % _LEADING_ZERO_EVERY == 0 else 1))
        while True:
            bsn = str(rng.randrange(lowest, lowest * 10)).zfill(_BSN_DIGITS)
            total = sum(weight * int(digit) for weight, digit in zip(_ELEVEN_WEIGHTS, bsn, strict=True))
            if total % 11 and bsn not in seen:
                break
        seen.add(bsn)
        yield bsn


def _employees(generated: pl.DataFrame, rng: random.Random) -> list[dict[str, object]]:
    """Replace the names, add a BSN, and append the employee with an unknown status."""
    bad = {
        "employee_id": _BAD_EMPLOYEE_ID,
        "voornaam": "-",
        "tussenvoegsel": None,
        "achternaam": "-",
        "status": _BAD_EMPLOYEE_STATUS,
        "mutatiedatum": _BAD_AT,
    }
    rows = [*generated.to_dicts(), bad]
    return [
        row
        | {
            "voornaam": _styled(_word(_FIRST_NAME_PREFIX, number), str(row["voornaam"])),
            "achternaam": _styled(_word(_SURNAME_PREFIX, number), str(row["achternaam"])),
            "bsn": bsn,
        }
        for number, (row, bsn) in enumerate(zip(rows, _bsns(rng), strict=False))
    ]


def _contracts(generated: pl.DataFrame, rng: random.Random) -> list[dict[str, object]]:
    """Append the rejected contracts, and give every contract a scale and a salary."""
    bad = [
        row.injected.model_dump()
        | {"fte": None if row.injected.fte is None else float(row.injected.fte), "mutatiedatum": _BAD_AT}
        for row in BAD_CONTRACTS
    ]
    rows = []
    for row in (*generated.to_dicts(), *bad):
        scale = rng.choice(tuple(SCALES))
        rows.append(row | {"salaris": rng.randrange(*SCALES[scale]) + _CENTS, "schaal": scale})
    return rows


def _absences(employees: list[dict[str, object]], rng: random.Random) -> list[dict[str, object]]:
    """Plan the absences of a third of the employees, some with a dirty BSN, and one that ends too early."""
    absentees = [str(row["bsn"]) for row in employees[:-1:_ABSENTEE_EVERY]]
    rows = []
    for number in range(_ABSENCE_ROWS):
        bsn = absentees[number % len(absentees)]
        if number % _SPACED_BSN_EVERY == 0:
            bsn = f" {bsn} "
        elif number % 2 == 0:
            bsn = bsn.removeprefix("0")
        start = _ABSENCE_FROM + timedelta(days=rng.randrange(_ABSENCE_START_DAYS))
        end = start + timedelta(days=rng.randrange(1, _ABSENCE_MAX_DAYS))
        rows.append(_absence(number, bsn, start, None if number % _OPEN_ABSENCE_EVERY == 0 else end))
    start = _ABSENCE_FROM + timedelta(days=_ABSENCE_START_DAYS)
    rejected = _absence(_ABSENCE_ROWS, absentees[0], start, start - timedelta(days=1))
    return [*rows, rejected | {"mutatiedatum": _BAD_AT}]


def _absence(number: int, bsn: str, start: date, end: date | None) -> dict[str, object]:
    return {
        "verzuim_id": _absence_id(number),
        "bsn": bsn,
        "startdatum": start,
        "einddatum": end,
        "mutatiedatum": datetime(start.year, start.month, start.day, _MUTATION_HOUR, tzinfo=UTC),
        "reden": _word(_REASON_PREFIX, number),
    }
