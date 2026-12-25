# SPDX-License-Identifier: MPL-2.0
"""Tests for the maintenance operations of the DuckLake catalog."""

import os
import re
import shutil
import subprocess
import textwrap
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg2
import pytest
from tests.lake_connection import METADATA, _age_catalog, _catalog_files, _files

from srdp.io.ducklake import FILE_LOCK_KEY
from srdp.io.lake import ForeignFileError, KnownFileError, LakeLockedError, LakeSettings, get_lake_catalog

FUTURE = timedelta(days=1)
GRACE = timedelta(days=2)
NO_WAIT = timedelta(milliseconds=200)
DOCKER = shutil.which("docker")
BACKUP_SCRIPT = rf"""SELECT pg_advisory_lock({FILE_LOCK_KEY});
\! {{command}} </dev/null
\if :SHELL_ERROR
DO $$ BEGIN RAISE EXCEPTION 'backup failed'; END $$;
\endif
SELECT 1;
"""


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


def _psql_argv(postgres, database: str) -> list[str]:
    assert DOCKER
    return [DOCKER, "exec", "-i", postgres.name, "psql", "-U", "postgres", "-d", database, "-v", "ON_ERROR_STOP=1"]


def _wait_until_locked(postgres, database: str) -> None:
    sql = """SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted
        AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"""
    conn = psycopg2.connect(host="127.0.0.1", port=postgres.port, user="postgres", password="pw", dbname=database)  # noqa: S106
    try:
        conn.autocommit = True
        deadline = time.monotonic() + 10
        with conn.cursor() as cursor:
            while time.monotonic() < deadline:
                cursor.execute(sql)
                if cursor.fetchone() != (0,):
                    return
                time.sleep(0.1)
    finally:
        conn.close()
    pytest.fail("the backup did not take the lock within 10 s")


def _end_lock_holder(postgres, database: str) -> None:
    sql = """SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory' AND granted
        AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"""
    conn = psycopg2.connect(host="127.0.0.1", port=postgres.port, user="postgres", password="pw", dbname=database)  # noqa: S106
    try:
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute(sql)
            assert cursor.fetchall() == [(True,)]
    finally:
        conn.close()


def _expired_lake(catalog, conn) -> None:
    for value in range(3):
        _replace(conn, value)
    catalog.expire_snapshots(conn, datetime.now(UTC) + FUTURE, [])


def test_old_files_go_and_catalog_files_stay(lake, tmp_path):
    """Files of expired snapshots go, and the files on disk equal the files in the catalog."""
    catalog, conn = lake
    _expired_lake(catalog, conn)
    assert catalog.delete_old_files(conn, datetime.now(UTC) + FUTURE, NO_WAIT) == 2
    assert _files(tmp_path) == _catalog_files(conn)
    assert conn.execute("SELECT count(*) FROM ducklake.p.t").fetchone() == (100,)


def _age_file(path: Path, age: timedelta) -> None:
    then = time.time() - age.total_seconds()
    os.utime(path, (then, then))


def _add_file(tmp_path: Path, name: str, age: timedelta) -> Path:
    """Write a file that no catalog knows next to the data files of the lake."""
    path = next((tmp_path / "lake").rglob("*.parquet")).with_name(name)
    path.write_bytes(b"x")
    _age_file(path, age)
    return path


def test_orphan_goes_but_young_file_stays(lake, tmp_path):
    """An unknown file older than the limit goes. A young one, such as an uncommitted write, stays."""
    catalog, conn = lake
    _replace(conn, 1)
    _age_catalog(conn, timedelta(days=30))
    old = _add_file(tmp_path, "old.parquet", timedelta(days=3))
    young = _add_file(tmp_path, "young.parquet", timedelta(0))
    assert catalog.delete_orphaned_files(conn, datetime.now(UTC) - GRACE, NO_WAIT) == 1
    assert not old.exists()
    assert young.exists()


