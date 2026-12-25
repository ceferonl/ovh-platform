# SPDX-License-Identifier: MPL-2.0
"""Judge what each catalog of the split Gold holds, and what a reader of Gold and the ODS can link."""

import base64
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from functools import partial
from http import HTTPStatus
from pathlib import Path
from threading import BoundedSemaphore
from typing import TYPE_CHECKING

import httpx
import polars as pl
from ps_api import create_app
from ps_bao import KEY_NAME, KEY_VERSION, BaoHmac
from ps_chain import ODS_TABLES, Tables
from ps_checks import pseudonyms
from ps_load import table_names
from ps_places import Content, api_content, postgres_tables, read_place
from ps_results import record, record_check
from ps_scan import KINDS, count_person_ids, find_values, frame_text, person_ids, plant, to_text
from ps_settings import SpikeSettings
from ps_source import SecretValues, secret_values
from ps_split import SplitGold
from ps_split_cdc import split_sources
from ps_split_load import SplitLoader, files_content
from ps_split_storage import CATALOGS, ROUTES, catalog_db, list_files, ods, storage
from ps_treatment import ColumnRule, HmacBatch
from ps_vault import call, vault_client

from etl.silver import RULE_COLUMN
from hr_model.rules import is_active
from seed.generate import REFERENCE_DATE
from srdp.layers import GOLD_SCHEMA, QUARANTINE_SCHEMA, SILVER_SCHEMA, current_rows
from srdp.ods.reader import POOL_SIZE, OdsReader, open_pool
from srdp.ods.tables import checksum

if TYPE_CHECKING:
    from collections.abc import Callable

DATE_KIND = "verzuimdatum"
ALL_KINDS = KINDS | {DATE_KIND}
EXPECTED: dict[str, frozenset[str]] = {
    "werk": ALL_KINDS,
    "gold": frozenset(),
    "identity": frozenset({"naam", "bsn", "persnr"}),
    "sensitive": frozenset({"salaris", "reden", DATE_KIND}),
    "ods": ALL_KINDS,
    "api": ALL_KINDS,
}
_PHASE = "check"
_LOG_PHASE = "scan-logs"
_WERK = "werk"
_GOLD = "gold"
_IDENTITY = "identity"
_EMPLOYEES = "hr_employee"
_PERSON_KEY = "person_key"
_ACTIVE_STATUS = "A"
# These rows were valid before the deletion, so their closed versions are in Gold.
_DELETION_RULES = ("person_deleted", "organisation_deleted")
# For each quarantine table: its id column, and the identity table and column that may not hold that id.
_REJECTED = {
    "hr_person": ("employee_id", "hr_employee_identity", "employee_id"),
    "hr_employment": ("contract_id", "hr_contract_identity", "contract_id"),
    "hr_absence": ("verzuim_id", "hr_absence_identity", "absence_id"),
}
# For each identity table: the parts that hold the other columns of the same versions, as catalog and table.
_VERSIONS = {
    "hr_employee_identity": (("gold", "hr_employee"),),
    "hr_contract_identity": (("gold", "hr_contract"), ("sensitive", "hr_contract_salary")),
    "hr_absence_identity": (("sensitive", "hr_absence"),),
}
_HMAC_PATH = f"transit/hmac/{KEY_NAME}"
_INVENTED_TOKEN = "s.verzonnen"  # noqa: S105 - a token that OpenBao must refuse

type Verdict = tuple[bool, object]


def find_kinds(text: str, secrets: SecretValues) -> dict[str, int]:
    """Count the distinct source values that ``text`` holds, with the ISO dates of the absences.

    Args:
        text: The text to search.
        secrets: The source values to search for.

    Returns:
        The number of values per kind of ``ALL_KINDS``, only for the kinds that occur.
    """
    dates = sum(day in text for day in _absence_days(secrets))
    return find_values(text, secrets) | ({DATE_KIND: dates} if dates else {})


