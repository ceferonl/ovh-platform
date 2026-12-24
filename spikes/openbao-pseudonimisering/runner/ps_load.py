# SPDX-License-Identifier: MPL-2.0
"""Load a run from the source to the ODS, and check the full loads and the load of the changes."""

import shutil
import statistics
import time
from contextlib import closing
from functools import partial
from uuid import uuid4

import polars as pl
from duckdb import DuckDBPyConnection
from ps_bao import BaoHmac
from ps_chain import Tables, build_gold, build_quarantine, build_silver, project_ods
from ps_ingest import ReadPages, TreatPage, ingest, keep_page, make_pipeline
from ps_results import record
from ps_settings import SpikeSettings, run_paths
from ps_source import TABLES
from ps_treatment import treat_page
from ps_vault import vault_client
from psycopg2 import sql

from etl.gold import GOLD_SCHEMA
from etl.ingest import BRONZE_DATASET, ducklake_destination
from etl.ods import connect
from etl.quarantine import QUARANTINE_SCHEMA
from etl.silver import SILVER_SCHEMA
from seed.generate import REFERENCE_DATE
from srdp.io.ducklake import create_connection, initialize_catalog

LAYERS = ("bronze", "silver", "gold", "ods")
FULL_LOADS = 3
BRONZE_TABLES = tuple(f"hr_{table}" for table in TABLES)
UNTREATED_RUN = "bron"
# build_changes changes one employee and one contract, and adds one absence.
CHANGED_ROWS = {"hr_organisation_unit": 0, "hr_employee": 1, "hr_contract": 1, "hr_verzuim": 1}


def treatment_of(run: str, settings: SpikeSettings) -> TreatPage:
    """Return the treatment of a run: none for ``UNTREATED_RUN``, else pseudonyms from OpenBao."""
    if run == UNTREATED_RUN:
        return keep_page
    return partial(treat_page, hmac=BaoHmac(vault_client("kluis"), settings.required("pipeline_token")))


class RunLoader:
    """Resets, loads and reads the storage of the runs."""

    def __init__(self, settings: SpikeSettings) -> None:
        """Store the settings.

        Args:
            settings: Settings with the password of the lake database.
        """
        self._settings = settings

    def reset_run(self, run: str) -> None:
        """Empty the catalog, the ODS, the data files and the dlt work directory of a run."""
        paths = run_paths(run)
        with closing(connect(self._settings.lake_admin())) as conn:
            # Postgres cannot create or drop a database in a transaction.
            conn.autocommit = True
            with conn.cursor() as cur:
                for name in map(sql.Identifier, (paths.catalog_db, paths.ods_db)):
                    cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(name))
        for directory in (paths.data_path, paths.workdir):
            if directory.exists():
                shutil.rmtree(directory)
            directory.mkdir(parents=True)
        initialize_catalog(self._settings.ducklake(run))

    def load_run(self, run: str, read: ReadPages, treat: TreatPage) -> dict[str, float]:
        """Load the new source rows, then rebuild the later layers.

        Args:
            run: Name of the run. ``reset_run`` made its storage.
            read: Yields the pages of rows newer than the cursor.
            treat: Turns a page of source rows into the rows to load.

        Returns:
            The seconds for each of ``LAYERS``. The quarantine counts as part of ``silver``.
        """
        ducklake = self._settings.ducklake(run)
        moments = [time.perf_counter()]
        pipeline = make_pipeline(run, ducklake_destination(ducklake, None), run_paths(run).workdir)
        ingest(pipeline, read, treat).raise_on_failed_jobs()
        moments.append(time.perf_counter())
        with closing(create_connection(ducklake)) as lake:
            silver = build_silver({name: _bronze_table(lake, name) for name in BRONZE_TABLES})
            _write_tables(lake, SILVER_SCHEMA, silver)
            _write_tables(lake, QUARANTINE_SCHEMA, build_quarantine(silver, str(uuid4())))
            moments.append(time.perf_counter())
            gold = build_gold(silver, REFERENCE_DATE)
            _write_tables(lake, GOLD_SCHEMA, gold)
            moments.append(time.perf_counter())
        with closing(connect(self._settings.ods(run))) as conn:
            project_ods(conn, gold)
        moments.append(time.perf_counter())
        return {layer: end - start for layer, start, end in zip(LAYERS, moments[:-1], moments[1:], strict=True)}

    def absence_pairs(self, run: str) -> frozenset[tuple[str, str]]:
        """Return the distinct pairs of ``verzuim_id`` and ``bsn`` in bronze."""
        with closing(create_connection(self._settings.ducklake(run))) as lake:
            rows = lake.execute(f"SELECT verzuim_id, bsn FROM ducklake.{BRONZE_DATASET}.hr_verzuim").fetchall()  # noqa: S608 - fixed names
        return frozenset(rows)

    def bronze_rows(self, run: str) -> dict[str, int]:
        """Return the number of rows of each bronze table."""
        with closing(create_connection(self._settings.ducklake(run))) as lake:
            return {name: _bronze_table(lake, name).height for name in BRONZE_TABLES}

    def bronze_names(self, run: str) -> list[str]:
        """Return the names of the source tables that exist in bronze."""
        with closing(create_connection(self._settings.ducklake(run))) as lake:
            return [name for name in table_names(lake, BRONZE_DATASET) if name.startswith("hr_")]


