# SPDX-License-Identifier: MPL-2.0
"""Tests of the ODS reader: its role, its read-only session and its connection pool."""

import threading
from concurrent.futures import ThreadPoolExecutor

import polars as pl
import psycopg2
import psycopg2.errors
import pytest
from tests.ods.conftest import OdsRoles

from srdp.ods.reader import POOL_SIZE, OdsReader, open_pool
from srdp.ods.tables import OdsSettings, OdsTable, connect, project

BURST_FACTOR = 3
COURSE = OdsTable(name="edu_course", key="course_id", columns=("course_id", "title"))
WRITE_STATEMENTS = (
    "INSERT INTO edu_course (course_id) VALUES ('x')",
    "UPDATE edu_course SET title = 'x'",
    "DELETE FROM edu_course",
    "TRUNCATE edu_course",
    "CREATE TABLE intruder (id int)",
)


def _project_course(settings: OdsSettings) -> None:
    """Write one course into the ODS as the given role."""
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            project(cur, COURSE, pl.DataFrame({"course_id": ["c1"], "title": ["Algebra"]}))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def reader(ods_roles: OdsRoles):
    """An `OdsReader` as `ods_reader` over an ODS that holds one course."""
    _project_course(ods_roles.writer)
    pool = open_pool(ods_roles.reader)
    yield OdsReader(pool, threading.BoundedSemaphore(POOL_SIZE))
    pool().closeall()


@pytest.mark.parametrize("statement", WRITE_STATEMENTS)
def test_reader_role_cannot_write(ods_roles: OdsRoles, statement: str) -> None:
    """With the settings of the reader role a write statement fails on privileges."""
    _project_course(ods_roles.writer)
    conn = connect(ods_roles.reader)
    conn.autocommit = True
    try:
        with conn.cursor() as cur, pytest.raises(psycopg2.errors.InsufficientPrivilege):
            cur.execute(statement)
    finally:
        conn.close()


def test_reader_session_is_read_only(reader: OdsReader) -> None:
    """A connection lent by OdsReader refuses a write even before the grants are checked."""
    with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
        reader.frame("CREATE TEMP TABLE scratch (id int)", {})


def test_reader_waits_for_a_free_connection(reader: OdsReader, ods_roles: OdsRoles) -> None:
    """3 x POOL_SIZE concurrent frame() calls all succeed and ods_reader holds at most POOL_SIZE connections."""
    query = "SELECT pg_sleep(0.05), 1 AS one"

    def burst() -> None:
        with ThreadPoolExecutor(max_workers=BURST_FACTOR * POOL_SIZE) as executor:
            frames = list(executor.map(lambda _: reader.frame(query, {}), range(BURST_FACTOR * POOL_SIZE)))
        assert all(frame["one"].to_list() == [1] for frame in frames)

    def pids() -> set[int]:
        conn = connect(ods_roles.writer)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pid FROM pg_stat_activity WHERE usename = 'ods_reader' AND datname = %s",
                    (ods_roles.reader.db,),
                )
                return {row[0] for row in cur.fetchall()}
        finally:
            conn.close()

    burst()
    first = pids()
    burst()
    assert len(first) <= POOL_SIZE
    assert pids() == first