def judge_kinds(text: str, secrets: SecretValues, expected: frozenset[str]) -> tuple[bool, str]:
    """Judge whether a text holds every expected kind of source value, and no other kind.

    Args:
        text: The text of one place.
        secrets: The source values to search for.
        expected: The kinds that the text must hold.

    Returns:
        Whether the text passes, and a detail with kinds and counts only. A text without content fails,
        and so does a search that misses a kind in a copy with planted values.
    """
    if not text.strip():
        return False, "no text"
    found = find_kinds(text, secrets)
    planted = f"{plant(text, secrets)}\n{min(_absence_days(secrets))}"
    control = find_kinds(planted, secrets).keys() == ALL_KINDS
    parts = {
        "found": [f"{kind} {count}" for kind, count in found.items()],
        "missing": sorted(expected - found.keys()),
        "unexpected": sorted(found.keys() - expected),
    }
    detail = "; ".join(f"{name} {', '.join(kinds) or 'nothing'}" for name, kinds in parts.items())
    return control and found.keys() == expected, f"{detail}; planted values {'found' if control else 'missed'}"


def linkable_share(gold: pl.DataFrame, ods: pl.DataFrame) -> float:
    """Return which share of the persons in ``gold`` has a profile that occurs once in both frames.

    Args:
        gold: One row for each person, with only the columns of the profile. It is not empty.
        ods: The same columns for the persons of the ODS.
    """
    unique = [rows.filter(rows.is_unique()) for rows in (gold, ods)]
    return unique[0].join(unique[1], on=gold.columns, how="inner", nulls_equal=True).height / gold.height


def profiles(employees: pl.DataFrame, contracts: pl.DataFrame) -> Tables:
    """Build the three profiles of each active person.

    Args:
        employees: The current employees, with their id or key in ``person``.
        contracts: The current contracts with ``person``, ``day`` and ``moment``, the start of their validity.

    Returns:
        By name of the step, one row for each person with status ``A`` and only the columns of the profile.
    """
    fte = contracts.filter(is_active(REFERENCE_DATE)).group_by("person").agg(pl.col("fte").sum())
    history = contracts.group_by("person").agg(
        pl.col("day").sort().cast(pl.String).str.join(","),
        pl.col("moment").dt.epoch("us").sort().cast(pl.String).str.join(","),
    )
    persons = (
        employees.filter(pl.col("employment_status") == _ACTIVE_STATUS)
        .join(fte, on="person", how="left", validate="1:1")
        .join(history, on="person", how="left", validate="1:1")
        # The lake and Postgres give decimals of another precision.
        .with_columns(pl.col("fte").cast(pl.Float64).round(4))
    )
    base = ("primary_org_unit_id", "fte", "first_start_date")
    return {
        "unit-fte-start": persons.select(base),
        "with-dates": persons.select(*base, "day"),
        "with-moments": persons.select(*base, "moment"),
    }


def judge_rejected(quarantine: Tables, identity: Tables) -> Verdict:
    """Judge whether the ids of the rejected rows stay out of the identity tables.

    Args:
        quarantine: The tables of ``ps_chain.build_quarantine``.
        identity: The identity tables of the split.

    Returns:
        Whether each quarantine table has an id and no identity table holds one, and the counts by table.
        A row that a deletion rejected does not count.
    """
    counts = {}
    for name, (column, table, identifier) in _REJECTED.items():
        rows = quarantine[name].filter(~pl.col(RULE_COLUMN).fill_null("").is_in(_DELETION_RULES))
        # The quarantine holds the ids as delivered, with their spaces.
        ids = set(rows[column].drop_nulls().str.strip_chars()) - {""}
        counts[name] = {"rejected": len(ids), "in_identity": len(ids & set(identity[table][identifier]))}
    filled = all(identity[table].height for _, table, _ in _REJECTED.values())
    return filled and all(found["rejected"] and not found["in_identity"] for found in counts.values()), counts


def judge_versions(parts: SplitGold) -> Verdict:
    """Judge whether ``gold`` and ``sensitive`` hold the same versions as ``identity``, also the closed ones.

    A version is the key with the validity as dates in UTC. Two versions of one key can be equal.

    Args:
        parts: The stored parts of the split gold.

    Returns:
        Whether each table has rows and every version as often as its identity table, and by table the number
        of rows and of versions that only one side has.
    """
    counts = {}
    for name, others in _VERSIONS.items():
        expected = _versions(parts.identity[name])
        for catalog, table in others:
            found = _versions(getattr(parts, catalog)[table])
            differing = (found - expected).total() + (expected - found).total()
            counts[f"{catalog}.{table}"] = {"rows": found.total(), "differing": differing}
    return all(found["rows"] and not found["differing"] for found in counts.values()), counts


