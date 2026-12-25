# SPDX-License-Identifier: MPL-2.0
"""Tests for the maintenance operations of the DuckLake catalog."""

from datetime import UTC, datetime, timedelta

import pytest

from srdp.io.lake import LakeSettings, get_lake_catalog

METADATA = "__ducklake_metadata_ducklake"
FUTURE = timedelta(days=1)


@pytest.fixture
def lake(ducklake_env):
    """A catalog on a fresh database, with an open writer connection."""
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect(writer=True) as conn:
        catalog.ensure_schema(conn, "p")
        yield catalog, conn


def _replace(conn, value: int) -> None:
    conn.execute(f"CREATE OR REPLACE TABLE ducklake.p.t AS SELECT range AS i, {value} AS v FROM range(100)")


def _snapshot_ids(conn) -> list[int]:
    return [row[0] for row in conn.execute("SELECT snapshot_id FROM ducklake_snapshots('ducklake')").fetchall()]


def test_merge_keeps_rows_and_time_travel(lake):
    """Four inserts merge into one file, and the version after the first insert still has its rows."""
    catalog, conn = lake
    conn.execute("CREATE TABLE ducklake.p.a (i BIGINT)")
    conn.execute("INSERT INTO ducklake.p.a SELECT range FROM range(1000)")
    first = max(_snapshot_ids(conn))
    for _ in range(3):
        conn.execute("INSERT INTO ducklake.p.a SELECT range FROM range(1000)")
    assert catalog.merge_small_files(conn) == 4
    assert conn.execute("SELECT count(*) FROM ducklake.p.a").fetchone() == (4000,)
    assert conn.execute("SELECT count(*) FROM ducklake.p.a AT (VERSION => ?)", [first]).fetchone() == (1000,)


def test_expire_keeps_newest_and_kept(lake):
    """With every snapshot too old, only the kept versions and the newest snapshot stay."""
    catalog, conn = lake
    for value in range(5):
        _replace(conn, value)
    conn.execute("CREATE TABLE ducklake.p.other AS SELECT 1 AS a")
    kept = [version.snapshot_id for version in catalog.table_versions(conn, "p", "t", 2)]
    newest = max(_snapshot_ids(conn))
    assert newest not in kept
    expired = catalog.expire_snapshots(conn, datetime.now(UTC) + FUTURE, kept)
    assert expired > 0
    assert sorted(_snapshot_ids(conn)) == sorted([*kept, newest])
    assert conn.execute("SELECT max(v) FROM ducklake.p.t AT (VERSION => ?)", [min(kept)]).fetchone() == (3,)


def test_expire_leaves_young_snapshots(lake):
    """A snapshot younger than the limit stays, also without a kept version."""
    catalog, conn = lake
    _replace(conn, 1)
    before = _snapshot_ids(conn)
    assert catalog.expire_snapshots(conn, datetime.now(UTC) - FUTURE, []) == 0
    assert _snapshot_ids(conn) == before


def test_expire_keeps_the_reset_boundary(lake):
    """Versions from before a schema reset do not come back after the reset snapshot expired."""
    catalog, conn = lake
    _replace(conn, 1)
    catalog.drop_schemas(conn, ["p"])
    catalog.ensure_schema(conn, "p")
    _replace(conn, 2)
    kept = [version.snapshot_id for version in catalog.table_versions(conn, "p", "t", 145)]
    catalog.expire_snapshots(conn, datetime.now(UTC) + FUTURE, kept)
    assert [version.snapshot_id for version in catalog.table_versions(conn, "p", "t", 145)] == kept
