# SPDX-License-Identifier: MPL-2.0
"""Read the text and the absence rows of every place that can hold a source value."""

import asyncio
import gzip
import json
import logging
import zlib
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import date, datetime
from functools import partial
from pathlib import Path
from threading import BoundedSemaphore
from typing import NamedTuple

import duckdb
import httpx
import polars as pl
import psycopg2
from fastapi import FastAPI
from ps_api import create_app
from ps_chain import Tables
from ps_load import table_names
from ps_scan import KINDS, decode_state, frame_text, to_text
from ps_settings import SpikeSettings, run_paths
from psycopg2 import sql

from api.ods import POOL_SIZE, OdsReader, open_pool
from etl.gold import GOLD_SCHEMA
from etl.ingest import BRONZE_DATASET
from etl.ods import OdsSettings, connect
from etl.quarantine import QUARANTINE_SCHEMA
from etl.silver import SILVER_SCHEMA
from srdp.io.ducklake import create_connection

logger = logging.getLogger(__name__)

type AbsenceRow = tuple[str, date, date | None]
# The key of an absence, and its moments by column.
type MomentRow = tuple[str, dict[str, datetime | None]]

LAKE_LAYERS = (BRONZE_DATASET, SILVER_SCHEMA, GOLD_SCHEMA, QUARANTINE_SCHEMA)
LOG_DIR = Path("/logs")
OPENBAO_LOG = LOG_DIR / "openbao.log"
AUDIT_LOG = Path("/audit/audit.log")
_API_PATHS = ("/persons", "/absences")
# The absence columns of the source, and of the tables from silver on.
_ABSENCE_COLUMNS = (("verzuim_id", "startdatum", "einddatum"), ("absence_id", "start_date", "end_date"))
# The columns that hold the moment of a change. In a later layer they come from ``mutatiedatum``.
_MOMENT_COLUMNS = ("mutatiedatum", "modified_at", "valid_from", "valid_to")
_MOMENT_PLACES = (*LAKE_LAYERS, "ods", "dlt-werkmap")
_DATA_PLACES = (*_MOMENT_PLACES, "api")
# Only silver has a column with a ``personId``. The catalog keeps the lowest and the highest one.
PERSON_ID_PLACES = frozenset({SILVER_SCHEMA, "catalogus"})
# The catalog holds the lowest and the highest value of a column, and few whole rows.
_EXPECTED_IN_BRON = {**dict.fromkeys(_DATA_PLACES, KINDS), "catalogus": frozenset({"naam"})}
_LIBRARY_ERRORS = (duckdb.Error, psycopg2.Error, httpx.HTTPError, pl.exceptions.PolarsError)
_READ_ERRORS = (OSError, ValueError, LookupError, EOFError, zlib.error, *_LIBRARY_ERRORS)


class Content(NamedTuple):
    """What one place holds: its text, and the dates and the moments of its absences."""

    text: str
    absences: tuple[AbsenceRow, ...] = ()
    moments: tuple[MomentRow, ...] = ()


class Place(NamedTuple):
    """The content of one place.

    ``expect_in_bron`` holds the kinds that the scan must find in the run without treatment.
    ``absences`` is None if the place has no absence rows of its own, and ``moments`` is None
    if those rows hold no moment of a change.
    """

    name: str
    text: str
    expect_in_bron: frozenset[str]
    absences: tuple[AbsenceRow, ...] | None = None
    moments: tuple[MomentRow, ...] | None = None


class _PostgresTable(NamedTuple):
    columns: list[str]
    rows: list[tuple[object, ...]]


def read_place(name: str, read: Callable[[], Content]) -> Place:
    """Read one place. A place that cannot be read has no text and no rows, so its checks fail.

    Args:
        name: Name of the place.
        read: Returns the content.

    Returns:
        The place, with the kinds that it must hold in the run without treatment.
    """
    try:
        content = read()
    except _READ_ERRORS as err:
        # The message can hold a source value.
        logger.error("Cannot read %s: %s", name, type(err).__name__)  # noqa: TRY400
        content = Content("")
    return Place(
        name,
        content.text,
        _EXPECTED_IN_BRON.get(name, frozenset()),
        content.absences if name in _DATA_PLACES else None,
        content.moments if name in _MOMENT_PLACES else None,
    )


def absence_rows(frames: Iterable[pl.DataFrame]) -> tuple[AbsenceRow, ...]:
    """Return the key, start date and end date of each absence, from the frames that hold absences."""
    rows: list[AbsenceRow] = []
    for frame in frames:
        for key, start, end in _ABSENCE_COLUMNS:
            if key in frame.columns:
                # dlt makes no column when every end date is empty.
                ends = pl.col(end) if end in frame.columns else pl.lit(None).alias(end)
                rows += frame.select(key, start, ends).rows()
    return tuple(rows)


def absence_moments(frames: Iterable[pl.DataFrame]) -> tuple[MomentRow, ...]:
    """Return the key and the moments of each absence, from the frames that hold absences."""
    rows: list[MomentRow] = []
    for frame in frames:
        columns = [column for column in _MOMENT_COLUMNS if column in frame.columns]
        for key, *_ in _ABSENCE_COLUMNS:
            if key in frame.columns:
                rows += [(row[key], {column: row[column] for column in columns}) for row in frame.to_dicts()]
    return tuple(rows)