def judge_order(loader: SplitLoader, route: str) -> Verdict:
    """Judge whether each current data file of the split is sorted on its first column.

    Returns:
        Whether every table of ``gold``, ``identity`` and ``sensitive`` has a file and all files are sorted,
        and the number of files and sorted files by table. A catalog without tables fails.
    """
    found: dict[str, dict[str, int]] = {}
    passed = True
    for catalog in SplitGold._fields:
        with closing(loader.connect(route, catalog)) as lake:
            tables = table_names(lake, catalog)
            for table in tables:
                files = lake.execute(
                    "SELECT data_file FROM ducklake_list_files('ducklake', ?, schema => ?)", [table, catalog]
                ).fetchall()
                columns = [pl.read_parquet(path).to_series(0) for (path,) in files]
                in_order = sum(not column.is_empty() and column.is_sorted() for column in columns)
                found[f"{catalog}.{table}"] = {"files": len(columns), "sorted": in_order}
        passed &= bool(tables)
    return passed and all(0 < counts["files"] == counts["sorted"] for counts in found.values()), found


def judge_token(http: httpx.Client, pipeline_token: str) -> Verdict:
    """Judge whether OpenBao refuses an HMAC without a valid token.

    The same request with the token of the pipeline must succeed, so that a wrong request is no refusal.

    Returns:
        Whether both requests are refused, and the HTTP status of each request.
    """
    body = {"key_version": KEY_VERSION, "batch_input": [{"input": base64.b64encode(b"persnr:0").decode()}]}
    tokens = {"none": None, "invented": _INVENTED_TOKEN, "pipeline": pipeline_token}
    found = {name: call(http, "POST", _HMAC_PATH, token, body).status for name, token in tokens.items()}
    refused = all(found[name] in (HTTPStatus.BAD_REQUEST, HTTPStatus.FORBIDDEN) for name in ("none", "invented"))
    return refused and found["pipeline"] == HTTPStatus.OK, found


def check_split(spike: SpikeSettings, loader: SplitLoader) -> bool:
    """Check every place of both routes, and the keys against OpenBao.

    Args:
        spike: Settings with the superuser of the lake database and the token of the pipeline.
        loader: Has built both routes with version 1 of the key.

    Returns:
        False if a check fails.
    """
    secrets = secret_values(*split_sources())
    token = spike.required("pipeline_token")
    http = vault_client("kluis")
    checks: dict[str, Callable[[], Verdict]] = {
        "same-keys": partial(_judge_same_keys, loader),
        "hmac-finds-everyone": partial(_judge_everyone, loader, BaoHmac(http, token)),
        "hmac-needs-token": partial(judge_token, http, token),
    }
    outcomes = [_check_route(spike, loader, route, secrets) for route in ROUTES]
    outcomes += [record_check(_PHASE, name, judge) for name, judge in checks.items()]
    return all(outcomes)


def scan_split_logs(log_dir: Path, audit_log: Path, secrets: SecretValues) -> bool:
    """Search every log file for source values in plain text.

    An encoded value is not found. OpenBao gets the HMAC inputs in base64, and ``ps_checks.check_audit`` checks
    that the audit log holds none of those inputs in a readable form.

    Args:
        log_dir: Directory with the logs of the runner, the analyst and the two vaults.
        audit_log: The audit log of ``kluis``.
        secrets: The source values to search for.

    Returns:
        False if a file is empty, cannot be read or holds a source value, or if ``log_dir`` has no file or holds
        a directory that cannot be read.
    """
    try:
        logs = [(str(path.relative_to(log_dir)), path) for path in list_files(log_dir)]
    except OSError as err:
        record(_LOG_PHASE, "log-files", "fails", {"error": type(err).__name__})
        logs = []
    outcomes = [
        record_check(_LOG_PHASE, name, partial(judge_kinds, _read_log(name, path), secrets, frozenset()))
        for name, path in (*logs, (f"openbao-{audit_log.name}", audit_log))
    ]
    return bool(logs) and all(outcomes)


