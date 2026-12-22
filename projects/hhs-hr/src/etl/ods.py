"""Project the current Gold rows into the ODS, a PostgreSQL database, and read them back.

This module imports only the standard library, Polars, psycopg2 and Pydantic,
so the API image can carry it without the rest of the ETL package.
"""

import hashlib
import io
from typing import Self

import polars as pl
import psycopg2
import psycopg2.extensions
from psycopg2 import sql
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

NULL_MARKER = "\\N"
CONNECT_TIMEOUT_SECONDS = 10


class OdsSettings(BaseSettings):
    """Connection settings of the ODS, read from ``ODS_PG_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="ODS_PG_", hide_input_in_errors=True)

    host: str = "postgres"
    port: int = 5432
    db: str = "ods"
    user: str
    password: SecretStr


class OdsTable(BaseModel):
    """One ODS table: its name, its key column and its columns in order."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(pattern=r"^[a-z_][a-z0-9_]*$")
    key: str
    columns: tuple[str, ...]

    @model_validator(mode="after")
    def _key_is_a_column(self) -> Self:
        if self.key not in self.columns:
            msg = f"key {self.key!r} is not in columns {self.columns!r}"
            raise ValueError(msg)
        return self


def connect(settings: OdsSettings) -> psycopg2.extensions.connection:
    """Open a connection to the ODS.

    Args:
        settings: Host, port, database and credentials of the ODS.

    Returns:
        An open connection, without autocommit.
    """
    return psycopg2.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.db,
        user=settings.user,
        password=settings.password.get_secret_value(),
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
    )


def pg_type(dtype: pl.DataType) -> str:
    """Map a Polars dtype to a PostgreSQL column type.

    Args:
        dtype: The Polars dtype.

    Returns:
        The PostgreSQL type.

    Raises:
        TypeError: The dtype has no mapping.
    """
    simple = {
        pl.String: "TEXT",
        pl.Int64: "BIGINT",
        pl.Int32: "INTEGER",
        pl.Float64: "DOUBLE PRECISION",
        pl.Boolean: "BOOLEAN",
        pl.Date: "DATE",
    }
    for polars_type, pg_name in simple.items():
        if dtype == polars_type:
            return pg_name
    if isinstance(dtype, pl.Datetime):
        return "TIMESTAMPTZ" if dtype.time_zone else "TIMESTAMP"
    if isinstance(dtype, pl.Decimal):
        return f"NUMERIC({dtype.precision}, {dtype.scale})"
    msg = f"no PostgreSQL type for dtype {dtype!r}"
    raise TypeError(msg)


def _identifiers(names: tuple[str, ...]) -> sql.Composable:
    return sql.SQL(", ").join(sql.Identifier(name) for name in names)


def _to_csv(frame: pl.DataFrame) -> str:
    # Quote every non-numeric value, so a text value equal to the NULL marker stays text.
    return frame.write_csv(null_value=NULL_MARKER, quote_style="non_numeric")


def project(cur: psycopg2.extensions.cursor, table: OdsTable, rows: pl.DataFrame) -> None:
    """Make the ODS table hold exactly ``rows``, in the transaction of the caller.

    Creates the table when missing, upserts changed rows and deletes rows that are not in ``rows``.

    Args:
        cur: A cursor in an open transaction.
        table: The target table.
        rows: The current rows, with at least ``table.columns``.
    """
    rows = rows.select(table.columns)
    target = sql.Identifier(table.name)
    stage = sql.Identifier(f"{table.name}_stage")
    key = sql.Identifier(table.key)
    columns = _identifiers(table.columns)
    definitions = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(name), sql.SQL(pg_type(dtype))) for name, dtype in rows.schema.items()
    )
    cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} ({}, PRIMARY KEY ({}))").format(target, definitions, key))
    cur.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {}) ON COMMIT DROP").format(stage, target))
    cur.copy_expert(
        sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL {})")
        .format(stage, columns, sql.Literal(NULL_MARKER))
        .as_string(cur),
        io.StringIO(_to_csv(rows)),
    )
    updatable = [name for name in table.columns if name != table.key]
    if updatable:
        assignments = sql.SQL(", ").join(
            sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(name)) for name in updatable
        )
        conflict = sql.SQL("DO UPDATE SET {} WHERE ({}.*) IS DISTINCT FROM (EXCLUDED.*)").format(assignments, target)
    else:
        conflict = sql.SQL("DO NOTHING")
    cur.execute(
        sql.SQL("INSERT INTO {t} ({c}) SELECT {c} FROM {s} ON CONFLICT ({k}) {x}").format(
            t=target, c=columns, s=stage, k=key, x=conflict
        )
    )
    cur.execute(
        sql.SQL("DELETE FROM {t} WHERE NOT EXISTS (SELECT 1 FROM {s} s WHERE s.{k} = {t}.{k})").format(
            t=target, s=stage, k=key
        )
    )


def read_table(cur: psycopg2.extensions.cursor, table: OdsTable, schema: pl.Schema) -> pl.DataFrame:
    """Read all rows of an ODS table.

    Args:
        cur: A cursor.
        table: The table to read.
        schema: The Polars schema to cast the columns to.

    Returns:
        The rows, with the columns of ``table.columns`` in that order.
    """
    cur.execute(sql.SQL("SELECT {} FROM {}").format(_identifiers(table.columns), sql.Identifier(table.name)))
    return pl.DataFrame(cur.fetchall(), schema=list(table.columns), orient="row", infer_schema_length=None).cast(
        dict(schema)
    )


def checksum(frame: pl.DataFrame, key: str) -> str:
    """Hash a frame independent of row order.

    Args:
        frame: The rows.
        key: The column to sort by.

    Returns:
        The sha256 hex digest of the sorted rows as CSV.
    """
    return hashlib.sha256(_to_csv(frame.sort(key)).encode()).hexdigest()
