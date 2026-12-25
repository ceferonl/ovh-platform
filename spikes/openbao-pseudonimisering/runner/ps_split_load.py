# SPDX-License-Identifier: MPL-2.0
"""Load bronze, build and split gold over the catalogs of a route, and rotate the HMAC key."""

import statistics
import time
from contextlib import closing
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

import polars as pl
from duckdb import DuckDBPyConnection
from ps_bao import KEY_NAME, BaoHmac
from ps_chain import ODS_TABLES, Tables, build_gold, build_quarantine, build_silver, ods_rows, project_rows
from ps_ingest import ingest, keep_page, make_pipeline, postgres_pages
from ps_load import table_names, write_tables
from ps_places import Content, postgres_tables, read_place
from ps_results import record
from ps_scan import frame_text, to_text
from ps_settings import SpikeSettings
from ps_split import SplitGold, build_keys, build_platinum, join_ods, split_gold
from ps_split_cdc import bronze_changes, build_cdc_silver, change_messages, split_sources
from ps_split_storage import CATALOGS, SplitSettings, catalog_db, list_files, ods, storage
from ps_treatment import HmacBatch
from ps_vault import VaultError, call, vault_client

from etl.gold import GOLD_SCHEMA
from etl.ingest import BRONZE_DATASET
from etl.ods import connect
from etl.platinum import build_fte_per_ou
from etl.platinum_columns import PLATINUM_SCHEMA
from etl.quarantine import QUARANTINE_SCHEMA
from etl.silver import SILVER_SCHEMA
from seed.generate import REFERENCE_DATE
from srdp.io.lake_dlt import dlt_destination

STEPS = ("keys", "gold", "ods-direct", "split", "write", "platinum", "ods-split")
BUILDS = 3
# A moment in the future makes every snapshot expire except the current one.
EXPIRE_SQL = (
    "CALL ducklake_expire_snapshots('ducklake', older_than => now()::TIMESTAMP + INTERVAL 1 DAY)",
    "CALL ducklake_cleanup_old_files('ducklake', cleanup_all => true)",
)
_WERK = "werk"
_GOLD = "gold"
_PLATINUM_TABLE = "fte_per_ou"
_WORKDIR = Path("/work/split")
_ROTATED_ROUTE = "batch"
_ROTATED_VERSION = 2
_KEY_COLUMNS = ("person_key", "contract_key")


