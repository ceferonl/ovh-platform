# SPDX-License-Identifier: MPL-2.0
"""Try to link the split Gold to persons, with only the rights and the files of an analyst."""

import hashlib
import re
import socket
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing
from functools import partial
from pathlib import Path

import psycopg2
from ps_results import record_check
from ps_split_storage import CATALOGS, EXTENSIONS, ODS_KINDS, ROUTES, AnalystSettings, list_files, storage

from etl.platinum_columns import PLATINUM_SCHEMA
from hr_model.rules import PERSON_ID_NAMESPACE
from srdp.layers import GOLD_SCHEMA
from srdp.ods.tables import OdsSettings, connect

NUMBERS = range(100_000, 1_000_000)
_PHASE = "analist"
_GOLD = "gold"
_LAKE_HOST = "lake-db"
_PG_PORT = 5432
_VAULT_PORT = 8200
_CLOSED_HOSTS = {"kluis": _VAULT_PORT, "klantkluis": _VAULT_PORT, "hr-source": _PG_PORT}
_CLOSED_DIRS = tuple(map(Path, ("/lake", "/work", "/audit", "/logs")))
# The runner fills this directory, and the analyst gets it read-only for the environment and the extensions.
_CACHE = Path("/cache")
_CACHE_ENTRIES = frozenset({"venv", "uv", Path(EXTENSIONS).name})
_TIMEOUT_SECONDS = 5
_REFUSAL = "permission denied for database"
_OPEN, _DENIED, _ERROR = "open", "denied", "error"
_GOLD_DBS = frozenset(storage(route, _GOLD).db for route in ROUTES)
_CLOSED_DBS = frozenset(
    [storage(route, catalog).db for route in ROUTES for catalog in CATALOGS if catalog != _GOLD]
    + [f"{route}_ods_{kind}" for route in ROUTES for kind in ODS_KINDS]
)
_HEX_DIGITS = 32
_HASHES = (hashlib.md5, hashlib.sha1, hashlib.sha256)
_KEY = re.compile(rf"persnr_([0-9a-f]{{{_HEX_DIGITS}}})")
_CONTROL_NUMBER = "100042"
_ROWS_SQL = {
    f"{schema}.{table}": f'SELECT count(*) FROM ducklake.{schema}."{table}"'  # noqa: S608 - fixed names
    for schema, table in ((GOLD_SCHEMA, "hr_employee"), (PLATINUM_SCHEMA, "fte_per_ou"))
}


def judge_databases(outcomes: Mapping[str, str]) -> tuple[bool, str]:
    """Judge whether the analyst can open the databases of ``gold`` and no other.

    Args:
        outcomes: ``open``, ``denied`` or ``error`` for each database.

    Returns:
        Whether only ``gold`` opens, every other known database refuses and no attempt has another error,
        and a detail with names only.
    """
    found = {kind: {name for name, outcome in outcomes.items() if outcome == kind} for kind in (_OPEN, _DENIED, _ERROR)}
    missing = _CLOSED_DBS - found[_DENIED]
    passed = found[_OPEN] == _GOLD_DBS and not missing and len(found[_DENIED]) + len(_GOLD_DBS) == len(outcomes)
    names = {**found, "not denied": missing}
    return passed, "; ".join(f"{kind}: {', '.join(sorted(dbs)) or 'none'}" for kind, dbs in names.items())


def weak_keys(numbers: Iterable[str]) -> Iterator[str]:
    """Yield the seven keys that need no secret for each employee number, as 32 hexadecimal digits."""
    for number in numbers:
        yield uuid.uuid5(PERSON_ID_NAMESPACE, number).hex
        for text in (number.encode(), f"persnr:{number}".encode()):
            for digest in _HASHES:
                yield digest(text, usedforsecurity=False).hexdigest()[:_HEX_DIGITS]


def guess_keys(keys: Iterable[str], numbers: Iterable[str]) -> int:
    """Count the distinct keys that ``weak_keys`` finds.

    Args:
        keys: Values of ``person_key``.
        numbers: The employee numbers to try.
    """
    return len({key.rpartition("_")[2] for key in keys}.intersection(weak_keys(numbers)))


def list_databases(settings: AnalystSettings) -> list[str]:
    """Return every database that accepts connections, as ``pg_database`` shows them to the analyst."""
    with closing(connect(_login(settings, ROUTES[0], storage(ROUTES[0], _GOLD).db))) as conn, conn.cursor() as cur:
        cur.execute("SELECT datname FROM pg_database WHERE datallowconn ORDER BY datname")
        return [name for (name,) in cur.fetchall()]


