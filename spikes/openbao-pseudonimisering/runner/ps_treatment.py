# SPDX-License-Identifier: MPL-2.0
"""Treat every source column of a page: keep, drop, pseudonymise or replace it, without I/O."""

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import partial
from typing import NamedTuple

type Row = Mapping[str, object]
type HmacBatch = Callable[[Sequence[str]], list[bytes]]

_PSEUDONYM_BYTES = 16
_NUMBER_BYTES = 8
_BSN_DIGITS = 9
_CONTRACT_ID = re.compile(r"([^-]+)-(\d+)")
_MIN_SHIFT_WEEKS = 4
_SHIFT_WEEKS = 23

# Invented scales: minimum and maximum in whole euros.
SCALES: dict[str, tuple[int, int]] = {
    "S1": (2400, 3100),
    "S2": (2900, 3900),
    "S3": (3600, 4900),
    "S4": (4600, 6300),
    "S5": (5900, 8000),
}
FIRST_NAMES: tuple[str, ...] = (
    "Alvi", "Brenno", "Zefro", "Dunja", "Elvo", "Quilan", "Tavik", "Hedda", "Ivo", "Jorun",
    "Kesi", "Lorin", "Vessa", "Nalo", "Orla", "Ketra", "Runa", "Sverre", "Tove", "Nerin",
)  # fmt: skip
PREFIXES: tuple[str, ...] = ("op", "aan", "uit", "bij", "onder")
SURNAMES: tuple[str, ...] = (
    "Abelhof", "Berkendaal", "Cromveld", "Duinroos", "Elzenga", "Fluitman", "Grasmeer", "Heidekamp", "Irisveld",
    "Juniper", "Kiezelaar", "Lindschot", "Mosveen", "Nevelink", "Ooiman", "Peppelaar", "Rietgors", "Sparreboom",
    "Tijmstra", "Vlierhout",
)  # fmt: skip


class ColumnRule(StrEnum):
    """The treatment of one source column."""

    KEEP = "keep"
    DROP = "drop"
    PERSNR = "persnr"
    BSN = "bsn"
    ABSENCE_ID = "verzuim"
    CONTRACT_ID = "contract_id"
    NAME = "naam"
    SALARY = "salaris"
    SHIFT = "verschuiving"


def _keep(*columns: str) -> dict[str, ColumnRule]:
    return dict.fromkeys(columns, ColumnRule.KEEP)


TREATMENTS: dict[str, dict[str, ColumnRule]] = {
    "organisation_unit": {
        **_keep("org_unit_id", "naam", "afkorting", "parent_id", "type", "kostenplaats", "mutatiedatum"),
        "leidinggevende_id": ColumnRule.PERSNR,
    },
    "employee": {
        **_keep("status", "mutatiedatum"),
        "employee_id": ColumnRule.PERSNR,
        "bsn": ColumnRule.BSN,
        "voornaam": ColumnRule.NAME,
        "tussenvoegsel": ColumnRule.NAME,
        "achternaam": ColumnRule.NAME,
    },
    "contract": {
        **_keep(
            "org_unit_id", "kostenplaats", "contracttype", "fte", "startdatum", "einddatum", "mutatiedatum", "schaal"
        ),
        "contract_id": ColumnRule.CONTRACT_ID,
        "employee_id": ColumnRule.PERSNR,
        "salaris": ColumnRule.SALARY,
    },
    "verzuim": {
        "verzuim_id": ColumnRule.ABSENCE_ID,
        "bsn": ColumnRule.BSN,
        "startdatum": ColumnRule.SHIFT,
        "einddatum": ColumnRule.SHIFT,
        "mutatiedatum": ColumnRule.SHIFT,
        "reden": ColumnRule.DROP,
    },
}
_NAME_LISTS = {"voornaam": FIRST_NAMES, "tussenvoegsel": PREFIXES, "achternaam": SURNAMES}


class HmacError(Exception):
    """A batch of HMAC inputs failed."""

    def __init__(self, reason: str, failed: tuple[int, ...]) -> None:
        """Store the reason and the positions of the failed inputs.

        Args:
            reason: Why the batch failed, without any input value.
            failed: Positions in the offered list. Empty if the whole batch failed.
        """
        super().__init__(reason)
        self.reason = reason
        self.failed = failed


class TreatmentError(ValueError):
    """A page cannot be treated. The message never holds a source value."""


class _Cell(NamedTuple):
    """One output value that waits for the HMAC of ``source``."""

    row: int
    column: str
    source: str
    derive: Callable[[bytes], object]


def normalise(domain: str, value: str) -> str:
    """Strip spaces, and pad a ``bsn`` with leading zeros to nine digits. A blank value becomes ``""``."""
    stripped = value.strip()
    if domain == ColumnRule.BSN and stripped:
        return stripped.zfill(_BSN_DIGITS)
    return stripped


def pseudonym(domain: str, digest: bytes) -> str:
    """Return the domain with the first 128 bits of the digest in hexadecimal."""
    return f"{domain}_{digest[:_PSEUDONYM_BYTES].hex()}"


