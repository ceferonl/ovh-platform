# SPDX-License-Identifier: MPL-2.0
"""Spike #155: Cube Core as semantic layer on the HR tables."""

import logging
import os
import shutil
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import duckdb
import polars as pl
import psycopg2
import psycopg2.errors
import psycopg2.extensions
import pytest
from pydantic import SecretStr

from etl.gold import build_contracts, build_organisations, current_rows
from etl.gold_ods import ODS_TABLES
from etl.ods import project
from etl.platinum import build_fte_per_ou
from etl.silver import clean_employments, clean_organisations, clean_persons
from seed.generate import REFERENCE_DATE, SourceTables, generate
from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import setup_catalogs

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "spikes" / "cube-core" / "compose.yml"
SECRETS_FILE = Path.home() / ".config" / "srdp-hhs" / "cube-spike.secrets"
DOCKER = shutil.which("docker")
LOOPBACK = "127.0.0.1"
DEFAULT_ROUTE = "a1"
DEFAULT_REFERENCE_DATE = "2027-01-04"
MASK = "***"
FORBIDDEN_DATA_ROOT = "/tmp"  # noqa: S108
FTE_QUANTUM = Decimal("0.0001")
NO_FIGURES = (0, Decimal("0.0000"))
LAKE_CURRENT = "lake11"
LAKE_PREVIOUS = "lake10"
ODS_DATABASE = "ods"
CATALOG_ALIAS = "ducklake"


class UnitFigures(NamedTuple):
    """Headcount figures of one organisational unit."""

    active_employees: int
    total_fte: Decimal


def _secret_env() -> dict[str, str]:
    """Read the spike secret file into environment variables."""
    pairs = (line.split("=", 1) for line in SECRETS_FILE.read_text().splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def mask_secrets(text: str) -> str:
    """Replace every value of the secret file in the text by ***.

    Args:
        text: Output that may contain a secret.

    Returns:
        The text without any secret value.
    """
    for value in sorted(_secret_env().values(), key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def compose(*args: str, env: Mapping[str, str] | None = None) -> str:
    """Run docker compose on the spike file and return stdout; fail the test on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        Standard output of the command.
    """
    defaults = {"CUBE_SPIKE_ROUTE": DEFAULT_ROUTE, "CUBE_SPIKE_REFERENCE_DATE": DEFAULT_REFERENCE_DATE}
    full_env = {**defaults, **os.environ, **_secret_env(), **(env or {})}
    result = subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), *args],
        capture_output=True, text=True, env=full_env, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        detail = mask_secrets(result.stderr.strip())
        pytest.fail(f"docker compose {' '.join(args)} exited {result.returncode}: {detail}")
    return result.stdout


def published_port(service: str, port: int) -> int:
    """Return the host port of a published container port, which must be on loopback.

    Args:
        service: Compose service name.
        port: Container port.

    Returns:
        The host port number.
    """
    host, _, number = compose("port", service, str(port)).strip().rpartition(":")
    assert host == LOOPBACK, f"{service}:{port} is published on {host}, not on {LOOPBACK}"
    return int(number)


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Start the spike Postgres and remove the stack afterwards; yield the data directory."""
    if os.environ.get("SRDP_SPIKE_CUBE") != "1":
        pytest.skip("set SRDP_SPIKE_CUBE=1, see just spike-cube-test")
    if DOCKER is None:
        pytest.skip("needs the docker CLI")
    if not SECRETS_FILE.exists():
        pytest.skip(f"needs {SECRETS_FILE}, see just spike-cube-test")
    data_dir = tmp_path_factory.mktemp("cube-data")
    if data_dir.as_posix().startswith(FORBIDDEN_DATA_ROOT):
        pytest.fail(f"data directory {data_dir} is under /tmp, run through just spike-cube-test")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CUBE_SPIKE_DATA_DIR", str(data_dir))
        try:
            compose("up", "-d", "--wait", "postgres")
            yield data_dir
        finally:
            logger.info("removing the spike stack")
            compose("down", "-v", "--remove-orphans")


def to_fte(value: float | Decimal) -> Decimal:
    """Round an FTE value to four decimals.

    Args:
        value: FTE as a double from Cube or a Decimal from platinum.

    Returns:
        The value as a Decimal with four decimals.
    """
    return Decimal(str(value)).quantize(FTE_QUANTUM)


def _rounded(figures: UnitFigures) -> UnitFigures:
    return UnitFigures(figures.active_employees, to_fte(figures.total_fte))


def compare_figures(platinum: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> list[str]:
    """Compare Cube figures with platinum figures, exactly.

    A unit missing at Cube is correct only when platinum has no employees and no FTE.

    Args:
        platinum: Figures per unit from the platinum table.
        cube: Figures per unit from the Cube SQL API.

    Returns:
        One text per difference, empty when both sides are equal.
    """
    differences: list[str] = []
    for unit, raw in sorted(platinum.items()):
        expected = _rounded(raw)
        if unit not in cube:
            if expected != UnitFigures(*NO_FIGURES):
                differences.append(f"{unit}: missing at Cube, platinum has {expected}")
            continue
        actual = _rounded(cube[unit])
        if actual != expected:
            differences.append(f"{unit}: platinum {expected}, Cube {actual}")
    differences.extend(f"{unit}: only at Cube, {cube[unit]}" for unit in sorted(set(cube) - set(platinum)))
    return differences


def cube_rows(rows: Iterable[tuple[str, int, float]]) -> dict[str, UnitFigures]:
    """Turn SQL API rows into figures per unit.

    Args:
        rows: Tuples of unit, active employees and total FTE.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    return {unit: UnitFigures(count, to_fte(fte)) for unit, count, fte in rows}