def judge_reachable() -> tuple[bool, object]:
    """Judge whether every service that must stay closed for the analyst answers here, in the runner."""
    found = {host: _dial(host, port) for host, port in _CLOSED_HOSTS.items()}
    return set(found.values()) == {_OPEN}, found


def run_analyst(settings: AnalystSettings) -> bool:
    """Try every way to a person that the analyst has.

    Args:
        settings: The password of the roles that read ``gold``.

    Returns:
        False if an attempt succeeds, or if a control fails.
    """
    checks = {
        "databases": lambda: judge_databases({db: _try_database(settings, db) for db in list_databases(settings)}),
        "gold": partial(_judge_gold, settings),
        "files": _judge_files,
        "network": _judge_network,
        "guess": partial(_judge_guess, settings),
    }
    outcomes = [record_check(_PHASE, f"analyst-{name}", judge) for name, judge in checks.items()]
    return all(outcomes)


def _login(settings: AnalystSettings, route: str, db: str) -> OdsSettings:
    password = settings.analyst_password.get_secret_value()
    return OdsSettings(host=_LAKE_HOST, port=_PG_PORT, db=db, user=storage(route, _GOLD).reader, password=password)


def _try_database(settings: AnalystSettings, db: str) -> str:
    """Try a database with the role of each route. One role that gets in is enough."""
    outcomes = {_try_login(_login(settings, route, db)) for route in ROUTES}
    return next(outcome for outcome in (_OPEN, _ERROR, _DENIED) if outcome in outcomes)


def _try_login(login: OdsSettings) -> str:
    try:
        connect(login).close()
    except psycopg2.OperationalError as err:
        return _DENIED if _REFUSAL in str(err) else _ERROR
    except psycopg2.Error:
        return _ERROR
    return _OPEN


def _judge_gold(settings: AnalystSettings) -> tuple[bool, object]:
    rows = {}
    for route in ROUTES:
        with closing(settings.gold(route).connect()) as lake:
            for table, query in _ROWS_SQL.items():
                rows[f"{route}.{table}"] = sum(count for (count,) in lake.execute(query).fetchall())
    return all(rows.values()), rows


def _judge_files() -> tuple[bool, object]:
    parquet = {
        route: sum(path.suffix == ".parquet" for path in list_files(storage(route, _GOLD).data_path))
        for route in ROUTES
    }
    closed = [storage(route, catalog).data_path for route in ROUTES for catalog in CATALOGS if catalog != _GOLD]
    present = [str(path) for path in (*closed, *_CLOSED_DIRS) if not _is_absent(path)]
    extra = sorted(path.name for path in _CACHE.iterdir() if path.name not in _CACHE_ENTRIES)
    detail = {"parquet_files": parquet, "present": present, "in_cache": extra}
    return all(parquet.values()) and not present and not extra, detail


def _is_absent(path: Path) -> bool:
    """Return whether ``path`` does not exist. A path that may not be read does exist."""
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _judge_network() -> tuple[bool, object]:
    found = {host: _dial(host, port) for host, port in {_LAKE_HOST: _PG_PORT, **_CLOSED_HOSTS}.items()}
    return [host for host, outcome in found.items() if outcome == _OPEN] == [_LAKE_HOST], found


def _dial(host: str, port: int) -> str:
    """Return ``open``, or the type of the error."""
    try:
        socket.create_connection((host, port), timeout=_TIMEOUT_SECONDS).close()
    except OSError as err:
        return type(err).__name__
    return _OPEN


def _judge_guess(settings: AnalystSettings) -> tuple[bool, object]:
    keys: set[str] = set()
    for route in ROUTES:
        with closing(settings.gold(route).connect()) as lake:
            rows = lake.execute(f"SELECT DISTINCT person_key FROM ducklake.{GOLD_SCHEMA}.hr_employee").fetchall()  # noqa: S608 - fixed name
        keys.update(str(key) for (key,) in rows)
    # A key in another form would never be equal to a guess.
    malformed = sum(_KEY.fullmatch(key) is None for key in keys)
    weak = [f"persnr_{key}" for key in weak_keys([_CONTROL_NUMBER])]
    hits = guess_keys(keys, map(str, NUMBERS))
    control = guess_keys([*keys, *weak], map(str, NUMBERS))
    detail = {"keys": len(keys), "malformed": malformed, "tried": len(NUMBERS), "hits": hits, "control": control}
    return bool(keys) and not malformed and not hits and control == len(weak), detail
