# SPDX-License-Identifier: MPL-2.0
"""Split the traceable gold into ``gold``, ``identity`` and ``sensitive``, and join the ODS rows back."""

from datetime import date
from enum import StrEnum
from typing import NamedTuple

import polars as pl
from ps_chain import ODS_TABLES, Tables
from ps_treatment import HmacBatch, normalise, pseudonym

from etl.gold import VALIDITY_COLUMNS
from etl.gold_ods import ODS_DROPPED_COLUMNS
from etl.platinum import build_fte_per_ou
from srdp.layers import current_rows


class Part(StrEnum):
    """Where one column of the traceable gold goes."""

    OPEN = "open"
    IDENTITY = "identity"
    SENSITIVE = "sensitive"
    KEY = "key"
    PERSON = "person"
    MANAGER = "manager"
    LOOKUP = "lookup"
    VALIDITY = "validity"


class _Key(NamedTuple):
    table: str
    source: str
    value: pl.Expr
    identifier: str
    key: str
    domain: str


_PERSON = _Key(
    "hr_person_key", "hr_person", pl.col("primaryCode").struct.field("code"), "employee_id", "person_key", "persnr"
)
_CONTRACT = _Key("hr_contract_key", "hr_employment", pl.col("employment_id"), "contract_id", "contract_key", "contract")
_ABSENCE = _Key("hr_absence_key", "hr_absence", pl.col("absence_id"), "absence_id", "absence_key", "verzuim")
_KEYS = (_PERSON, _CONTRACT, _ABSENCE)
_OWN_KEYS = {"hr_employee": _PERSON, "hr_contract": _CONTRACT, "hr_absence": _ABSENCE}
_MANAGER_KEY = "manager_person_key"
# Each current row of the first table needs a current row in the second, and the other way round.
_COUNTERPARTS = (
    ("hr_employee", "hr_employee_identity"),
    ("hr_contract", "hr_contract_identity"),
    ("hr_contract", "hr_contract_salary"),
    ("hr_absence", "hr_absence_identity"),
)


def _assign(part: Part, *columns: str) -> dict[str, Part]:
    return dict.fromkeys(columns, part)


# The order of the columns is the order in the output.
COLUMNS: dict[str, dict[str, Part]] = {
    "hr_employee": {
        "employee_id": Part.KEY,
        "manager_employee_id": Part.MANAGER,
        **_assign(Part.IDENTITY, "given_name", "surname_prefix", "surname", "display_name", "bsn"),
        **_assign(
            Part.OPEN,
            "employment_status",
            "employment_status_source",
            "primary_org_unit_id",
            "first_start_date",
            "last_end_date",
        ),
        **_assign(Part.VALIDITY, *VALIDITY_COLUMNS),
    },
    "hr_contract": {
        "contract_id": Part.KEY,
        "employee_id": Part.PERSON,
        **_assign(
            Part.OPEN,
            "org_unit_id",
            "cost_centre_code",
            "contract_type",
            "fte",
            "fte_total",
            "employer_id",
            "employer_name",
            "start_date",
            "end_date",
        ),
        **_assign(Part.SENSITIVE, "scale", "salary"),
        **_assign(Part.VALIDITY, *VALIDITY_COLUMNS),
    },
    "hr_organisation": {
        **_assign(
            Part.OPEN,
            "org_unit_id",
            "name",
            "short_name",
            "parent_org_unit_id",
            "org_unit_type",
            "hierarchy_level",
            "cost_centre_code",
        ),
        "manager_employee_id": Part.MANAGER,
        **_assign(Part.OPEN, "path", *VALIDITY_COLUMNS),
    },
    "hr_absence": {
        "absence_id": Part.KEY,
        "employee_id": Part.PERSON,
        "bsn": Part.LOOKUP,
        **_assign(Part.SENSITIVE, "start_date", "end_date", "reason"),
        **_assign(Part.VALIDITY, *VALIDITY_COLUMNS),
    },
}


class SplitError(ValueError):
    """The gold cannot be split without loss. The message never holds a value."""


class SplitGold(NamedTuple):
    """The gold tables by level of sensitivity."""

    gold: Tables
    identity: Tables
    sensitive: Tables


def build_keys(silver: Tables, hmac: HmacBatch) -> Tables:
    """Build the key table of persons, contracts and absences.

    Args:
        silver: The tables of ``ps_chain.build_silver``.
        hmac: Returns one digest for each input, in order.

    Returns:
        ``hr_person_key``, ``hr_contract_key`` and ``hr_absence_key``, each with the id and its key,
        one row per id, sorted on the key.

    Raises:
        ps_treatment.HmacError: If ``hmac`` fails.
    """
    return {key.table: _key_table(silver[key.source], key, hmac) for key in _KEYS}


