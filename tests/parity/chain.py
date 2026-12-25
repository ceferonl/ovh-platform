# SPDX-License-Identifier: MPL-2.0
"""Run one route of the HR chain on one lake, in a Dagster instance of its own, and read what it made."""

from collections.abc import Collection, Sequence
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NamedTuple

import dagster as dg
import duckdb
import polars as pl
import pytest

from etl.platinum import PLATINUM_ASSETS
from etl.platinum_columns import PLATINUM_SCHEMA
from seed.lakehouse import drop_schemas
from srdp.io.dlt_ducklake import BRONZE_IO_MANAGER_KEY, DltBronzeIOManager
from srdp.io.io_manager import LakeIOManager
from srdp.io.lake import LAKE_ALIAS, LakeCatalog, table_ref
from srdp.layers import BRONZE_SCHEMA, DUCKLAKE_IO_MANAGER_KEY, GOLD_SCHEMA

COMPARED_SCHEMAS = (GOLD_SCHEMA, PLATINUM_SCHEMA)


class RouteRun(NamedTuple):
    """What one route left in one lake. A table name holds its schema, such as `gold.hr_employee`."""

    planned: frozenset[str]
    """The gold and platinum tables that the assets of the route write."""
    written: frozenset[str]
    """The gold and platinum tables whose asset ran."""
    tables: dict[str, pl.DataFrame]
    """The gold and platinum tables that the catalog lists, with their rows."""
    bronze_rows: dict[str, int]
    """The number of rows per bronze table of the route, 0 for a table that does not exist."""
    dates: frozenset[date]
    """The UTC date at the start and at the end of the run. Gold and platinum depend on it."""


def run_route(catalog: LakeCatalog, route: Sequence[dg.AssetsDefinition], dlt_dir: Path) -> RouteRun:
    """Empty a lake, run a route and platinum on it, and read the result.

    Args:
        catalog: The lake, with the settings of the writer. It loses every table of the lakehouse schemas.
        route: The assets from bronze up to gold, built for `catalog`.
        dlt_dir: Directory for the state of dlt, which must be new, so that the run reads the whole source.

    Returns:
        The tables of gold and platinum, and what the run did.
    """
    assets = [*route, *PLATINUM_ASSETS]
    started_on = datetime.now(UTC).date()
    drop_schemas(catalog)
    with (
        pytest.MonkeyPatch.context() as env,
        closing(catalog.connect(writer=True)) as conn,
        dg.DagsterInstance.ephemeral() as instance,
    ):
        env.setenv("DLT_DATA_DIR", str(dlt_dir))
        result = dg.materialize(
            assets,
            instance=instance,
            resources={
                DUCKLAKE_IO_MANAGER_KEY: LakeIOManager(catalog, conn),
                BRONZE_IO_MANAGER_KEY: DltBronzeIOManager(),
            },
        )
    dates = frozenset({started_on, datetime.now(UTC).date()})
    planned = [key for asset in assets for key in asset.keys]
    written = [event.asset_key for event in result.get_asset_materialization_events() if event.asset_key]
    with closing(catalog.connect()) as conn:
        existing = _tables(conn, (BRONZE_SCHEMA, *COMPARED_SCHEMAS))
        return RouteRun(
            planned=_names(planned, COMPARED_SCHEMAS),
            written=_names(written, COMPARED_SCHEMAS),
            tables={
                name: conn.sql(f"SELECT * FROM {LAKE_ALIAS}.{name}").pl()
                for name in sorted(existing)
                if name.split(".")[0] in COMPARED_SCHEMAS
            },
            bronze_rows={
                name: conn.sql(f"SELECT count(*) FROM {LAKE_ALIAS}.{name}").fetchall()[0][0] if name in existing else 0
                for name in sorted(_names(planned, (BRONZE_SCHEMA,)))
            },
            dates=dates,
        )


def _names(keys: Collection[dg.AssetKey], schemas: Sequence[str]) -> frozenset[str]:
    """Return the names of the tables of `keys` that are in one of `schemas`."""
    refs = (table_ref(list(key.path)).removeprefix(f"{LAKE_ALIAS}.") for key in keys)
    return frozenset(name for name in refs if name.split(".")[0] in schemas)


def _tables(conn: duckdb.DuckDBPyConnection, schemas: Sequence[str]) -> set[str]:
    """Return the names of the tables that the catalog lists in `schemas`."""
    rows = conn.execute(
        "SELECT table_schema || '.' || table_name FROM information_schema.tables "
        "WHERE table_catalog = ? AND list_contains(?, table_schema)",
        [LAKE_ALIAS, list(schemas)],
    )
    return {name for (name,) in rows.fetchall()}