def treat_page(table: str, rows: Sequence[Row], hmac: HmacBatch) -> list[dict[str, object]]:
    """Treat all columns of a page with one call to ``hmac``.

    Args:
        table: A key of ``TREATMENTS``.
        rows: The source rows of the page.
        hmac: Returns one digest for each input, in order. Equal inputs are offered once.

    Returns:
        The treated rows, without the dropped columns.

    Raises:
        TreatmentError: If the table, a column, a scale or a value type is unknown, or if ``hmac`` fails.
    """
    _check_columns(table, rows)
    _check_scales(table, rows)
    treated: list[dict[str, object]] = []
    cells: list[_Cell] = []
    for index, row in enumerate(rows):
        out: dict[str, object] = {}
        for column, value in row.items():
            rule = TREATMENTS[table][column]
            if rule is ColumnRule.DROP:
                continue
            if rule is ColumnRule.KEEP or value is None:
                out[column] = value
            elif isinstance(value, str) and not value.strip():
                out[column] = ""
            else:
                source, derive = _derivation(table, column, row)
                cells.append(_Cell(index, column, source, derive))
                out[column] = None
        treated.append(out)
    digests = _digests(table, cells, hmac)
    for cell in cells:
        treated[cell.row][cell.column] = cell.derive(digests[cell.source])
    return treated


def _check_columns(table: str, rows: Sequence[Row]) -> None:
    if table not in TREATMENTS:
        msg = f"{table}: no treatment for this table"
        raise TreatmentError(msg)
    unknown = sorted({column for row in rows for column in row} - TREATMENTS[table].keys())
    if unknown:
        msg = f"{table}: no treatment for column(s) {', '.join(unknown)}"
        raise TreatmentError(msg)


def _check_scales(table: str, rows: Sequence[Row]) -> None:
    if ColumnRule.SALARY not in TREATMENTS[table].values():
        return
    unknown = sum(row.get("salaris") is not None and row.get("schaal") not in SCALES for row in rows)
    if unknown:
        msg = f"{table}.schaal: unknown scale for {unknown} value(s)"
        raise TreatmentError(msg)


def _digests(table: str, cells: Sequence[_Cell], hmac: HmacBatch) -> dict[str, bytes]:
    """Call ``hmac`` once with the unique inputs of the cells."""
    sources = list(dict.fromkeys(cell.source for cell in cells))
    if not sources:
        return {}
    try:
        return dict(zip(sources, hmac(sources), strict=True))
    except HmacError as err:
        failed = {sources[position] for position in err.failed} or set(sources)
        columns = ", ".join(sorted({cell.column for cell in cells if cell.source in failed}))
        msg = f"{table}: HMAC failed for column(s) {columns}: {len(failed)} value(s), {err.reason}"
        raise TreatmentError(msg) from err


def _text(row: Row, column: str, domain: str) -> str:
    """Return the normalised value of a column, or ``""`` if it is empty."""
    value = row.get(column)
    return "" if value is None else normalise(domain, str(value))


def _number(digest: bytes) -> int:
    return int.from_bytes(digest[:_NUMBER_BYTES])


def _derivation(table: str, column: str, row: Row) -> tuple[str, Callable[[bytes], object]]:
    """Return the HMAC input of a filled value, and the function that turns the digest into the output."""
    rule = TREATMENTS[table][column]
    match rule:
        case ColumnRule.PERSNR | ColumnRule.BSN | ColumnRule.ABSENCE_ID:
            return f"{rule}:{_text(row, column, rule)}", partial(pseudonym, rule)
        case ColumnRule.CONTRACT_ID:
            return _contract_derivation(_text(row, column, rule))
        case ColumnRule.NAME:
            persnr = _text(row, "employee_id", ColumnRule.PERSNR)
            source = f"{rule}:{column}:{persnr}:{_text(row, column, rule).casefold()}"
            return source, partial(_pick_name, _NAME_LISTS[column])
        case ColumnRule.SALARY:
            return _salary_derivation(table, column, row)
        case _:
            return _shift_derivation(table, column, row)


def _contract_derivation(contract_id: str) -> tuple[str, Callable[[bytes], object]]:
    match = _CONTRACT_ID.fullmatch(contract_id)
    number, suffix = (match[1], f"-{match[2]}") if match else (contract_id, "")
    domain = ColumnRule.PERSNR
    return f"{domain}:{normalise(domain, number)}", lambda digest: pseudonym(domain, digest) + suffix


def _pick_name(names: tuple[str, ...], digest: bytes) -> str:
    return names[_number(digest) % len(names)]


def _salary_derivation(table: str, column: str, row: Row) -> tuple[str, Callable[[bytes], object]]:
    amount = row[column]
    if not isinstance(amount, Decimal | float | int):
        msg = f"{table}.{column}: expected a number, got {type(amount).__name__}"
        raise TreatmentError(msg)
    contract_id = _text(row, "contract_id", ColumnRule.CONTRACT_ID)
    low, high = SCALES[str(row["schaal"])]
    source = f"{ColumnRule.SALARY}:{contract_id}:{amount:.2f}"
    return source, lambda digest: Decimal(low + _number(digest) % (high - low + 1))


def _shift_derivation(table: str, column: str, row: Row) -> tuple[str, Callable[[bytes], object]]:
    """Shift a date by the fixed number of weeks of the person, or of the absence if it has no BSN."""
    day = row[column]
    if not isinstance(day, date):
        msg = f"{table}.{column}: expected a date, got {type(day).__name__}"
        raise TreatmentError(msg)
    person = _text(row, "bsn", ColumnRule.BSN)
    person = person or f"{ColumnRule.ABSENCE_ID}:{_text(row, 'verzuim_id', ColumnRule.ABSENCE_ID)}"
    return f"{ColumnRule.SHIFT}:{person}", lambda digest: day + _shift(digest)


def _shift(digest: bytes) -> timedelta:
    """Return 4 to 26 whole weeks, forward or backward."""
    step = _number(digest) % (2 * _SHIFT_WEEKS)
    weeks = _MIN_SHIFT_WEEKS + step % _SHIFT_WEEKS
    return timedelta(weeks=-weeks if step >= _SHIFT_WEEKS else weeks)
