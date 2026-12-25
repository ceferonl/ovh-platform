# SPDX-License-Identifier: MPL-2.0
"""Judge what the runs hold, and check the rights and the audit log of OpenBao."""

import base64
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple

import httpx
import polars as pl
from ps_bao import KEY_NAME, BaoHmac
from ps_chain import Tables
from ps_load import UNTREATED_RUN
from ps_places import AUDIT_LOG, LAKE_LAYERS, PERSON_ID_PLACES, AbsenceRow, Place, PlaceReader, absence_rows
from ps_results import record
from ps_scan import (
    KINDS,
    count_person_ids,
    count_real_dates,
    count_real_moments,
    find_values,
    holds_pseudonym,
    person_ids,
    plant,
)
from ps_settings import SpikeSettings
from ps_source import SecretValues, build_changes, build_source, secret_values, source_moments
from ps_treatment import ColumnRule, HmacBatch, normalise, pseudonym
from ps_vault import call, token_policies, vault_client
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from etl.silver import RULE_COLUMN
from hr_model.rules import is_active
from seed.generate import REFERENCE_DATE
from srdp.layers import GOLD_SCHEMA, SILVER_SCHEMA, current_rows

TREATED_RUN = "pseudo"
_PHASE = "check"
_KEY_PATH = f"transit/keys/{KEY_NAME}"
_HMAC_PATH = f"transit/hmac/{KEY_NAME}"
_AUDIT_HASH = "hmac-sha256:"
_NO_UNIT = "none"
# The only moment column that may be empty: the current version of a row has no end.
_OPEN_END = "valid_to"


class AuditSummary(NamedTuple):
    """The number of HMAC requests, and the number of times that the log does not show a hashed input."""

    calls: int
    readable_inputs: int


class _AuditModel(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)


class _AuditItem(_AuditModel):
    input: str = ""


class _AuditData(_AuditModel):
    batch_input: list[_AuditItem] = []


class _AuditRequest(_AuditModel):
    path: str = ""
    data: _AuditData | None = None
    original_data: _AuditData | None = None


class _AuditEntry(_AuditModel):
    type: str
    request: _AuditRequest = _AuditRequest()