def _key_table(rows: pl.DataFrame, key: _Key, hmac: HmacBatch) -> pl.DataFrame:
    ids = rows.select(key.value.alias(key.identifier)).drop_nulls().unique(maintain_order=True)
    digests = hmac([f"{key.domain}:{normalise(key.domain, value)}" for value in ids[key.identifier]])
    keys = pl.Series(key.key, [pseudonym(key.domain, digest) for digest in digests], dtype=pl.String)
    return ids.with_columns(keys).sort(key.key)


def split_gold(gold: Tables, keys: Tables) -> SplitGold:
    """Replace the ids by keys, and split the columns as ``COLUMNS`` assigns them.

    Args:
        gold: The tables of ``ps_chain.build_gold``.
        keys: The tables of ``build_keys``.

    Returns:
        The three parts, each table sorted on its first column and ``valid_from``.

    Raises:
        SplitError: If the columns differ from ``COLUMNS``, if an id has no key, or if the BSN of a current
            absence differs from the BSN of the current row of the employee.
    """
    _check_columns(gold)
    keyed = {name: _with_keys(name, gold[name], keys) for name in COLUMNS}
    _check_bsn(gold["hr_absence"], gold["hr_employee"])
    employees, contracts, absences = keyed["hr_employee"], keyed["hr_contract"], keyed["hr_absence"]
    return SplitGold(
        gold={
            name: _rows(keyed[name], name, Part.KEY, Part.PERSON, Part.MANAGER, Part.OPEN)
            for name in ("hr_employee", "hr_contract", "hr_organisation")
        },
        identity={
            "hr_employee_identity": _identity(employees, "hr_employee"),
            "hr_contract_identity": _identity(contracts, "hr_contract"),
            "hr_absence_identity": _identity(absences, "hr_absence"),
        },
        sensitive={
            "hr_contract_salary": _rows(contracts, "hr_contract", Part.KEY, Part.SENSITIVE),
            # An absence has no gold table, so its person goes with the sensitive columns.
            "hr_absence": _rows(absences, "hr_absence", Part.KEY, Part.PERSON, Part.SENSITIVE),
        },
    )


def join_ods(parts: SplitGold) -> Tables:
    """Put the real ids back into the current rows of the three parts.

    Args:
        parts: The tables of ``split_gold``.

    Returns:
        The rows of ``ps_chain.ods_rows`` of the unsplit gold, by table name, in any row order.

    Raises:
        SplitError: If a current row has no counterpart, if a contract or absence has no current person,
            or if a manager has no identity.
    """
    current = {name: current_rows(rows).drop(ODS_DROPPED_COLUMNS) for tables in parts for name, rows in tables.items()}
    for name, other in _COUNTERPARTS:
        _check_counterparts(current, name, other)
        _check_counterparts(current, other, name)
    employees = current["hr_employee"].join(current["hr_employee_identity"], on=_PERSON.key, validate="1:1")
    persons = employees.select(_PERSON.key, _PERSON.identifier, "bsn")
    contracts = (
        current["hr_contract"]
        .join(current["hr_contract_identity"], on=_CONTRACT.key, validate="1:1")
        .join(current["hr_contract_salary"], on=_CONTRACT.key, validate="1:1")
    )
    absences = current["hr_absence"].join(current["hr_absence_identity"], on=_ABSENCE.key, validate="1:1")
    managers = parts.identity["hr_employee_identity"].select(
        pl.col(_PERSON.key).alias(_MANAGER_KEY), pl.col(_PERSON.identifier).alias("manager_employee_id")
    )
    rows = {
        "hr_organisation": _with_manager("hr_organisation", current["hr_organisation"], managers.unique()),
        "hr_contract": _with_person("hr_contract", contracts, persons.drop("bsn")),
        "hr_employee": _with_manager("hr_employee", employees, managers.unique()),
        "hr_absence": _with_person("hr_absence", absences, persons),
    }
    return {name: rows[name].select(table.columns) for name, table in ODS_TABLES.items()}


def _check_counterparts(current: Tables, name: str, other: str) -> None:
    """Check that each row of ``name`` has a row in ``other`` with the same key.

    Raises:
        SplitError: If a row has none.
    """
    lonely = current[name].join(current[other], on=current[name].columns[0], how="anti").height
    if lonely:
        msg = f"{name}: {lonely} current row(s) without a row in {other}"
        raise SplitError(msg)


def _with_person(name: str, rows: pl.DataFrame, persons: pl.DataFrame) -> pl.DataFrame:
    """Add the columns of the current person of each row.

    Raises:
        SplitError: If a row has no current person.
    """
    missing = rows.join(persons, on=_PERSON.key, how="anti").height
    if missing:
        msg = f"{name}: {missing} current row(s) without a current person"
        raise SplitError(msg)
    return rows.join(persons, on=_PERSON.key, how="left", validate="m:1")