def test_compare_equal_is_empty() -> None:
    """Equal figures on both sides give no difference."""
    same = {"OU1": UnitFigures(3, Decimal("2.5000"))}
    assert compare_figures(same, same) == []


def test_compare_flags_fte_diff() -> None:
    """A total_fte off by 0.0001 is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal("12.3000"))}
    cube = {"OU1": UnitFigures(3, Decimal("12.3001"))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_flags_count_diff() -> None:
    """A different active_employees is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal(1))}
    cube = {"OU1": UnitFigures(4, Decimal(1))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_rounds_double() -> None:
    """A double sum like 0.1 + 0.2 equals 0.3000 after rounding."""
    platinum = {"OU1": UnitFigures(1, Decimal("0.3000"))}
    assert compare_figures(platinum, cube_rows([("OU1", 1, 0.1 + 0.2)])) == []


def test_compare_missing_zero_ok() -> None:
    """A unit missing at Cube is fine when platinum has 0 and 0."""
    assert compare_figures({"OU1": UnitFigures(0, Decimal(0))}, {}) == []


def test_compare_flags_missing_unit() -> None:
    """A unit missing at Cube with figures in platinum is a difference."""
    assert compare_figures({"OU1": UnitFigures(1, Decimal(1))}, {}) != []


def test_compare_flags_extra_unit() -> None:
    """A unit only at Cube is a difference."""
    assert compare_figures({}, {"OU9": UnitFigures(0, Decimal(0))}) != []


def test_postgres_only_on_loopback(stack: Path) -> None:
    """The spike Postgres is published on 127.0.0.1 only."""
    assert published_port("postgres", 5432) > 0


class SpikeTables(NamedTuple):
    """The HR frames that every spike source holds."""

    organisations: pl.DataFrame
    contracts: pl.DataFrame
    platinum: pl.DataFrame


def _as_bronze(frame: pl.DataFrame) -> pl.DataFrame:
    """Add the dlt load columns to a seed frame, with fte as decimal."""
    frame = frame.with_columns(
        pl.lit("1000.1").alias("_dlt_load_id"),
        pl.int_range(pl.len()).cast(pl.String).alias("_dlt_id"),
    )
    if "fte" in frame.columns:
        frame = frame.with_columns(pl.col("fte").cast(pl.Decimal(38, 9)))
    return frame


def build_tables() -> SpikeTables:
    """Build gold organisations, gold contracts and platinum from the seed, as the assets chain them.

    Returns:
        The three frames on the seed reference date.
    """
    bronze = SourceTables(*(_as_bronze(frame) for frame in generate()))
    persons = clean_persons(bronze.employees).valid
    organisations = clean_organisations(bronze.organisation_units, persons).valid
    employments = clean_employments(bronze.contracts, persons, organisations).valid
    gold_organisations = build_organisations(organisations)
    contracts = build_contracts(employments, persons, organisations)
    platinum = build_fte_per_ou(contracts, gold_organisations, REFERENCE_DATE)
    return SpikeTables(gold_organisations, contracts, platinum)


def _pg_connect(database: str, user: str, password: str) -> psycopg2.extensions.connection:
    return psycopg2.connect(
        host=LOOPBACK, port=published_port("postgres", 5432), dbname=database, user=user, password=password
    )


def catalog_version(database: str) -> str:
    """Read the DuckLake version of a catalog database as the superuser.

    Args:
        database: Catalog database name.

    Returns:
        The version text from ``ducklake_metadata``.
    """
    secrets = _secret_env()
    with (
        closing(_pg_connect(database, secrets["CUBE_SPIKE_PG_USER"], secrets["CUBE_SPIKE_PG_PASSWORD"])) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("SELECT value FROM ducklake_metadata WHERE key = 'version'")
        row = cur.fetchone()
    assert row is not None, f"no version row in {database}"
    return str(row[0])


@contextmanager
def reader_cursor(database: str) -> Iterator[psycopg2.extensions.cursor]:
    """Open an autocommit cursor as the reader role of a source.

    Args:
        database: Source database name.

    Yields:
        A cursor of ``<database>_reader``.
    """
    password = _secret_env()["CUBE_SPIKE_PG_READER_PASSWORD"]
    with closing(_pg_connect(database, f"{database}_reader", password)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            yield cur


def _attach_catalog(conn: duckdb.DuckDBPyConnection, database: str, kind: str, options: str) -> None:
    """Attach a catalog as its writer or reader role; the password goes in a DuckDB secret."""
    password = _secret_env()[f"CUBE_SPIKE_PG_{kind.upper()}_PASSWORD"]
    conn.execute("INSTALL ducklake")
    conn.execute("LOAD ducklake")
    conn.execute("INSTALL postgres")
    conn.execute("LOAD postgres")
    conn.execute(
        f"CREATE OR REPLACE SECRET (TYPE postgres, HOST '{LOOPBACK}', PORT {published_port('postgres', 5432)}, "
        f"USER '{database}_{kind}', PASSWORD '{password}')"
    )
    conn.execute(f"ATTACH 'ducklake:postgres:dbname={database}' AS {CATALOG_ALIAS} ({options})")


def attach_writer(conn: duckdb.DuckDBPyConnection, database: str, data_path: Path, version: str | None) -> None:
    """Attach a spike catalog as its writer role.

    Args:
        conn: An open DuckDB connection.
        database: Catalog database name.
        data_path: Directory of the data files.
        version: DuckLake version for a new catalog, or None for the default.
    """
    options = f"DATA_PATH '{data_path}'"
    if version is not None:
        options += f", DUCKLAKE_VERSION '{version}'"
    _attach_catalog(conn, database, "writer", options)


def write_lake(database: str, version: str | None, tables: SpikeTables) -> None:
    """Write the gold and platinum tables into a DuckLake catalog.

    Args:
        database: Catalog database name.
        version: DuckLake version of the new catalog, or None for the default.
        tables: The frames to write.
    """
    data_path = Path(os.environ["CUBE_SPIKE_DATA_DIR"]) / database
    conn = duckdb.connect()
    try:
        attach_writer(conn, database, data_path, version)
        conn.execute(f"CREATE SCHEMA {CATALOG_ALIAS}.gold")
        conn.execute(f"CREATE SCHEMA {CATALOG_ALIAS}.platinum")
        for schema, name, frame in (
            ("gold", "hr_contract", tables.contracts),
            ("gold", "hr_organisation", tables.organisations),
            ("platinum", "fte_per_ou", tables.platinum),
        ):
            conn.register("frame", frame.to_arrow())
            conn.execute(f"CREATE TABLE {CATALOG_ALIAS}.{schema}.{name} AS SELECT * FROM frame")
            conn.unregister("frame")
    finally:
        conn.close()


def write_ods(tables: SpikeTables) -> None:
    """Project the current gold organisations and contracts into the ODS, in one transaction.

    Args:
        tables: The frames to project.
    """
    password = _secret_env()["CUBE_SPIKE_PG_WRITER_PASSWORD"]
    with closing(_pg_connect(ODS_DATABASE, f"{ODS_DATABASE}_writer", password)) as conn, conn, conn.cursor() as cur:
        project(cur, ODS_TABLES["organisation"], current_rows(tables.organisations))
        project(cur, ODS_TABLES["contract"], current_rows(tables.contracts))


def read_platinum() -> dict[str, UnitFigures]:
    """Read platinum.fte_per_ou from the current catalog with DuckDB 2.0.0, as the reader role.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    conn = duckdb.connect()
    try:
        _attach_catalog(conn, LAKE_CURRENT, "reader", "READ_ONLY")
        rows = conn.execute(
            f"SELECT org_unit_id, active_employees, total_fte FROM {CATALOG_ALIAS}.platinum.fte_per_ou"
        ).fetchall()
    finally:
        conn.close()
    return {unit: UnitFigures(count, to_fte(fte)) for unit, count, fte in rows}


@pytest.fixture(scope="module")
def lake(stack: Path) -> SpikeTables:
    """Create the three sources and fill them with the synthetic HR data."""
    secrets = _secret_env()
    for name in (LAKE_CURRENT, LAKE_PREVIOUS):
        (stack / name).mkdir(exist_ok=True)
    writer = SecretStr(secrets["CUBE_SPIKE_PG_WRITER_PASSWORD"])
    reader = SecretStr(secrets["CUBE_SPIKE_PG_READER_PASSWORD"])
    names = (LAKE_CURRENT, LAKE_PREVIOUS, ODS_DATABASE)
    passwords = {
        f"{name}_{kind}": secret for name in names for kind, secret in (("writer", writer), ("reader", reader))
    }
    # lake10 is created by write_lake with DUCKLAKE_VERSION 1.0, so setup must not create it as 1.1.
    targets = [
        DatabaseTarget(
            name=name, role=f"{name}_writer", reader_role=f"{name}_reader", ducklake_catalog=name == LAKE_CURRENT
        )
        for name in names
    ]
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("POSTGRES_PASSWORD", secrets["CUBE_SPIKE_PG_PASSWORD"])
        patch.setenv("DUCKLAKE_DATA_PATH", str(stack / LAKE_CURRENT))
        settings = SetupSettings(
            pg_host=LOOPBACK,
            pg_port=published_port("postgres", 5432),
            pg_user=secrets["CUBE_SPIKE_PG_USER"],
            pg_database=secrets["CUBE_SPIKE_PG_USER"],
            databases=targets,
            passwords=passwords,
        )
        bootstrap_databases(settings)
        setup_catalogs(settings)
    tables = build_tables()
    write_lake(LAKE_CURRENT, None, tables)
    write_lake(LAKE_PREVIOUS, "1.0", tables)
    write_ods(tables)
    return tables


@pytest.mark.parametrize(("database", "version"), [("lake11", "1.1"), ("lake10", "1.0")])
def test_catalog_has_version(lake: SpikeTables, database: str, version: str) -> None:
    """Each spike catalog has the DuckLake version of its route."""
    assert catalog_version(database) == version


def test_platinum_matches_seed(lake: SpikeTables) -> None:
    """Platinum read back holds 21 units and 186 employees, 143.2 fte at the root."""
    platinum = read_platinum()
    root = lake.platinum.filter(pl.col("parent_org_unit_id").is_null())["org_unit_id"].item()
    assert (len(platinum), platinum[root]) == (21, UnitFigures(186, Decimal("143.2000")))


@pytest.mark.parametrize(
    ("database", "statement"),
    [
        ("lake11", "INSERT INTO ducklake_metadata (key, value) VALUES ('x', 'y')"),
        ("lake10", "DELETE FROM ducklake_metadata"),
        ("ods", "CREATE TABLE u (y int)"),
    ],
)
def test_reader_cannot_write(lake: SpikeTables, database: str, statement: str) -> None:
    """The reader role of each source gets InsufficientPrivilege on a write."""
    with reader_cursor(database) as cur, pytest.raises(psycopg2.errors.InsufficientPrivilege):
        cur.execute(statement)