def test_orphan_goes_after_a_long_stop(lake, tmp_path):
    """An orphan from before the oldest snapshot goes when the catalog is older than the orphan."""
    catalog, conn = lake
    _expired_lake(catalog, conn)
    _age_catalog(conn, timedelta(days=30))
    age = timedelta(days=20)
    orphan = _add_file(tmp_path, "orphan.parquet", age)
    oldest = conn.execute("SELECT min(snapshot_time) FROM ducklake_snapshots('ducklake')").fetchone()
    assert oldest[0] > datetime.now(UTC) - age
    assert catalog.delete_orphaned_files(conn, datetime.now(UTC) - GRACE, NO_WAIT) == 1
    assert not orphan.exists()


@pytest.fixture
def new_catalog(lake, postgres, monkeypatch):
    """A new catalog in another database, on the data path of a lake with one table."""
    _, old_conn = lake
    _replace(old_conn, 1)
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect(writer=True) as conn:
        yield catalog, conn


def test_new_catalog_keeps_foreign_files(new_catalog, tmp_path):
    """A new catalog on the data path of an old one raises on the aged files of the old one, and no file goes."""
    catalog, conn = new_catalog
    before = _files(tmp_path)
    for path in (tmp_path / "lake").rglob("*.parquet"):
        _age_file(path, timedelta(days=3))
    with pytest.raises(ForeignFileError, match=rf"^1 .*{min(before)}.* created at 20\d\d-"):
        catalog.delete_orphaned_files(conn, datetime.now(UTC) - GRACE, NO_WAIT)
    assert _files(tmp_path) == before


def test_new_catalog_ignores_young_files(new_catalog, tmp_path):
    """Files of the old catalog that are younger than the limit do not raise, because they are no candidates."""
    catalog, conn = new_catalog
    before = _files(tmp_path)
    assert catalog.delete_orphaned_files(conn, datetime.now(UTC) - GRACE, NO_WAIT) == 0
    assert _files(tmp_path) == before


@pytest.mark.parametrize("value", [str(uuid.UUID(int=0, version=4)), None])
def test_catalog_without_age_keeps_files(lake, tmp_path, value):
    """A catalog uuid that is not version 7 raises, because it holds no creation time, and no file goes."""
    catalog, conn = lake
    _replace(conn, 1)
    _add_file(tmp_path, "old.parquet", timedelta(days=3))
    conn.execute(f"UPDATE {METADATA}.ducklake_schema SET schema_uuid = ?::UUID WHERE schema_name = 'main'", [value])
    before = _files(tmp_path)
    with pytest.raises(ForeignFileError, match=str(value)):
        catalog.delete_orphaned_files(conn, datetime.now(UTC) - GRACE, NO_WAIT)
    assert _files(tmp_path) == before


def test_known_file_stops_orphan_deletion(lake, tmp_path):
    """A candidate whose name is in the catalog under another path raises, and no file goes."""
    catalog, conn = lake
    _replace(conn, 1)
    conn.execute(f"UPDATE {METADATA}.ducklake_data_file SET path = 'elsewhere/' || path")
    before = _files(tmp_path)
    with pytest.raises(KnownFileError):
        catalog.delete_orphaned_files(conn, datetime.now(UTC) + FUTURE, NO_WAIT)
    assert _files(tmp_path) == before


@pytest.mark.parametrize("method", ["delete_old_files", "delete_orphaned_files"])
def test_no_file_goes_during_a_backup(lake, tmp_path, method):
    """While a backup holds the lock both deletions raise and leave every file. Afterwards they run."""
    catalog, conn = lake
    _expired_lake(catalog, conn)
    before = _files(tmp_path)
    delete = getattr(catalog, method)
    with catalog.file_lock(NO_WAIT), pytest.raises(LakeLockedError):
        delete(conn, datetime.now(UTC) + FUTURE, NO_WAIT)
    assert _files(tmp_path) == before
    delete(conn, datetime.now(UTC) + FUTURE, NO_WAIT)