class _Cursor(BaseModel):
    """The cursor of one table. A field that is missing or new makes the state unreadable."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    initial_value: JsonValue
    last_value: JsonValue
    start_value: JsonValue
    unique_hashes: list[str]


class _Resource(BaseModel):
    incremental: dict[str, dict[str, JsonValue]] = {}


class _StateSource(BaseModel):
    resources: dict[str, _Resource] = {}


class _State(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    # The first state in the work directory is from before the first load, and has no sources.
    sources: dict[str, _StateSource] = {}


def judge_place(place: Place, run: str, secrets: SecretValues) -> tuple[bool, str]:
    """Judge whether a place holds the source values that it must or must not hold.

    A place without expected kinds must be clean in every run. A clean place only passes
    if the scan finds all kinds in a copy of the text with planted values. A place with
    expected kinds must also hold a full pseudonym in a run with pseudonyms.

    Args:
        place: The place to judge.
        run: ``UNTREATED_RUN``, or a run with pseudonyms.
        secrets: The source values to search for.

    Returns:
        Whether the place passes, and a detail with kinds and counts only.
    """
    if not place.text.strip():
        return False, "no text"
    found = find_values(place.text, secrets)
    if run == UNTREATED_RUN and place.expect_in_bron:
        missing = sorted(place.expect_in_bron - found.keys())
        return not missing, f"found {_counts(found)}; missing {', '.join(missing) or 'nothing'}"
    control = find_values(plant(place.text, secrets), secrets).keys() == KINDS
    detail = f"found {_counts(found)}; planted values {'found' if control else 'missed'}"
    if not place.expect_in_bron:
        return not found and control, detail
    treated = holds_pseudonym(place.text)
    return not found and control and treated, f"{detail}; pseudonyms {'found' if treated else 'missed'}"


def judge_dates(place: Place, run: str, real: Mapping[str, tuple[date, date | None]]) -> tuple[bool, str]:
    """Judge whether the absences of a place hold the dates of their source rows.

    Args:
        place: A place with ``absences``.
        run: ``UNTREATED_RUN``, where every row must hold a real date, or a run that may hold none.
        real: The dates of the source rows, by the absence key of this run.

    Returns:
        Whether the place passes, and a detail with counts only. No rows, a row without a
        source row, or a value that is not a plain date fails in every run.
    """
    rows = place.absences or ()
    unlinked = sum(key not in real for key, _, _ in rows)
    undated = sum(type(start) is not date or type(end) not in (date, type(None)) for _, start, end in rows)
    if not rows or unlinked or undated:
        return False, f"{len(rows)} rows, {unlinked} without a source row, {undated} without plain dates"
    count = count_real_dates(rows, real)
    return count == (len(rows) if run == UNTREATED_RUN else 0), f"{count} of {len(rows)} rows hold a source date"


def judge_moments(place: Place, run: str, real: Mapping[str, frozenset[datetime]]) -> tuple[bool, str]:
    """Judge whether the absences of a place hold the ``mutatiedatum`` of their source rows.

    Args:
        place: A place with ``moments``.
        run: ``UNTREATED_RUN``, where every moment must be real, or a run that may hold none.
        real: The moments of the source rows, by the absence key of this run.

    Returns:
        Whether the place passes, and a detail with counts only. No rows, a row without a
        source row, a row without a moment, or a value that is not a moment with a time zone
        fails in every run.
    """
    rows = place.moments or ()
    unlinked = sum(key not in real for key, _ in rows)
    odd = sum(not _has_plain_moments(moments) for _, moments in rows)
    if not rows or unlinked or odd:
        return False, f"{len(rows)} rows, {unlinked} without a source row, {odd} without plain moments"
    total = sum(moment is not None for _, moments in rows for moment in moments.values())
    count = count_real_moments(rows, real)
    return count == (total if run == UNTREATED_RUN else 0), f"{count} of {total} moments are a source moment"


def judge_person_ids(place: Place, run: str, real: frozenset[str], own: frozenset[str]) -> tuple[bool, str]:
    """Judge whether a place holds a ``personId`` that leads back to an employee number.

    Args:
        place: The place to judge.
        run: ``UNTREATED_RUN``, or a run with pseudonyms.
        real: The ``personId`` of each employee number in the source.
        own: The ``personId`` of each pseudonym of those numbers.

    Returns:
        Whether the place passes, and a detail with counts only. In ``PERSON_ID_PLACES``, and only
        there, the run without treatment must hold one of ``real``, and the other run one of ``own``.
        A run with pseudonyms may hold none of ``real``, and the search must find a planted one.
    """
    if not place.text.strip():
        return False, "no text"
    found, treated = count_person_ids(place.text, real), count_person_ids(place.text, own)
    control = count_person_ids(f"{place.text}\n{min(real)}", real) > 0
    expected = place.name in PERSON_ID_PLACES
    if run == UNTREATED_RUN:
        passed = (found > 0) is expected
    else:
        passed = not found and (treated > 0) is expected
    detail = f"{found} from an employee number, {treated} from a pseudonym"
    return passed and control, f"{detail}; planted id {'found' if control else 'missed'}"


def judge_states(states: Sequence[str]) -> tuple[bool, str]:
    """Judge whether the states of dlt hold a hash of a source row.

    dlt hashes the row before the treatment and without a key, so a reader can try values until the hash is equal.

    Returns:
        Whether no cursor holds a hash, and a detail with counts only. No cursor, or a state in
        another format, fails.
    """
    try:
        cursors = [
            _Cursor.model_validate(cursor)
            for state in states
            for source in _State.model_validate_json(state).sources.values()
            for resource in source.resources.values()
            for cursor in resource.incremental.values()
        ]
    except ValidationError:
        return False, "a state has an unknown format"
    hashes = sum(len(cursor.unique_hashes) for cursor in cursors)
    return bool(cursors) and not hashes, f"{hashes} row hashes in {len(cursors)} cursors"


def audit_summary(lines: Iterable[str]) -> AuditSummary:
    """Count the HMAC requests in the audit log, and the inputs that are readable.

    A request without any input counts as one readable input, because it does not show that the input is hashed.

    Raises:
        pydantic.ValidationError: If a line is not an audit entry.
    """
    calls = readable = 0
    for line in lines:
        entry = _AuditEntry.model_validate_json(line)
        if entry.request.path != _HMAC_PATH:
            continue
        calls += entry.type == "request"
        copies = [data.batch_input for data in (entry.request.data, entry.request.original_data) if data]
        for items in copies or [[]]:
            readable += sum(not item.input.startswith(_AUDIT_HASH) for item in items) if items else 1
    return AuditSummary(calls, readable)


def pseudonyms(domain: str, values: Sequence[str], hmac: HmacBatch) -> dict[str, str]:
    """Return the pseudonym of each value in one domain."""
    digests = hmac([f"{domain}:{normalise(domain, value)}" for value in values])
    return {value: pseudonym(domain, digest) for value, digest in zip(values, digests, strict=True)}


def record_equal(name: str, bron: Mapping[str, object], pseudo: Mapping[str, object]) -> bool:
    """Record whether both runs have the same numbers. No numbers, or only zeros, fail."""
    outcome = "ok" if any(bron.values()) and bron == pseudo else "fails"
    return record(_PHASE, name, outcome, {UNTREATED_RUN: bron, TREATED_RUN: pseudo})


def row_counts(tables: Tables) -> dict[str, int]:
    """Count the rows per table, without the tables of dlt itself."""
    return {name: rows.height for name, rows in tables.items() if not name.startswith("_dlt")}


def rejected_counts(silver: Tables) -> dict[str, int]:
    """Count the rejected rows as ``<table>.<rule>``."""
    return {
        f"{name}.{rule}": count
        for name, rows in silver.items()
        if RULE_COLUMN in rows.columns
        for rule, count in rows.group_by(RULE_COLUMN).len().sort(RULE_COLUMN).rows()
    }


def fte_by_employee(contracts: pl.DataFrame, reference_date: date) -> pl.DataFrame:
    """Return ``employee_id`` and the ``fte`` of all active contracts together."""
    active = current_rows(contracts).filter(is_active(reference_date))
    return active.group_by("employee_id").agg(pl.col("fte").sum())


def unit_totals(gold: Tables, reference_date: date) -> dict[str, dict[str, float]]:
    """Return the number of persons and their total fte per primary unit."""
    persons = current_rows(gold["hr_employee"]).join(
        fte_by_employee(gold["hr_contract"], reference_date), on="employee_id", how="left"
    )
    unit = pl.col("primary_org_unit_id").fill_null(_NO_UNIT).alias("unit")
    totals = persons.group_by(unit).agg(pl.len().alias("persons"), pl.col("fte").sum().cast(pl.Float64).round(4))
    return {name: {"persons": count, "fte": fte} for name, count, fte in totals.sort("unit").rows()}


def absent_people(absences: pl.DataFrame) -> tuple[int, int]:
    """Return the number of employees with an absence, and the number of absences without an employee."""
    people = absences["employee_id"]
    return people.drop_nulls().n_unique(), people.null_count()


def durations(rows: Iterable[AbsenceRow]) -> dict[str, int | None]:
    """Return the days between start and end per absence, or None for an open absence."""
    return {key: None if end is None else (end - start).days for key, start, end in rows}


def check_links(bron: pl.DataFrame, pseudo: pl.DataFrame) -> bool:
    """Check that the gold absences of each run reach as many employees as the generator gave an absence."""
    absences = pl.concat([source.absences for source in (build_source(), build_changes())])
    generated = len({normalise(ColumnRule.BSN, bsn) for bsn in absences["bsn"]})
    linked = {UNTREATED_RUN: absent_people(bron), TREATED_RUN: absent_people(pseudo)}
    detail = {"generator": generated} | {
        run: {"people": people, "unlinked": unlinked} for run, (people, unlinked) in linked.items()
    }
    passed = set(linked.values()) == {(generated, 0)}
    return record(_PHASE, "absent-people", "ok" if passed else "fails", detail)


def check_durations(bron: pl.DataFrame, pseudo: pl.DataFrame, hmac: HmacBatch) -> bool:
    """Check that each gold absence lasts as many days in both runs."""
    plain, shifted = (durations(absence_rows([rows])) for rows in (bron, pseudo))
    keys = pseudonyms(ColumnRule.ABSENCE_ID, list(plain), hmac)
    equal = bool(plain) and {keys[key]: days for key, days in plain.items()} == shifted
    return record(_PHASE, "absence-durations", "ok" if equal else "fails", {"absences": len(shifted)})


def salary_differences(bron: pl.DataFrame, pseudo: pl.DataFrame) -> dict[str, float]:
    """Return by how many percent the average salary per scale differs from the source."""
    means = [
        dict(current_rows(rows).group_by("scale").agg(pl.col("salary").cast(pl.Float64).mean()).sort("scale").rows())
        for rows in (bron, pseudo)
    ]
    return {scale: round((means[1][scale] / mean - 1) * 100, 1) for scale, mean in means[0].items()}


def incremental_keys(state: str) -> dict[str, list[str]]:
    """Return the names of the keys that a dlt state holds per resource with a cursor."""
    return {
        name: sorted({key for cursor in resource.incremental.values() for key in cursor})
        for source in _State.model_validate_json(state).sources.values()
        for name, resource in source.resources.items()
        if resource.incremental
    }


def check_rights(http: httpx.Client, pipeline_token: str, admin_token: str) -> bool:
    """Check that the pipeline token can compute an HMAC, and can neither read nor change the key.

    The admin token must be able to read the key, so that a wrong path does not count as a refusal.

    Args:
        http: Client of ``kluis``.
        pipeline_token: The token of the pipeline.
        admin_token: The root token of ``kluis``.

    Returns:
        False if a status differs.
    """
    value = base64.b64encode(f"{ColumnRule.PERSNR}:0".encode()).decode()
    requests = {
        "hmac": ("POST", _HMAC_PATH, {"batch_input": [{"input": value}]}, HTTPStatus.OK),
        "export": ("GET", f"transit/export/hmac-key/{KEY_NAME}", None, HTTPStatus.FORBIDDEN),
        "backup": ("GET", f"transit/backup/{KEY_NAME}", None, HTTPStatus.FORBIDDEN),
        "read": ("GET", _KEY_PATH, None, HTTPStatus.FORBIDDEN),
        "config": ("POST", f"{_KEY_PATH}/config", {"exportable": False}, HTTPStatus.FORBIDDEN),
        "rotate": ("POST", f"{_KEY_PATH}/rotate", {}, HTTPStatus.FORBIDDEN),
    }
    found = {
        name: call(http, method, path, pipeline_token, body).status
        for name, (method, path, body, _) in requests.items()
    }
    wanted = {name: status for name, (*_, status) in requests.items()}
    found["admin-read"] = call(http, "GET", _KEY_PATH, admin_token).status
    wanted["admin-read"] = HTTPStatus.OK
    return record(_PHASE, "pipeline-rights", "ok" if found == wanted else "fails", found)


def check_audit(path: Path) -> bool:
    """Check that the audit log holds HMAC requests, and no readable input. An unknown format fails."""
    try:
        with path.open() as lines:
            summary = audit_summary(lines)
    except (OSError, ValidationError) as err:
        return record(_PHASE, "audit-log", "fails", {"error": type(err).__name__})
    passed = summary.calls > 0 and summary.readable_inputs == 0
    return record(_PHASE, "audit-log", "ok" if passed else "fails", summary._asdict())


def scan_logs(log_dir: Path, audit_log: Path, secrets: SecretValues) -> bool:
    """Search every log file for source values.

    Args:
        log_dir: Directory with the logs of the runner and the two vaults.
        audit_log: The audit log of ``kluis``.
        secrets: The source values to search for.

    Returns:
        False if a file is empty or holds a source value, or if there is no file.
    """
    logs = {str(path.relative_to(log_dir)): path for path in sorted(log_dir.rglob("*")) if path.is_file()}
    passed = bool(logs)
    for name, path in {**logs, audit_log.name: audit_log}.items():
        text = path.read_text(errors="replace") if path.exists() else ""
        passed &= _record_verdict("scan-logs", name, judge_place(Place(name, text, frozenset()), TREATED_RUN, secrets))
    return passed


def check_runs(settings: SpikeSettings) -> bool:
    """Check both runs against each other and the source, and check the rights and the audit log of OpenBao.

    Args:
        settings: Settings with all tokens of both vaults.

    Returns:
        False if a check fails.
    """
    http = vault_client("kluis")
    hmac = BaoHmac(http, settings.required("pipeline_token"))
    reader = PlaceReader(settings)
    outcomes = [
        # First, because the next checks also compute HMACs, and those say nothing about the loads.
        check_audit(AUDIT_LOG),
        _check_places(reader, hmac),
        _check_chain(reader, hmac),
        check_rights(http, settings.required("pipeline_token"), settings.required("kluis_token")),
        _check_state_hashes(reader),
        record(_PHASE, "dlt-state-keys", "measured", incremental_keys(reader.dlt_states(TREATED_RUN)[-1])),
        _measure_seal_token(settings),
    ]
    return all(outcomes)


def _has_plain_moments(moments: Mapping[str, object]) -> bool:
    """Return whether a row has a moment, and each value is one with a time zone. Only the end may be empty."""
    filled = {name: moment for name, moment in moments.items() if name != _OPEN_END or moment is not None}
    return bool(filled) and all(
        isinstance(moment, datetime) and moment.utcoffset() is not None for moment in filled.values()
    )


def _counts(found: Mapping[str, int]) -> str:
    return ", ".join(f"{kind} {count}" for kind, count in found.items()) or "nothing"


def _record_verdict(phase: str, name: str, verdict: tuple[bool, str]) -> bool:
    passed, detail = verdict
    return record(phase, name, "ok" if passed else "fails", detail)


def _check_places(reader: PlaceReader, hmac: HmacBatch) -> bool:
    """Search every place of both runs."""
    sources = build_source(), build_changes()
    secrets, moments = secret_values(*sources), source_moments(*sources)
    real_ids = person_ids(secrets.employee_ids)
    own_ids = person_ids(pseudonyms(ColumnRule.PERSNR, sorted(secrets.employee_ids), hmac).values())
    keys = {
        UNTREATED_RUN: {key: key for key in secrets.absences},
        TREATED_RUN: pseudonyms(ColumnRule.ABSENCE_ID, list(secrets.absences), hmac),
    }
    passed = True
    for run, names in keys.items():
        run_dates = {names[key]: dates for key, dates in secrets.absences.items()}
        run_moments = {names[key]: found for key, found in moments.items()}
        for place in reader.read_places(run):
            verdicts = {"": judge_place(place, run, secrets)}
            if place.absences is not None:
                verdicts["-dates"] = judge_dates(place, run, run_dates)
            if place.moments is not None:
                verdicts["-moments"] = judge_moments(place, run, run_moments)
            verdicts["-personid"] = judge_person_ids(place, run, real_ids, own_ids)
            for suffix, verdict in verdicts.items():
                passed &= _record_verdict(_PHASE, f"{run}-{place.name}{suffix}", verdict)
    return passed


def _check_state_hashes(reader: PlaceReader) -> bool:
    """Check every state of the treated run, in bronze and in the work directory of dlt."""
    passed = True
    for place, states in (
        ("bronze", reader.dlt_states(TREATED_RUN)),
        ("werkmap", reader.workdir_states(TREATED_RUN)),
    ):
        name = f"{TREATED_RUN}-dlt-state-hashes-{place}"
        passed &= _record_verdict(_PHASE, name, judge_states(states))
    return passed


def _check_chain(reader: PlaceReader, hmac: HmacBatch) -> bool:
    """Compare the rows, the links and the numbers of both runs."""
    bron, pseudo = (
        {layer: reader.tables(run, layer) for layer in (*LAKE_LAYERS, "ods")} for run in (UNTREATED_RUN, TREATED_RUN)
    )
    passed = True
    for layer, tables in bron.items():
        passed &= record_equal(f"rows-{layer}", row_counts(tables), row_counts(pseudo[layer]))
    passed &= record_equal("rejected", rejected_counts(bron[SILVER_SCHEMA]), rejected_counts(pseudo[SILVER_SCHEMA]))
    gold = bron[GOLD_SCHEMA], pseudo[GOLD_SCHEMA]
    passed &= record_equal("units", *(unit_totals(tables, REFERENCE_DATE) for tables in gold))
    absences = [tables["hr_absence"] for tables in gold]
    passed &= check_links(*absences)
    passed &= check_durations(*absences, hmac)
    differences = salary_differences(*(tables["hr_contract"] for tables in gold))
    record(_PHASE, "salary-difference-percent", "measured", differences)
    return passed


def _measure_seal_token(settings: SpikeSettings) -> bool:
    policies = token_policies(
        vault_client("klantkluis"), settings.required("klant_token"), settings.required("seal_accessor")
    )
    return record(_PHASE, "seal-token-policies", "measured", policies)