class SplitLoader:
    """Loads, builds and reads the catalogs and the ODS databases of the routes."""

    def __init__(self, spike: SpikeSettings, settings: SplitSettings) -> None:
        """Store the settings.

        Args:
            spike: Settings with the source Postgres and the superuser of the lake database.
            settings: The passwords of the catalog roles.
        """
        self._spike = spike
        self._settings = settings

    def load_batch(self) -> None:
        """Load the new source rows into bronze of the batch route with dlt, unchanged."""
        destination = dlt_destination(self._settings.catalog("batch", _WERK, writer=True)).destination
        pipeline = make_pipeline("split", destination, _WORKDIR)
        ingest(pipeline, postgres_pages(self._spike.source_dsn()), keep_page).raise_on_failed_jobs()

    def load_cdc(self) -> None:
        """Replace bronze of the CDC route by the synthetic change messages."""
        self._write("cdc", _WERK, BRONZE_DATASET, bronze_changes(change_messages(*split_sources())))

    def build_silver(self, route: str) -> None:
        """Build silver and the quarantine of a route from its bronze."""
        build = build_cdc_silver if route == "cdc" else build_silver
        silver = build(self.layer(route, _WERK, BRONZE_DATASET))
        self._write(route, _WERK, SILVER_SCHEMA, silver)
        self._write(route, _WERK, QUARANTINE_SCHEMA, build_quarantine(silver, str(uuid4())))

    def build(self, route: str, hmac: HmacBatch) -> tuple[dict[str, float], bool]:
        """Build the key tables, the split gold, platinum and both ODS databases from silver.

        The traceable gold goes only to the direct ODS.

        Args:
            route: One of ``ps_split_storage.ROUTES``.
            hmac: Returns one digest for each input, in order.

        Returns:
            The seconds for each of ``STEPS``, with the connections that the step opens, and whether the stored
            platinum is equal to the platinum of the traceable gold.

        Raises:
            ps_treatment.HmacError: If ``hmac`` fails.
            ps_split.SplitError: If the gold cannot be split, or if the stored parts do not fit together.
        """
        silver = self.layer(route, _WERK, SILVER_SCHEMA)
        moments = [time.perf_counter()]
        keys = build_keys(silver, hmac)
        self._write(route, _WERK, SILVER_SCHEMA, keys)
        moments.append(time.perf_counter())
        gold = build_gold(silver, REFERENCE_DATE)
        moments.append(time.perf_counter())
        self._project(route, "direct", ods_rows(gold))
        moments.append(time.perf_counter())
        parts = split_gold(gold, keys)
        moments.append(time.perf_counter())
        for catalog, tables in parts._asdict().items():
            self._write(route, catalog, catalog, tables)
        moments.append(time.perf_counter())
        platinum = build_platinum(self.layer(route, _GOLD, GOLD_SCHEMA), REFERENCE_DATE)
        self._write(route, _GOLD, PLATINUM_SCHEMA, {_PLATINUM_TABLE: platinum})
        moments.append(time.perf_counter())
        self._project(route, "split", join_ods(self.parts(route)))
        moments.append(time.perf_counter())
        times = {step: end - start for step, start, end in zip(STEPS, moments[:-1], moments[1:], strict=True)}
        stored = self.layer(route, _GOLD, PLATINUM_SCHEMA)[_PLATINUM_TABLE]
        expected = build_fte_per_ou(gold["hr_contract"], gold["hr_organisation"], REFERENCE_DATE)
        return times, _same_rows(stored, expected, "org_unit_id")

    def connect(self, route: str, catalog: str) -> DuckDBPyConnection:
        """Open a catalog of a route with its reader role. The caller closes the connection."""
        return self._settings.catalog(route, catalog).connect()

    def layer(self, route: str, catalog: str, schema: str) -> Tables:
        """Return every table of one schema, read with the reader role. An unknown schema has no tables."""
        with closing(self.connect(route, catalog)) as lake:
            return {
                name: lake.sql(f'SELECT * FROM ducklake.{schema}."{name}"').pl()  # noqa: S608 - names come from the catalog
                for name in table_names(lake, schema)
            }

    def parts(self, route: str) -> SplitGold:
        """Return the stored parts of the split gold, each read with the reader role of its catalog."""
        return SplitGold(*(self.layer(route, catalog, catalog) for catalog in SplitGold._fields))

    def ods_tables(self, route: str, kind: str) -> Tables:
        """Return every table of the ODS of a route.

        Args:
            route: One of ``ps_split_storage.ROUTES``.
            kind: One of ``ps_split_storage.ODS_KINDS``.
        """
        return {
            name: pl.DataFrame(table.rows, schema=table.columns, orient="row", infer_schema_length=None)
            for name, table in postgres_tables(ods(self._spike, route, kind)).items()
        }

    def expire(self, route: str) -> None:
        """Remove every old snapshot of the catalogs of a route, with the files that only those snapshots use."""
        for catalog in CATALOGS:
            with closing(self._settings.catalog(route, catalog, writer=True).connect()) as lake:
                for statement in EXPIRE_SQL:
                    lake.execute(statement)

    def _write(self, route: str, catalog: str, schema: str, tables: Tables) -> None:
        with closing(self._settings.catalog(route, catalog, writer=True).connect()) as lake:
            write_tables(lake, schema, tables)

    def _project(self, route: str, kind: str, rows: Tables) -> None:
        with closing(connect(ods(self._spike, route, kind))) as conn:
            project_rows(conn, rows)


def files_content(root: Path) -> Content:
    """Return the text of every file below ``root``, also of files that only an older snapshot uses.

    Raises:
        OSError: If ``root`` or a directory or file below it cannot be read.
        polars.exceptions.PolarsError: If a Parquet file is broken.
    """
    texts = [
        frame_text(pl.read_parquet(path)) if path.suffix == ".parquet" else to_text(path.read_bytes())
        for path in list_files(root)
    ]
    return Content("\n".join(texts))


def measure_builds(loader: SplitLoader, route: str, hmac: HmacBatch) -> bool:
    """Build a route ``BUILDS`` times, and record the median time per step and whether platinum is equal.

    Args:
        loader: Builds the route.
        route: One of ``ps_split_storage.ROUTES``.
        hmac: Returns one digest for each input, in order.

    Returns:
        False if the platinum of a build differs.
    """
    builds = [loader.build(route, hmac) for _ in range(BUILDS)]
    for step in STEPS:
        seconds = [round(times[step], 3) for times, _ in builds]
        detail = {"median_seconds": statistics.median(seconds), "seconds": seconds}
        record("build", f"{route}-{step}", "measured", detail)
    equal = sum(is_equal for _, is_equal in builds)
    return _check("build", f"{route}-platinum-equal", {"builds": BUILDS, "equal": equal}, passed=equal == BUILDS)


class _State(NamedTuple):
    """What the rotation compares: the keys in gold by column, the rows per bronze table, and the ODS."""

    keys: dict[str, frozenset[str]]
    bronze_rows: dict[str, int]
    ods: Tables