def _with_manager(name: str, rows: pl.DataFrame, managers: pl.DataFrame) -> pl.DataFrame:
    """Add the employee id of the manager. A row without a manager keeps an empty id.

    Raises:
        SplitError: If a manager has no identity.
    """
    filled = rows.filter(pl.col(_MANAGER_KEY).is_not_null())
    missing = filled.join(managers, on=_MANAGER_KEY, how="anti").height
    if missing:
        msg = f"{name}: {missing} current row(s) with a manager without an identity"
        raise SplitError(msg)
    return rows.join(managers, on=_MANAGER_KEY, how="left", validate="m:1")


def build_platinum(gold: Tables, reference_date: date) -> pl.DataFrame:
    """Build ``platinum.fte_per_ou`` from the gold part, which counts persons by their key.

    Args:
        gold: The ``gold`` tables of ``split_gold``.
        reference_date: Date the active rule refers to.

    Returns:
        The rows of ``etl.platinum.build_fte_per_ou``.
    """
    contracts = gold["hr_contract"].rename({_PERSON.key: _PERSON.identifier})
    return build_fte_per_ou(contracts, gold["hr_organisation"], reference_date)


def _check_columns(gold: Tables) -> None:
    for name in sorted(COLUMNS.keys() | gold.keys()):
        found = set(gold[name].columns) if name in gold else set()
        expected = set(COLUMNS.get(name, {}))
        if found != expected:
            unknown = ", ".join(sorted(found - expected)) or "none"
            missing = ", ".join(sorted(expected - found)) or "none"
            msg = f"{name}: columns differ from the assignment: unknown {unknown}; missing {missing}"
            raise SplitError(msg)


def _with_keys(name: str, rows: pl.DataFrame, keys: Tables) -> pl.DataFrame:
    """Add the key of every id column, and sort on the own key of the table.

    Raises:
        SplitError: If a filled id has no key.
    """
    for column, part in COLUMNS[name].items():
        if part is Part.KEY:
            key, target = _OWN_KEYS[name], _OWN_KEYS[name].key
        elif part is Part.PERSON:
            key, target = _PERSON, _PERSON.key
        elif part is Part.MANAGER:
            key, target = _PERSON, _MANAGER_KEY
        else:
            continue
        found = keys[key.table].rename({key.identifier: column, key.key: target})
        rows = rows.join(found, on=column, how="left", validate="m:1", maintain_order="left")
        missing = rows.filter(pl.col(column).is_not_null() & pl.col(target).is_null()).height
        if missing:
            msg = f"{name}.{column}: no key for {missing} value(s)"
            raise SplitError(msg)
    first = _OWN_KEYS[name].key if name in _OWN_KEYS else next(iter(COLUMNS[name]))
    # Sort before the validity columns become dates, so that versions of one day keep their order.
    return rows.sort(first, "valid_from")


def _check_bsn(absences: pl.DataFrame, employees: pl.DataFrame) -> None:
    """Check that the BSN of each current absence can be taken from the current row of the employee.

    Raises:
        SplitError: If a BSN differs or is empty, or if the employee has no current row.
    """
    persons = employees.filter(pl.col("is_current")).select("employee_id", pl.col("bsn").alias("person_bsn"))
    current = absences.filter(pl.col("is_current")).join(persons, on="employee_id", how="left", validate="m:1")
    differing = current.filter((pl.col("bsn") != pl.col("person_bsn")).fill_null(value=True)).height
    if differing:
        msg = f"hr_absence.bsn: {differing} current row(s) differ from the BSN of the employee"
        raise SplitError(msg)


def _columns(name: str, *parts: Part) -> list[str]:
    return [column for column, part in COLUMNS[name].items() if part in parts]


def _target(column: str, part: Part) -> str:
    """Return the output name of a column that is not in the identity part."""
    match part:
        case Part.KEY:
            return {key.identifier: key.key for key in _KEYS}[column]
        case Part.PERSON:
            return _PERSON.key
        case Part.MANAGER:
            return _MANAGER_KEY
        case _:
            return column


def _dated(column: str) -> pl.Expr:
    if column == "is_current":
        return pl.col(column)
    return pl.col(column).dt.convert_time_zone("UTC").dt.date()


def _rows(rows: pl.DataFrame, name: str, *parts: Part) -> pl.DataFrame:
    """Return the columns of the given parts, with keys for ids and the validity as dates."""
    selected = [_target(column, part) for column, part in COLUMNS[name].items() if part in parts]
    dated = [_dated(column) for column in _columns(name, Part.VALIDITY) if column != "modified_at"]
    return rows.select(*selected, *dated)


def _identity(rows: pl.DataFrame, name: str) -> pl.DataFrame:
    """Return the key, the real id, the identity columns and the exact validity."""
    key = _OWN_KEYS[name]
    return rows.select(key.key, key.identifier, *_columns(name, Part.IDENTITY), *_columns(name, Part.VALIDITY))
