"""A write to the lake when the connection drops after Postgres commits and before DuckDB gets the reply."""

import contextlib
import re
import socket
import threading
from collections.abc import Iterator

import duckdb
import polars as pl
import psycopg2
import pytest

from srdp.io.ducklake import DuckLakeSettings, ducklake_catalog_from_env

SNAPSHOT_INSERT = re.compile(rb"INSERT INTO[^;]*ducklake_snapshot\b", re.IGNORECASE)
COMMIT_REPLY = b"C\x00\x00\x00\x0bCOMMIT\x00"  # the CommandComplete message of the Postgres protocol
CHUNK = 65536
TABLE = "ducklake.main.towns"
ROWS = 1000  # DuckLake keeps a very small write in the catalog and writes no file for it


class DataFileMissingError(Exception):
    """The catalog names a data file that is not in storage."""


class LostReplyProxy:
    """A TCP proxy to Postgres that can drop the reply to one commit of a DuckLake snapshot."""

    def __init__(self, target_port: int) -> None:
        """Listen on a free port of 127.0.0.1 and forward each connection to ``target_port``."""
        self._target_port = target_port
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._listener.getsockname()[1]
        self.armed = threading.Event()
        self.dropped = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        """Stop accepting connections."""
        self._listener.close()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                client, _ = self._listener.accept()
                server = socket.create_connection(("127.0.0.1", self._target_port))
                writes_snapshot = threading.Event()
                for pump in (self._forward_queries, self._forward_replies):
                    threading.Thread(target=pump, args=(client, server, writes_snapshot), daemon=True).start()

    def _forward_queries(self, client: socket.socket, server: socket.socket, writes_snapshot: threading.Event) -> None:
        with contextlib.suppress(OSError), client, server:
            while data := client.recv(CHUNK):
                if SNAPSHOT_INSERT.search(data):
                    writes_snapshot.set()
                server.sendall(data)
            server.shutdown(socket.SHUT_RDWR)

    def _forward_replies(self, client: socket.socket, server: socket.socket, writes_snapshot: threading.Event) -> None:
        with contextlib.suppress(OSError), client, server:
            while data := server.recv(CHUNK):
                if self.armed.is_set() and writes_snapshot.is_set() and COMMIT_REPLY in data:
                    self.armed.clear()
                    self.dropped.set()
                    break
                client.sendall(data)
            client.shutdown(socket.SHUT_RDWR)


@pytest.fixture
def proxy(ducklake_env, postgres, monkeypatch) -> Iterator[LostReplyProxy]:
    """Put a proxy between the lake settings of the test and Postgres."""
    lost_reply = LostReplyProxy(postgres.port)
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(lost_reply.port))
    yield lost_reply
    lost_reply.close()


def _write_towns(version: int) -> None:
    """Replace the table the way the IO manager does, on a connection of its own."""
    catalog = ducklake_catalog_from_env()
    with contextlib.closing(catalog.connect(writer=True)) as conn:
        conn.register("source", pl.DataFrame({"id": range(ROWS), "version": [version] * ROWS}))
        catalog.replace_table(conn, TABLE, "source")


def _read_version() -> list[tuple[int, int]]:
    """Return the version and the row count of the table, on a connection of its own."""
    with contextlib.closing(ducklake_catalog_from_env().connect()) as conn:
        return conn.execute(f"SELECT version, count(id) FROM {TABLE} GROUP BY version").fetchall()


def _committed_snapshots(settings: DuckLakeSettings, port: int) -> int:
    """Count the snapshots in the catalog, straight on Postgres."""
    with (
        contextlib.closing(
            psycopg2.connect(
                host=settings.pg_host,
                port=port,
                user=settings.pg_user,
                password=settings.pg_password,
                dbname=settings.pg_db,
            )
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("SELECT count(*) FROM ducklake_snapshot")
        return cur.fetchone()[0]


# TODO(#449): remove the marker when uv.lock has a DuckLake version with duckdb/ducklake#2139
@pytest.mark.xfail(raises=DataFileMissingError, reason="duckdb/ducklake#1985 deletes the files of the commit")
def test_table_stays_readable_after_a_lost_reply(proxy, postgres):
    """Postgres commits the second version of the table, and the writer loses its connection before the reply."""
    settings = DuckLakeSettings()
    _write_towns(version=1)
    assert _read_version() == [(1, ROWS)]
    before = _committed_snapshots(settings, postgres.port)

    proxy.armed.set()
    with contextlib.suppress(duckdb.Error):  # a version with the fix may report success or an unknown outcome
        _write_towns(version=2)

    assert proxy.dropped.is_set()
    assert _committed_snapshots(settings, postgres.port) == before + 1
    try:
        rows = _read_version()
    except duckdb.IOException as err:
        raise DataFileMissingError(str(err)) from err
    assert rows == [(2, ROWS)]