def _absence_days(secrets: SecretValues) -> set[str]:
    return {day.isoformat() for dates in secrets.absences.values() for day in dates if day is not None}


def _read_log(name: str, path: Path) -> str:
    return read_place(name, lambda: Content(path.read_text(errors="replace"))).text


def _check_route(spike: SpikeSettings, loader: SplitLoader, route: str, secrets: SecretValues) -> bool:
    texts = {catalog: _read_catalog(spike, loader, route, catalog) for catalog in CATALOGS}
    checks: dict[str, Callable[[], Verdict]] = {
        f"{catalog}-{place}": partial(judge_kinds, text, secrets, EXPECTED[catalog])
        for catalog, places in texts.items()
        for place, text in places.items()
    }
    ids = person_ids(secrets.employee_ids)
    checks["gold-personid"] = partial(_judge_person_ids, list(texts[_GOLD].values()), texts[_WERK]["tabellen"], ids)
    for place, read in {"ods": partial(_ods_content, loader), "api": partial(_api_content, spike)}.items():
        text = read_place(f"{route}-{place}", partial(read, route)).text
        checks[place] = partial(judge_kinds, text, secrets, EXPECTED[place])
    checks["ods-equal"] = partial(_judge_ods, loader, route)
    checks["order"] = partial(judge_order, loader, route)
    checks["rejected"] = partial(_judge_stored_rejected, loader, route)
    checks["versions"] = partial(_judge_stored_versions, loader, route)
    outcomes = [record_check(_PHASE, f"{route}-{name}", judge) for name, judge in checks.items()]
    share = partial(_measure_shares, loader, route)
    return record_check(_PHASE, f"{route}-linkable-share", share, passed_as="measured") and all(outcomes)


def _read_catalog(spike: SpikeSettings, loader: SplitLoader, route: str, catalog: str) -> dict[str, str]:
    """Return the text of the tables, the files and the database of a catalog. An unreadable place has no text."""
    readers = {
        "tabellen": partial(_tables_content, loader, route, catalog),
        "bestanden": partial(files_content, storage(route, catalog).data_path),
        "catalogus": partial(_database_content, spike, route, catalog),
    }
    return {place: read_place(f"{route}-{catalog}-{place}", read).text for place, read in readers.items()}


def _tables_content(loader: SplitLoader, route: str, catalog: str) -> Content:
    """Return the text of all tables of a catalog. Outside ``werk``, an empty table leaves no text at all."""
    with closing(loader.connect(route, catalog)) as lake:
        schemas = lake.execute(
            "SELECT DISTINCT table_schema FROM information_schema.tables WHERE table_catalog = 'ducklake'"
        ).fetchall()
    frames = [rows for (schema,) in schemas for rows in loader.layer(route, catalog, schema).values()]
    if catalog != _WERK and any(rows.is_empty() for rows in frames):
        return Content("")
    return Content("\n".join(map(frame_text, frames)))


def _database_content(spike: SpikeSettings, route: str, catalog: str) -> Content:
    tables = postgres_tables(catalog_db(spike, route, catalog))
    return Content(to_text([[name, table.columns, table.rows] for name, table in tables.items()]))


def _ods_content(loader: SplitLoader, route: str) -> Content:
    return Content("\n".join(map(frame_text, loader.ods_tables(route, "split").values())))


def _api_content(spike: SpikeSettings, route: str) -> Content:
    pool = open_pool(ods(spike, route, "split"))
    try:
        return api_content(create_app(OdsReader(pool, BoundedSemaphore(POOL_SIZE))))
    finally:
        pool().closeall()


def _versions(rows: pl.DataFrame) -> Counter[tuple[object, ...]]:
    """Count each key with its validity, which ``identity`` holds as moments and the other parts as dates."""
    validity = [
        pl.col(column).dt.convert_time_zone("UTC").dt.date()
        if isinstance(rows.schema[column], pl.Datetime)
        else pl.col(column)
        for column in ("valid_from", "valid_to")
    ]
    return Counter(rows.select(rows.columns[0], *validity, "is_current").iter_rows())