def test_psql_backup_shares_the_lock(lake, postgres):
    """The documented psql form holds the same lock, so a deletion raises while it runs."""
    catalog, conn = lake
    database = os.environ["DUCKLAKE_PG_DB"]
    with subprocess.Popen(_psql_argv(postgres, database), stdin=subprocess.PIPE, text=True) as backup:  # noqa: S603
        assert backup.stdin
        backup.stdin.write(BACKUP_SCRIPT.format(command="sleep 5"))
        backup.stdin.close()
        _wait_until_locked(postgres, database)
        with pytest.raises(LakeLockedError):
            catalog.delete_old_files(conn, datetime.now(UTC) + FUTURE, NO_WAIT)
        assert backup.wait(timeout=30) == 0
    catalog.delete_old_files(conn, datetime.now(UTC) + FUTURE, NO_WAIT)


def test_psql_backup_reports_a_failure(lake, postgres):
    """The documented psql form exits non-zero when the backup command fails."""
    argv = _psql_argv(postgres, os.environ["DUCKLAKE_PG_DB"])
    script = BACKUP_SCRIPT.format(command="false")
    result = subprocess.run(argv, input=script, text=True, check=False)  # noqa: S603
    assert result.returncode == 3


def test_psql_backup_reports_a_lost_lock(lake, postgres):
    """The documented psql form exits non-zero when its session ends while the backup command runs."""
    database = os.environ["DUCKLAKE_PG_DB"]
    with subprocess.Popen(_psql_argv(postgres, database), stdin=subprocess.PIPE, text=True) as backup:  # noqa: S603
        assert backup.stdin
        backup.stdin.write(BACKUP_SCRIPT.format(command="sleep 5"))
        backup.stdin.close()
        _wait_until_locked(postgres, database)
        _end_lock_holder(postgres, database)
        assert backup.wait(timeout=30) != 0


def test_lost_lock_session_raises(lake, postgres):
    """A session that Postgres ends inside the block raises at the end of the block."""
    catalog, _conn = lake
    with pytest.raises(psycopg2.OperationalError), catalog.file_lock(NO_WAIT):
        _end_lock_holder(postgres, os.environ["DUCKLAKE_PG_DB"])


def test_block_error_wins_over_lost_session(lake, postgres):
    """An error inside the block comes out of the lock, also when the session is gone."""
    catalog, _conn = lake

    def fail_without_session() -> None:
        with catalog.file_lock(NO_WAIT):
            _end_lock_holder(postgres, os.environ["DUCKLAKE_PG_DB"])
            msg = "block failed"
            raise ValueError(msg)

    with pytest.raises(ValueError, match="block failed"):
        fail_without_session()


def test_docs_show_the_tested_script():
    """The script block in the deployment docs is the script that these tests run."""
    docs = (Path(__file__).parents[2] / "docs" / "06-deployment.md").read_text(encoding="utf-8")
    blocks = [textwrap.dedent(block) for block in re.findall(r"```sql\n(.*?)^ *```", docs, re.DOTALL | re.MULTILINE)]
    assert [block for block in blocks if "pg_advisory_lock" in block] == [
        BACKUP_SCRIPT.format(command="./lake-backup.sh")
    ]


def test_running_deletion_holds_the_lock(lake, monkeypatch):
    """A backup cannot take the lock while a deletion runs."""
    catalog, conn = lake
    seen: list[str] = []

    def try_backup(*_args: object) -> int:
        with pytest.raises(LakeLockedError), catalog.file_lock(NO_WAIT):
            pass
        seen.append("blocked")
        return 0

    monkeypatch.setattr("srdp.io.ducklake._delete_old_files", try_backup)
    catalog.delete_old_files(conn, datetime.now(UTC) + FUTURE, NO_WAIT)
    assert seen == ["blocked"]
