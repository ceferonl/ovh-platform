# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/lake_access_check.py and its recipe check-lake-access."""

import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

import duckdb
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
# The errors of DuckDB as measured on the probe stack, shortened.
BY_LAKEKEEPER = duckdb.TransactionException(
    "TransactionContext Error: Failed to commit: Request to 'http://lakekeeper:8181/catalog/v1' "
    "returned a non-200 status code (Forbidden_403).\n message: Table action `can_commit` forbidden"
)
BY_S3_KEY = duckdb.HTTPException(
    "HTTP Error: HTTP PUT error uploading to 's3://iceberg/compose/data/1.parquet' (HTTP 403 Forbidden)\n\nAccessDenied"
)


@pytest.fixture(scope="module")
def check() -> ModuleType:
    """Load scripts/lake_access_check.py as a module."""
    spec = importlib.util.spec_from_file_location("lake_access_check", REPO_ROOT / "scripts" / "lake_access_check.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["lake_access_check"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lake():
    """An in-memory database under the alias of the lake, which allows everything."""
    with duckdb.connect() as conn:
        conn.execute("ATTACH ':memory:' AS ducklake")
        yield conn


class Refusing:
    """A connection that refuses statements by their first words."""

    def __init__(self, conn: duckdb.DuckDBPyConnection, refusals: Mapping[str, duckdb.Error]) -> None:
        """Keep the real connection and the error per start of a statement."""
        self._conn = conn
        self._refusals = refusals

    def execute(self, sql: str, *args: object) -> duckdb.DuckDBPyConnection:
        """Raise the error for the statement, or run it."""
        for start, error in self._refusals.items():
            if sql.startswith(start):
                raise error
        return self._conn.execute(sql, *args)


REFUSED = {"INSERT": BY_S3_KEY, "CREATE": BY_LAKEKEEPER, "DROP": BY_LAKEKEEPER}


def _objects(conn: duckdb.DuckDBPyConnection) -> set[str]:
    rows = conn.execute(
        "SELECT schema_name FROM duckdb_schemas() WHERE database_name = 'ducklake' AND NOT internal "
        "UNION SELECT schema_name || '.' || table_name FROM duckdb_tables()"
    )
    return {name for (name,) in rows.fetchall()} - {"main"}


def test_refused_reader_passes(check, lake, caplog):
    """A reader that can only read passes with refused, with one line per action, and the table keeps its rows."""
    caplog.set_level("INFO")
    check.prepare(lake)

    assert check.attempt(Refusing(lake, REFUSED), "refused") is True
    assert check.verify(lake, "refused") is True

    assert [record.message for record in caplog.records][:5] == [
        "SELECT: allowed, as expected",
        "INSERT: refused by the S3 key, as expected",
        "CREATE TABLE: refused by Lakekeeper, as expected",
        "CREATE SCHEMA: refused by Lakekeeper, as expected",
        "DROP TABLE: refused by Lakekeeper, as expected",
    ]


def test_reader_without_authorization_passes(check, lake, caplog):
    """With allowed, the reader changes the catalog and only its S3 key refuses the rows."""
    caplog.set_level("INFO")
    check.prepare(lake)

    assert check.attempt(Refusing(lake, {"INSERT": BY_S3_KEY}), "allowed") is True
    assert check.verify(lake, "allowed") is True

    assert "DROP TABLE: allowed, as expected" in caplog.text


@pytest.mark.parametrize("start", ["CREATE TABLE", "CREATE SCHEMA", "DROP"])
def test_one_allowed_change_fails(check, lake, caplog, start):
    """One change that Lakekeeper lets through fails the check, and the writer sees the change."""
    check.prepare(lake)
    refusals = {
        "INSERT": BY_S3_KEY,
        "CREATE TABLE": BY_LAKEKEEPER,
        "CREATE SCHEMA": BY_LAKEKEEPER,
        "DROP": BY_LAKEKEEPER,
    }
    del refusals[start]

    assert check.attempt(Refusing(lake, refusals), "refused") is False
    assert check.verify(lake, "refused") is False
    assert "allowed, but expected refused by Lakekeeper" in caplog.text


def test_refusal_with_allowed_fails(check, lake, caplog):
    """A Lakekeeper that still checks privileges fails the check for allowed."""
    check.prepare(lake)

    assert check.attempt(Refusing(lake, REFUSED), "allowed") is False
    assert check.verify(lake, "allowed") is False
    assert "DROP TABLE: refused by Lakekeeper, but expected allowed" in caplog.text


def test_other_error_is_no_refusal(check, lake, caplog):
    """An error that is no refusal fails the check and shows its first line only."""
    check.prepare(lake)
    broken = duckdb.IOException("Could not connect to server\nLINE 1: CLIENT_SECRET 'x'")

    assert check.attempt(Refusing(lake, {**REFUSED, "DROP": broken}), "refused") is False
    assert "DROP TABLE: failed with Could not connect to server, but expected" in caplog.text
    assert "CLIENT_SECRET" not in caplog.text


def test_cleanup_leaves_other_schemas(check, lake):
    """Cleanup removes both scratch schemas with their tables, also twice, and nothing else."""
    lake.execute("CREATE SCHEMA ducklake.silver")
    lake.execute("CREATE TABLE ducklake.silver.orders (id INTEGER)")
    check.prepare(lake)
    check.attempt(Refusing(lake, {"INSERT": BY_S3_KEY}), "allowed")

    check.cleanup(lake)
    check.cleanup(lake)

    assert _objects(lake) == {"silver", "silver.orders"}


def test_prepare_starts_clean(check, lake):
    """A run that stopped halfway does not break the next one."""
    check.prepare(lake)
    check.attempt(Refusing(lake, {"INSERT": BY_S3_KEY}), "allowed")

    check.prepare(lake)

    assert check.verify(lake, "refused") is True


def test_ducklake_stack_is_refused(check, monkeypatch, caplog):
    """On DuckLake there is no Lakekeeper to check, so the script stops before it connects."""
    monkeypatch.setenv("LAKE_FORMAT", "ducklake")

    assert check.main(["prepare"]) == 1
    assert "LAKE_FORMAT is ducklake" in caplog.text


@pytest.mark.parametrize("argv", [[], ["prepare", "refused"], ["attempt"], ["attempt", "maybe"], ["other"]])
def test_wrong_arguments_are_refused(check, argv):
    """A wrong step or expectation is a usage error."""
    assert check.main(argv) == 2


@pytest.mark.lakekeeper
@pytest.mark.parametrize(("fixture", "expected"), [("iceberg_lake", "refused"), ("iceberg_lake_allowall", "allowed")])
def test_check_on_real_lakekeeper(check, request, fixture, expected):
    """The steps pass on the server with and the one without privileges, and fail for the other expectation."""
    lake = request.getfixturevalue(fixture)
    other = {"refused": "allowed", "allowed": "refused"}[expected]
    with lake.writer.connect() as writer:
        check.prepare(writer)
    with lake.reader.connect() as reader:
        assert check.attempt(reader, expected) is True
    with lake.writer.connect() as writer:
        assert check.verify(writer, expected) is True
        assert check.verify(writer, other) is False
        check.prepare(writer)
    with lake.reader.connect() as reader:
        assert check.attempt(reader, other) is False
    with lake.writer.connect() as writer:
        check.cleanup(writer)
        assert _objects(writer) == set()


# The recipe


# The stub logs each call with the first line of the script it gets, and fails for the step in FAIL.
STUB_DOCKER = """#!/usr/bin/env bash
read -r first
echo "$* [$first]" >> "$STUB_LOG"
[ "$6" != "$FAIL" ]
"""
WRITER = "exec -i srdp-dagster-code python -"
READER = "exec -i srdp-marimo python -"


def _run_recipe(tmp_path: Path, expected: str, fail: str = "") -> tuple[int, list[str]]:
    """Run the recipe with a stub docker, and return its exit code and the calls."""
    stub, log = tmp_path / "docker", tmp_path / "log"
    stub.write_text(STUB_DOCKER)
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "STUB_LOG": str(log), "FAIL": fail}
    command = [str(JUST), "--justfile", str(REPO_ROOT / "Justfile"), "check-lake-access", expected]
    done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)  # noqa: S603  # stub tools
    calls = log.read_text().splitlines() if log.exists() else []
    first = (REPO_ROOT / "scripts" / "lake_access_check.py").read_text().splitlines()[0]
    assert all(call.endswith(f" [{first}]") for call in calls)
    return done.returncode, [call.removesuffix(f" [{first}]") for call in calls]


STEPS = [f"{WRITER} prepare", f"{READER} attempt refused", f"{WRITER} verify refused", f"{WRITER} cleanup"]


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize(
    ("fail", "calls"),
    [("", STEPS), ("prepare", [STEPS[0], STEPS[3]]), ("attempt", STEPS), ("verify", STEPS), ("cleanup", STEPS)],
)
def test_recipe_always_cleans_up(tmp_path, fail, calls):
    """The writer cleans up last, also after a failure, and each failure reaches the exit code."""
    code, logged = _run_recipe(tmp_path, "refused", fail)
    assert logged == calls
    assert (code != 0) is bool(fail)


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_recipe_refuses_other_expectation(tmp_path):
    """A wrong expectation stops the recipe before the first container."""
    code, calls = _run_recipe(tmp_path, "maybe")
    assert code != 0
    assert calls == []
