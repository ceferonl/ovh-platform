"""The setup step against a real Postgres: the ODS has no DuckLake tables and its reader cannot write."""

from typing import TYPE_CHECKING

import psycopg2
import psycopg2.errors
import pytest
from pydantic import SecretStr

from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import setup_catalogs

if TYPE_CHECKING:
    from tests.conftest import Postgres

SUPERUSER_PW = "pw"
WRITER_PW = "wr ite'r\\pw"
READER_PW = "re ad'er\\pw"
ODS_DB = "ods"


@pytest.fixture(scope="module")
def ods_db(postgres_cluster: "Postgres") -> "Postgres":
    """Run the setup bootstrap and the catalog step once for an ODS target."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("POSTGRES_PASSWORD", SUPERUSER_PW)
        settings = SetupSettings(  # ty: ignore[missing-argument]
            pg_host="127.0.0.1",
            pg_port=postgres_cluster.port,
            databases=[
                DatabaseTarget(name=ODS_DB, role="ods_writer", reader_role="ods_reader", ducklake_catalog=False)
            ],
            passwords={"ods_writer": SecretStr(WRITER_PW), "ods_reader": SecretStr(READER_PW)},
        )
        bootstrap_databases(settings)
        setup_catalogs(settings)
    return postgres_cluster


def _connect(postgres: "Postgres", user: str, password: str) -> psycopg2.extensions.connection:
    conn = psycopg2.connect(host="127.0.0.1", port=postgres.port, dbname=ODS_DB, user=user, password=password)
    conn.autocommit = True
    return conn


def test_setup_leaves_ods_without_ducklake(ods_db: "Postgres") -> None:
    """Setup creates no DuckLake metadata tables in a target without a catalog."""
    conn = _connect(ods_db, "postgres", SUPERUSER_PW)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'ducklake_%'")
            row = cur.fetchone()
    finally:
        conn.close()
    assert row == (0,)


def test_ods_reader_cannot_write(ods_db: "Postgres") -> None:
    """The reader reads a table the writer made, and INSERT, UPDATE, DELETE and CREATE fail."""
    writer = _connect(ods_db, "ods_writer", WRITER_PW)
    reader = _connect(ods_db, "ods_reader", READER_PW)
    try:
        with writer.cursor() as cur:
            cur.execute("CREATE TABLE t (x int)")
            cur.execute("INSERT INTO t VALUES (1)")
        with reader.cursor() as cur:
            cur.execute("SELECT x FROM t")
            assert cur.fetchall() == [(1,)]
        for statement in ("INSERT INTO t VALUES (2)", "UPDATE t SET x = 2", "DELETE FROM t", "CREATE TABLE u (y int)"):
            with reader.cursor() as cur, pytest.raises(psycopg2.errors.InsufficientPrivilege):
                cur.execute(statement)
    finally:
        writer.close()
        reader.close()