def table_names(lake: DuckDBPyConnection, schema: str) -> list[str]:
    """Return the names of the tables in one schema of the lake, or none if the schema does not exist."""
    query = (
        "SELECT table_name FROM information_schema.tables"
        " WHERE table_catalog = 'ducklake' AND table_schema = ? ORDER BY table_name"
    )
    return [name for (name,) in lake.execute(query, [schema]).fetchall()]


def measure_loads(loader: RunLoader, run: str, read: ReadPages, treat: TreatPage) -> bool:
    """Load a run ``FULL_LOADS`` times from empty storage, and record the median time per layer.

    For a run with pseudonyms, also record whether each load gives the same pseudonyms.

    Args:
        loader: Loads the run.
        run: Name of the run.
        read: Yields the pages of rows newer than the cursor.
        treat: Turns a page of source rows into the rows to load.

    Returns:
        False if a check fails.
    """
    timings: list[dict[str, float]] = []
    pairs: list[frozenset[tuple[str, str]]] = []
    for _ in range(FULL_LOADS):
        loader.reset_run(run)
        timings.append(loader.load_run(run, read, treat))
        if run != UNTREATED_RUN:
            pairs.append(loader.absence_pairs(run))
    for layer in LAYERS:
        seconds = [round(timing[layer], 3) for timing in timings]
        detail = {"median_seconds": statistics.median(seconds), "seconds": seconds}
        record("load", f"{run}-{layer}", "measured", detail)
    if run == UNTREATED_RUN:
        return True
    same = bool(pairs[0]) and len(set(pairs)) == 1
    detail = {"loads": FULL_LOADS, "pairs": [len(found) for found in pairs]}
    return record("load", f"{run}-same-pseudonyms", "ok" if same else "fails", detail)


def load_changes(loader: RunLoader, run: str, read: ReadPages, treat: TreatPage) -> bool:
    """Load the changed source rows, load once more, and check the new rows in bronze.

    Args:
        loader: Loads the run.
        run: Name of the run, which has loaded the source before the changes.
        read: Yields the pages of rows newer than the cursor.
        treat: Turns a page of source rows into the rows to load.

    Returns:
        False if the first load does not add exactly ``CHANGED_ROWS``, or if the second load adds a row.
    """
    before = loader.bronze_rows(run)
    passed = True
    for name, expected in (("changed-rows", CHANGED_ROWS), ("no-new-rows", dict.fromkeys(CHANGED_ROWS, 0))):
        loader.load_run(run, read, treat)
        after = loader.bronze_rows(run)
        added = {table: after[table] - before[table] for table in after}
        passed &= record("load-again", f"{run}-{name}", "ok" if added == expected else "fails", added)
        before = after
    return passed


def _bronze_table(lake: DuckDBPyConnection, name: str) -> pl.DataFrame:
    return lake.sql(f"SELECT * FROM ducklake.{BRONZE_DATASET}.{name}").pl()  # noqa: S608 - name comes from BRONZE_TABLES


def _write_tables(lake: DuckDBPyConnection, schema: str, tables: Tables) -> None:
    """Replace the tables of one layer."""
    lake.execute(f"CREATE SCHEMA IF NOT EXISTS ducklake.{schema}")
    for name, rows in tables.items():
        lake.register("_rows", rows)
        lake.execute(f"CREATE OR REPLACE TABLE ducklake.{schema}.{name} AS SELECT * FROM _rows")  # noqa: S608 - names come from ps_chain
        lake.unregister("_rows")