def workdir_states(root: Path) -> list[str]:
    """Return the dlt states that are files below ``root``."""
    return [path.read_text() for path in sorted(root.rglob("state.json"))]


def workdir_content(root: Path) -> Content:
    """Read all files below ``root``: Parquet as a table, ``.gz`` unpacked, and any other file as bytes."""
    texts: list[str] = []
    frames: list[pl.DataFrame] = []
    for path in sorted(path for path in root.rglob("*") if path.is_file()):
        if path.suffix == ".parquet":
            frames.append(pl.read_parquet(path))
        elif path.suffix == ".gz":
            texts.append(to_text(gzip.decompress(path.read_bytes())))
        else:
            texts.append(to_text(path.read_bytes()))
    text = "\n".join([*texts, *map(frame_text, frames)])
    return Content(text, absence_rows(frames), absence_moments(frames))


def logs_content(*paths: Path) -> Content:
    """Return the text of the log files, or no text if one of them is empty."""
    texts = [path.read_text(errors="replace") for path in paths]
    return Content("\n".join(texts) if all(text.strip() for text in texts) else "")


def api_content(app: FastAPI) -> Content:
    """Read all pages of the API.

    Raises:
        httpx.HTTPStatusError: If the API answers with an error.
    """
    bodies = asyncio.run(_api_bodies(app))
    items = [item for body in bodies["/absences"] for item in json.loads(body)["items"]]
    rows = tuple(
        (
            item["absence_id"],
            date.fromisoformat(item["start_date"]),
            None if item["end_date"] is None else date.fromisoformat(item["end_date"]),
        )
        for item in items
    )
    return Content("\n".join(body for pages in bodies.values() for body in pages), rows)


class PlaceReader:
    """Reads the storage of the runs."""

    def __init__(self, settings: SpikeSettings) -> None:
        """Store the settings.

        Args:
            settings: Settings with the password of the lake database.
        """
        self._settings = settings

    def read_places(self, run: str) -> list[Place]:
        """Read every place of a run. The logs of OpenBao are the same for each run."""
        readers: dict[str, Callable[[], Content]] = {
            **{layer: partial(self._layer_content, run, layer) for layer in (*LAKE_LAYERS, "ods")},
            "api": partial(self._api_content, run),
            "catalogus": partial(self._catalog_content, run),
            "dlt-werkmap": partial(workdir_content, run_paths(run).workdir),
            "dlt-toestand": lambda: Content("\n".join(self.dlt_states(run))),
            "runner-log": partial(logs_content, LOG_DIR / f"{run}.log"),
            "openbao-log": partial(logs_content, OPENBAO_LOG, AUDIT_LOG),
        }
        return [read_place(name, read) for name, read in readers.items()]

    def tables(self, run: str, layer: str) -> Tables:
        """Return every table of one layer: a schema of the lake, or ``ods``."""
        if layer == "ods":
            return {
                name: pl.DataFrame(table.rows, schema=table.columns, orient="row", infer_schema_length=None)
                for name, table in _postgres_tables(self._settings.ods(run)).items()
            }
        with closing(create_connection(self._settings.ducklake(run))) as lake:
            return {
                name: lake.sql(f'SELECT * FROM ducklake.{layer}."{name}"').pl()  # noqa: S608 - names come from the catalog
                for name in table_names(lake, layer)
            }

    def dlt_states(self, run: str) -> list[str]:
        """Return the unpacked states that dlt keeps in bronze, the newest one last."""
        states = self.tables(run, BRONZE_DATASET)["_dlt_pipeline_state"].sort("version")
        return [decode_state(state) for state in states["state"]]

    def workdir_states(self, run: str) -> list[str]:
        """Return the states that dlt keeps in its work directory."""
        return workdir_states(run_paths(run).workdir)

    def _layer_content(self, run: str, layer: str) -> Content:
        frames = self.tables(run, layer).values()
        return Content("\n".join(map(frame_text, frames)), absence_rows(frames), absence_moments(frames))

    def _catalog_content(self, run: str) -> Content:
        tables = _postgres_tables(self._settings.catalog(run))
        return Content(to_text([[name, table.columns, table.rows] for name, table in tables.items()]))

    def _api_content(self, run: str) -> Content:
        pool = open_pool(self._settings.ods(run))
        try:
            return api_content(create_app(OdsReader(pool, BoundedSemaphore(POOL_SIZE))))
        finally:
            pool().closeall()


async def _api_bodies(app: FastAPI) -> dict[str, list[str]]:
    """Return the text of all pages per path."""
    bodies: dict[str, list[str]] = {path: [] for path in _API_PATHS}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client:
        for path, pages in bodies.items():
            more = True
            while more:
                response = await client.get(path, params={"page": len(pages) + 1})
                pages.append(response.raise_for_status().text)
                more = response.json()["has_next"]
    return bodies


def _postgres_tables(settings: OdsSettings) -> dict[str, _PostgresTable]:
    """Return all tables of a database, in every schema that is not part of Postgres."""
    tables: dict[str, _PostgresTable] = {}
    with closing(connect(settings)) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
            " WHERE table_schema NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2"
        )
        for schema, name in cur.fetchall():
            cur.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(schema, name)))
            key = name if schema == "public" else f"{schema}.{name}"
            tables[key] = _PostgresTable([column.name for column in cur.description or ()], cur.fetchall())
    return tables