def rotate(loader: SplitLoader, spike: SpikeSettings) -> bool:
    """Rotate the HMAC key, build the batch route with the new version, and search ``gold`` for the old keys.

    Args:
        loader: Has built the batch route with version 1 of the key.
        spike: Settings with the token that may rotate and the token of the pipeline.

    Returns:
        False if a check fails. A check without anything to compare fails.

    Raises:
        VaultError: If OpenBao refuses the rotation.
        ps_treatment.HmacError: If the new version gives no digests.
    """
    before = _state(loader)
    old = frozenset().union(*before.keys.values())
    http = vault_client("kluis")
    reply = call(http, "POST", f"transit/keys/{KEY_NAME}/rotate", spike.required("kluis_token"), {})
    if reply.status not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
        msg = f"rotate {KEY_NAME}: HTTP {reply.status}"
        raise VaultError(msg)
    hmac = BaoHmac(http, spike.required("pipeline_token"), key_version=_ROTATED_VERSION)
    _, platinum_equal = loader.build(_ROTATED_ROUTE, hmac)
    kept = _count(_gold_files(), old)
    # Without this control, an empty search after the clean-up proves nothing.
    control = {"old_keys": len(old), "in_files": kept}
    passed = _check("rotate", "rotate-control", control, passed=0 < len(old) == kept)
    loader.expire(_ROTATED_ROUTE)
    after = _state(loader)
    passed &= _check_new_keys(before.keys, after.keys)
    passed &= _check_ods(before.ods, after.ods)
    rows = {"before": before.bronze_rows, "after": after.bronze_rows}
    has_rows = bool(before.bronze_rows) and all(before.bronze_rows.values())
    passed &= _check("rotate", "rotate-bronze-rows", rows, passed=has_rows and before.bronze_rows == after.bronze_rows)
    passed &= _check("rotate", "rotate-platinum-equal", {"builds": 1}, passed=platinum_equal)
    return _check_no_old_key(loader, spike, old, frozenset().union(*after.keys.values())) and passed


def _state(loader: SplitLoader) -> _State:
    gold = loader.parts(_ROTATED_ROUTE).gold
    keys = {
        column: frozenset(
            key for rows in gold.values() if column in rows.columns for key in rows[column].drop_nulls().unique()
        )
        for column in _KEY_COLUMNS
    }
    bronze = loader.layer(_ROTATED_ROUTE, _WERK, BRONZE_DATASET)
    return _State(
        keys, {name: rows.height for name, rows in bronze.items()}, loader.ods_tables(_ROTATED_ROUTE, "split")
    )


def _check_new_keys(before: dict[str, frozenset[str]], after: dict[str, frozenset[str]]) -> bool:
    detail = {
        column: {"old": len(old), "new": len(after[column]), "shared": len(old & after[column])}
        for column, old in before.items()
    }
    passed = all(counts["old"] and counts["new"] and not counts["shared"] for counts in detail.values())
    return _check("rotate", "rotate-new-keys", detail, passed=passed)


def _check_ods(before: Tables, after: Tables) -> bool:
    equal = {
        name: name in before and name in after and _same_rows(after[name], before[name], table.key)
        for name, table in ODS_TABLES.items()
    }
    return _check("rotate", "rotate-ods-equal", equal, passed=all(equal.values()))


def _check_no_old_key(loader: SplitLoader, spike: SpikeSettings, old: frozenset[str], new: frozenset[str]) -> bool:
    """Search every place of ``gold`` for the old keys. The new keys prove that the search can find a key."""
    schemas = [loader.layer(_ROTATED_ROUTE, _GOLD, schema) for schema in (GOLD_SCHEMA, PLATINUM_SCHEMA)]
    frames = [rows for tables in schemas for rows in tables.values()]
    catalog = postgres_tables(catalog_db(spike, _ROTATED_ROUTE, _GOLD))
    texts = {
        "tables": "\n".join(map(frame_text, frames)),
        "files": _gold_files(),
        "catalog": to_text([[name, table.columns, table.rows] for name, table in catalog.items()]),
    }
    found = {place: {"old": _count(text, old), "new": _count(text, new)} for place, text in texts.items()}
    empty = sum(rows.is_empty() for rows in frames)
    clean = all(counts["new"] and not counts["old"] for counts in found.values())
    detail = {"old_keys": len(old), "empty_tables": empty, **found}
    return _check("rotate", "rotate-no-old-key", detail, passed=bool(old) and not empty and clean)


def _gold_files() -> str:
    """Return the text of every file of the ``gold`` catalog, or no text if one of them cannot be read."""
    return read_place("rotate-gold-files", partial(files_content, storage(_ROTATED_ROUTE, _GOLD).data_path)).text


def _count(text: str, keys: frozenset[str]) -> int:
    return sum(key in text for key in keys)


def _same_rows(found: pl.DataFrame, expected: pl.DataFrame, key: str) -> bool:
    """Return whether both frames hold the same rows, in any order. Two empty frames are not the same."""
    return not expected.is_empty() and found.columns == expected.columns and found.sort(key).equals(expected.sort(key))


def _check(phase: str, name: str, detail: object, *, passed: bool) -> bool:
    return record(phase, name, "ok" if passed else "fails", detail)