def _judge_person_ids(gold: Sequence[str], werk: str, ids: frozenset[str]) -> Verdict:
    """Judge whether no place of ``gold`` holds a ``personId`` of an employee number, and ``werk`` does."""
    if not all(text.strip() for text in (*gold, werk)):
        return False, "no text"
    text = "\n".join(gold)
    found = {
        "gold": count_person_ids(text, ids),
        "planted": count_person_ids(f"{text}\n{min(ids)}", ids),
        "werk": count_person_ids(werk, ids),
    }
    return not found["gold"] and found["planted"] == 1 and found["werk"] > 0, found


def _judge_ods(loader: SplitLoader, route: str) -> Verdict:
    """Judge whether both ODS databases hold the same rows, without a column with a key."""
    direct, joined = (loader.ods_tables(route, kind) for kind in ("direct", "split"))
    found = {name: _is_same_table(direct[name], joined[name], table.key) for name, table in ODS_TABLES.items()}
    same_tables = direct.keys() == joined.keys() == ODS_TABLES.keys()
    return same_tables and all(found.values()), {"same_tables": same_tables, **found}


def _is_same_table(direct: pl.DataFrame, joined: pl.DataFrame, key: str) -> bool:
    has_key = any(column.endswith("_key") for column in joined.columns)
    if direct.is_empty() or direct.columns != joined.columns or has_key:
        return False
    return checksum(direct, key) == checksum(joined, key)


def _judge_stored_rejected(loader: SplitLoader, route: str) -> Verdict:
    return judge_rejected(loader.layer(route, _WERK, QUARANTINE_SCHEMA), loader.layer(route, _IDENTITY, _IDENTITY))


def _judge_stored_versions(loader: SplitLoader, route: str) -> Verdict:
    return judge_versions(loader.parts(route))


def _measure_shares(loader: SplitLoader, route: str) -> Verdict:
    """Measure the linkable share for each profile. No persons, or another number of them in the ODS, fails."""
    parts, stored = loader.parts(route), loader.ods_tables(route, "split")
    moments = current_rows(parts.identity["hr_contract_identity"]).select("contract_key", "modified_at")
    contracts = current_rows(parts.gold["hr_contract"]).join(moments, on="contract_key", how="left", validate="1:1")
    moment = pl.col("modified_at").dt.convert_time_zone("UTC").alias("moment")
    gold = profiles(
        current_rows(parts.gold[_EMPLOYEES]).with_columns(person=_PERSON_KEY),
        contracts.with_columns(moment, person=_PERSON_KEY, day="valid_from"),
    )
    real = profiles(
        stored[_EMPLOYEES].with_columns(person="employee_id"),
        stored["hr_contract"].with_columns(moment, moment.dt.date().alias("day"), person="employee_id"),
    )
    persons = {len(rows) for rows in (*gold.values(), *real.values())}
    if len(persons) != 1 or 0 in persons:
        return False, {"persons": sorted(persons)}
    shares = {name: round(linkable_share(rows, real[name]), 4) for name, rows in gold.items()}
    return True, {"persons": persons.pop(), **shares}


def _judge_same_keys(loader: SplitLoader) -> Verdict:
    keys = {route: _person_keys(loader, route) for route in ROUTES}
    counts = {route: len(found) for route, found in keys.items()}
    return all(counts.values()) and len(set(keys.values())) == 1, counts


def _judge_everyone(loader: SplitLoader, hmac: HmacBatch) -> Verdict:
    """Judge whether the HMAC of each employee number in silver gives exactly the keys of ``gold``."""
    counts = {}
    passed = True
    for route in ROUTES:
        codes = loader.layer(route, _WERK, SILVER_SCHEMA)["hr_person"]["primaryCode"].struct.field("code")
        found = frozenset(pseudonyms(ColumnRule.PERSNR, codes.unique().to_list(), hmac).values())
        keys = _person_keys(loader, route)
        counts[route] = {"keys": len(keys), "found": len(keys & found), "extra": len(found - keys)}
        passed &= bool(keys) and keys == found
    return passed, counts


def _person_keys(loader: SplitLoader, route: str) -> frozenset[str]:
    return frozenset(loader.layer(route, _GOLD, GOLD_SCHEMA)[_EMPLOYEES][_PERSON_KEY])
