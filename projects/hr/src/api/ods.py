# SPDX-License-Identifier: MPL-2.0
"""Read-only access of the OEAPI router to the ODS through a lazily built connection pool."""

import threading
from collections.abc import Callable, Mapping

import polars as pl
from psycopg2.pool import ThreadedConnectionPool

from srdp.ods.tables import CONNECT_TIMEOUT_SECONDS, OdsSettings

POOL_SIZE = 10
POOL_WAIT_SECONDS = 30


def open_pool(settings: OdsSettings) -> Callable[[], ThreadedConnectionPool]:
    """Return a factory that builds the pool on its first call.

    The pool holds `POOL_SIZE` connections at most and at least, so psycopg2
    keeps a returned connection open instead of closing it. A failed build is
    not remembered: the next call tries again.

    Args:
        settings: Host, port, database and credentials of the ODS.

    Returns:
        A function that returns the same pool on every call.
    """
    lock = threading.Lock()
    built: list[ThreadedConnectionPool] = []

    def pool() -> ThreadedConnectionPool:
        with lock:
            if not built:
                built.append(
                    ThreadedConnectionPool(
                        POOL_SIZE,
                        POOL_SIZE,
                        host=settings.host,
                        port=settings.port,
                        dbname=settings.db,
                        user=settings.user,
                        password=settings.password.get_secret_value(),
                        connect_timeout=CONNECT_TIMEOUT_SECONDS,
                    )
                )
            return built[0]

    return pool


class OdsReader:
    """Runs read-only queries on the ODS over pooled connections."""

    def __init__(self, pool: Callable[[], ThreadedConnectionPool], slots: threading.BoundedSemaphore) -> None:
        """Store the pool factory and the semaphore that holds one slot per pooled connection."""
        self._pool = pool
        self._slots = slots

    def frame(self, query: str, params: Mapping[str, object]) -> pl.DataFrame:
        """Run a query in a read-only session and return its rows.

        Waits for a free slot, so no more than `POOL_SIZE` connections are lent at once.

        Args:
            query: SQL with named `%(name)s` parameters.
            params: The values of the named parameters.

        Returns:
            The rows, with the column names of the query.

        Raises:
            TimeoutError: No connection became free within `POOL_WAIT_SECONDS`.
        """
        if not self._slots.acquire(timeout=POOL_WAIT_SECONDS):
            msg = f"no ODS connection became free within {POOL_WAIT_SECONDS} s"
            raise TimeoutError(msg)
        try:
            pool = self._pool()
            conn = pool.getconn()
            try:
                conn.set_session(readonly=True, autocommit=True)
                with conn.cursor() as cur:
                    cur.execute(query, params)
                    names = [column.name for column in cur.description or ()]
                    rows = cur.fetchall()
            finally:
                pool.putconn(conn)
        finally:
            self._slots.release()
        return pl.DataFrame(rows, schema=names, orient="row", infer_schema_length=None)
