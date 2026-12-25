# SPDX-License-Identifier: MPL-2.0
"""Load the four source tables into bronze with dlt, treated page by page behind the cursor."""

from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path

import dlt
import psycopg2
from dlt.common.destination import Destination
from dlt.common.pipeline import LoadInfo
from dlt.extract import DltResource
from ps_source import TABLES
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from etl.ingest import CURSOR_COLUMN
from srdp.io.dlt_ducklake import BRONZE_DATASET

type Rows = list[dict[str, object]]
type ReadPages = Callable[[str, datetime | None], Iterator[Rows]]
type TreatPage = Callable[[str, Rows], Rows]

PAGE_ROWS = 1000
# With the default "closed", dlt stores a hash without a key of each source row on the newest moment.
CURSOR_RANGE = "open"


def postgres_pages(dsn: str) -> ReadPages:
    """Build a reader of the source Postgres.

    Args:
        dsn: Connection string of the source Postgres.

    Returns:
        A function that yields the rows of a table newer than the cursor, ``PAGE_ROWS`` at a time.
        It raises ``ValueError`` for a table that is not in ``ps_source.TABLES``.
    """

    def read(table: str, last_value: datetime | None) -> Iterator[Rows]:
        if table not in TABLES:
            msg = f"unknown source table {table!r}, expected one of {TABLES}"
            raise ValueError(msg)
        query = sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))
        if last_value is not None:
            query += sql.SQL(" WHERE {} > %s").format(sql.Identifier(CURSOR_COLUMN))
        with closing(psycopg2.connect(dsn)) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, None if last_value is None else (last_value,))
            while page := cur.fetchmany(PAGE_ROWS):
                yield page

    return read


def keep_page(table: str, rows: Rows) -> Rows:  # noqa: ARG001 - has the signature of TreatPage
    """Return the rows unchanged."""
    return rows


def make_resource(table: str, read: ReadPages, treat: TreatPage) -> DltResource:
    """Build the append resource ``hr_<table>``, which treats each page after the cursor.

    Args:
        table: Source table, one of ``ps_source.TABLES``.
        read: Yields the pages of rows newer than the cursor.
        treat: Turns a page of source rows into the rows to load.

    Returns:
        A dlt transformer behind the resource ``read_<table>``, which holds the cursor and is not loaded.
    """

    @dlt.resource(name=f"read_{table}", selected=False)
    def pages(
        cursor: dlt.sources.incremental[datetime] = dlt.sources.incremental(CURSOR_COLUMN, range_start=CURSOR_RANGE),  # noqa: B008
    ) -> Iterator[Rows]:
        """Yield the pages of source rows after the last loaded ``mutatiedatum``."""
        yield from read(table, cursor.last_value)

    @dlt.transformer(name=f"hr_{table}", table_name=f"hr_{table}", write_disposition="append")
    def treated(rows: Rows) -> Iterator[Rows]:
        """Yield the treated page."""
        yield treat(table, rows)

    return pages | treated


def make_pipeline(run: str, destination: Destination, workdir: Path) -> dlt.Pipeline:
    """Create the pipeline of one run, with its own name and work directory.

    Args:
        run: Name of the run.
        destination: dlt destination to load into.
        workdir: Directory for the state and the load packages of dlt.

    Returns:
        The dlt pipeline named ``spike_<run>`` that loads into the bronze dataset.
    """
    return dlt.pipeline(
        pipeline_name=f"spike_{run}",
        pipelines_dir=str(workdir),
        destination=destination,
        dataset_name=BRONZE_DATASET,
    )


def ingest(pipeline: dlt.Pipeline, read: ReadPages, treat: TreatPage) -> LoadInfo:
    """Run one load over all source tables.

    Args:
        pipeline: Pipeline from ``make_pipeline``.
        read: Yields the pages of rows newer than the cursor.
        treat: Turns a page of source rows into the rows to load.

    Returns:
        The dlt load info of the run.
    """
    resources = [make_resource(table, read, treat) for table in TABLES]
    return pipeline.run(resources, loader_file_format="parquet")
