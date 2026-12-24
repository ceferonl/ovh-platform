# SPDX-License-Identifier: MPL-2.0
"""Qlik test on Cube Core (#306): start Cube, compare its figures with platinum, open and close the Qlik route.

Run it with ``PYTHONPATH=projects/hr/src`` and the extras ``ducklake`` and ``platform``.
The Cube secrets come from the ``CUBE_SPIKE_*`` variables and the Qlik account from ``CUBE_QLIK_*``.
"""

import argparse
import importlib
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Iterable, Mapping
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import polars as pl
import psycopg2
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from etl.gold_ods import ODS_TABLES
from seed.generate import REFERENCE_DATE
from srdp.layers import current_rows
from srdp.ods.tables import project
from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import setup_catalogs

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
CUBE_SPIKE = REPO_ROOT / "spikes" / "cube-core"
GATEWAY_SPIKE = REPO_ROOT / "spikes" / "qlik-gateway"


def _load_figures() -> ModuleType:
    """Import the figure logic of the Cube spike."""
    sys.path.insert(0, str(CUBE_SPIKE))
    try:
        return importlib.import_module("figures")
    finally:
        sys.path.remove(str(CUBE_SPIKE))


figures = _load_figures()
UnitFigures = figures.UnitFigures
SpikeTables = figures.SpikeTables
SQL_API_PORT = figures.SQL_API_PORT
SQL_API_DATABASE = figures.SQL_API_DATABASE
WORKFORCE_QUERY = figures.WORKFORCE_QUERY
TOTAL_QUERY = figures.TOTAL_QUERY
TOTAL_KEY = figures.TOTAL_KEY
to_fte = figures.to_fte
compare_figures = figures.compare_figures
cube_rows = figures.cube_rows
build_tables = figures.build_tables

PROJECT = "srdp-qlik-gateway"
AGENT_SERVICE = "direct-access-agent-1"
QLIK_COMPOSE_ENV = "QLIK_GATEWAY_COMPOSE"
QLIK_COMPOSE_NAME = "docker-compose.qlik-data-gateway-direct-access.yml"
ODS_DATABASE = "ods"
ROUTE = "b"
LOOPBACK = "127.0.0.1"
POSTGRES_PORT = 5432
LOG_TAIL = "20"
TOTAL_COLUMNS = 2
UNIT_COLUMNS = 3
MASK = "***"
HEADER = "| Meting | Onderdeel | Platinum | Cube | Gelijk |\n| --- | --- | --- | --- | --- |"


class CubeSpikeSecrets(BaseSettings):
    """Secrets of the Cube spike, from the ``CUBE_SPIKE_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="CUBE_SPIKE_", hide_input_in_errors=True, extra="ignore")

    pg_user: str
    pg_password: SecretStr
    pg_writer_password: SecretStr
    pg_reader_password: SecretStr
    api_secret: SecretStr


class QlikAccount(BaseSettings):
    """The SQL account that Qlik uses on Cube, from the ``CUBE_QLIK_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="CUBE_QLIK_", hide_input_in_errors=True, extra="ignore")

    sql_user: str
    sql_password: SecretStr


class GatewayPaths(BaseModel):
    """Locations the script works with."""

    repo_root: Path
    qlik_compose: Path

    @property
    def data_dir(self) -> Path:
        """The data directory that Cube mounts."""
        return self.repo_root / ".data" / "qlik-gateway"


def default_qlik_compose() -> Path:
    """Return the Qlik compose path from the environment, or the default under the config directory."""
    configured = os.environ.get(QLIK_COMPOSE_ENV)
    if configured:
        return Path(configured)
    return Path.home() / ".config" / "platform" / "qlik-gateway" / QLIK_COMPOSE_NAME


def cube_files(paths: GatewayPaths) -> list[Path]:
    """Return the compose files of the Cube stack without gateway.

    Args:
        paths: The script locations.

    Returns:
        The Cube spike file and its override.
    """
    return [
        paths.repo_root / "spikes" / "cube-core" / "compose.yml",
        paths.repo_root / "spikes" / "qlik-gateway" / "cube.override.yml",
    ]


def gateway_files(paths: GatewayPaths) -> list[Path]:
    """Return the compose files of the Cube stack with the Qlik gateway.

    Args:
        paths: The script locations.

    Returns:
        The Cube files, the Qlik file and the gateway override.

    Raises:
        FileNotFoundError: When the Qlik compose file is missing.
    """
    if not paths.qlik_compose.exists():
        msg = f"Qlik compose file not found: {paths.qlik_compose}"
        raise FileNotFoundError(msg)
    return [
        *cube_files(paths),
        paths.qlik_compose,
        paths.repo_root / "spikes" / "qlik-gateway" / "gateway.override.yml",
    ]


def compose_env(secrets: CubeSpikeSecrets, account: QlikAccount, paths: GatewayPaths) -> dict[str, str]:
    """Build the ``CUBE_SPIKE_*`` variables that the Cube compose file needs.

    Args:
        secrets: The Cube spike secrets.
        account: The Qlik SQL account, which becomes the Cube SQL user.
        paths: The script locations.

    Returns:
        The variables by name.
    """
    return {
        "CUBE_SPIKE_PG_USER": secrets.pg_user,
        "CUBE_SPIKE_PG_PASSWORD": secrets.pg_password.get_secret_value(),
        "CUBE_SPIKE_PG_READER_PASSWORD": secrets.pg_reader_password.get_secret_value(),
        "CUBE_SPIKE_API_SECRET": secrets.api_secret.get_secret_value(),
        "CUBE_SPIKE_SQL_USER": account.sql_user,
        "CUBE_SPIKE_SQL_PASSWORD": account.sql_password.get_secret_value(),
        "CUBE_SPIKE_ROUTE": ROUTE,
        "CUBE_SPIKE_REFERENCE_DATE": REFERENCE_DATE.isoformat(),
        "CUBE_SPIKE_DATA_DIR": str(paths.data_dir),
    }


def mask_text(text: str, secrets: Iterable[str]) -> str:
    """Replace every secret value in the text by ``***``.

    Args:
        text: Text that may hold a secret.
        secrets: The secret values.

    Returns:
        The text without any secret value.
    """
    for value in sorted(secrets, key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def run_masked(args: list[str], env: Mapping[str, str], secrets: Iterable[str]) -> str:
    """Run a command and hide the secrets in the error output.

    Args:
        args: The command and its arguments.
        env: Extra environment variables on top of the current environment.
        secrets: Secret values to mask.

    Returns:
        Standard output of the command.

    Raises:
        subprocess.CalledProcessError: When the command fails, with the secrets masked.
    """
    hidden = list(secrets)
    result = subprocess.run(  # noqa: S603
        args, capture_output=True, text=True, env={**os.environ, **env}, check=False
    )
    if result.returncode != 0:
        raise subprocess.CalledProcessError(
            result.returncode,
            [mask_text(arg, hidden) for arg in args],
            output=mask_text(result.stdout, hidden),
            stderr=mask_text(result.stderr, hidden),
        )
    return result.stdout


def seed_ods(secrets: CubeSpikeSecrets, pg_port: int) -> None:
    """Create database ods with its roles and project the current gold rows into it.

    ``project`` upserts and deletes rows that are not in the input, so a second run gives the same rows.

    Args:
        secrets: The Cube spike secrets.
        pg_port: The published host port of the spike Postgres.
    """
    writer, reader = f"{ODS_DATABASE}_writer", f"{ODS_DATABASE}_reader"
    target = DatabaseTarget(name=ODS_DATABASE, role=writer, reader_role=reader, ducklake_catalog=False)
    settings = SetupSettings.model_validate(
        {
            "pg_host": LOOPBACK,
            "pg_port": pg_port,
            "pg_user": secrets.pg_user,
            "pg_database": secrets.pg_user,
            "POSTGRES_PASSWORD": secrets.pg_password,
            "databases": [target],
            "passwords": {writer: secrets.pg_writer_password, reader: secrets.pg_reader_password},
        }
    )
    bootstrap_databases(settings)
    setup_catalogs(settings)
    tables = build_tables()
    connection = psycopg2.connect(
        host=LOOPBACK,
        port=pg_port,
        dbname=ODS_DATABASE,
        user=writer,
        password=secrets.pg_writer_password.get_secret_value(),
    )
    with closing(connection) as conn, conn, conn.cursor() as cur:
        project(cur, ODS_TABLES["organisation"], current_rows(tables.organisations))
        project(cur, ODS_TABLES["contract"], current_rows(tables.contracts))


def reference_figures(tables: SpikeTables) -> dict[str, UnitFigures]:
    """Read the platinum figures per unit, plus the root figures under ``TOTAL_KEY``.

    Args:
        tables: The HR frames of the spike.

    Returns:
        Figures per ``org_unit_id`` and the total.
    """
    platinum: pl.DataFrame = tables.platinum
    result = {
        unit: UnitFigures(count, to_fte(fte))
        for unit, count, fte in platinum.select("org_unit_id", "active_employees", "total_fte").iter_rows()
    }
    root = platinum.filter(pl.col("parent_org_unit_id").is_null())["org_unit_id"].item()
    result[TOTAL_KEY] = result[root]
    return result


def parse_psql(output: str) -> dict[str, UnitFigures]:
    """Read ``psql -tAF,`` output with a unit column, or without it for the total.

    Args:
        output: Rows of three columns (unit, count, fte) or two columns (count, fte).

    Returns:
        Figures per unit, or under ``TOTAL_KEY`` for two columns.

    Raises:
        ValueError: When a row has another number of columns.
    """
    rows: list[tuple[str, int | None, Decimal | None]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        fields = line.split(",")
        if len(fields) == TOTAL_COLUMNS:  # the total row has no unit column
            fields = [TOTAL_KEY, *fields]
        if len(fields) != UNIT_COLUMNS:
            msg = f"psql row has {len(fields)} columns, expected 2 or 3: {line}"
            raise ValueError(msg)
        unit, count, fte = fields
        rows.append((unit, int(count) if count else None, Decimal(fte) if fte else None))
    return cube_rows(rows)


def _value(side: UnitFigures, measure: str) -> int | Decimal:
    return side.active_employees if measure == "active_employees" else to_fte(side.total_fte)


def _cell(side: UnitFigures | None, measure: str) -> str:
    return "-" if side is None else str(_value(side, measure))


def _same(reference: UnitFigures | None, cube: UnitFigures | None, measure: str) -> bool:
    if reference is None:
        return False
    if cube is None:
        return _value(reference, measure) == 0
    return _value(reference, measure) == _value(cube, measure)


def render_comparison(reference: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> str:
    """Render the platinum and Cube figures side by side as a Markdown table.

    Args:
        reference: Platinum figures per unit, with the total under ``TOTAL_KEY``.
        cube: Cube figures per unit, with the total under ``TOTAL_KEY``.

    Returns:
        A Markdown table with two rows per unit and the total last.
    """
    keys = sorted((set(reference) | set(cube)) - {TOTAL_KEY})
    if TOTAL_KEY in reference or TOTAL_KEY in cube:
        keys.append(TOTAL_KEY)
    lines = [HEADER]
    for key in keys:
        left, right = reference.get(key), cube.get(key)
        for measure in ("active_employees", "total_fte"):
            verdict = "ja" if _same(left, right, measure) else "nee"
            lines.append(f"| {measure} | {key} | {_cell(left, measure)} | {_cell(right, measure)} | {verdict} |")
    return "\n".join(lines) + "\n"


def closed_report(names: list[str]) -> tuple[bool, str]:
    """Report whether the Qlik route has no container left.

    Args:
        names: Container names of the project.

    Returns:
        ``(True, text)`` when none is left, else ``(False, text)`` with the names.
    """
    if not names:
        return True, f"qlik route: closed, 0 containers in project {PROJECT}"
    return False, f"qlik route: OPEN, {len(names)} containers left in project {PROJECT}: {', '.join(names)}"


class Context(BaseModel):
    """Everything a command needs, built once in ``main``."""

    model_config = ConfigDict(hide_input_in_errors=True)

    paths: GatewayPaths
    env: dict[str, str] = Field(repr=False)
    secret_values: list[str] = Field(repr=False)
    secrets: CubeSpikeSecrets
    account: QlikAccount


def _docker(ctx: Context, args: list[str], extra_env: Mapping[str, str] | None = None) -> str:
    docker = shutil.which("docker")
    if docker is None:
        msg = "the docker CLI is not on PATH"
        raise FileNotFoundError(msg)
    return run_masked([docker, *args], {**ctx.env, **(extra_env or {})}, ctx.secret_values)


def _compose(ctx: Context, files: list[Path], args: list[str], extra_env: Mapping[str, str] | None = None) -> str:
    file_args = [arg for path in files for arg in ("-f", str(path))]
    return _docker(ctx, ["compose", "-p", PROJECT, *file_args, *args], extra_env)


def _write(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _psql(ctx: Context, query: str) -> str:
    conninfo = f"host=cube port={SQL_API_PORT} user={ctx.account.sql_user} dbname={SQL_API_DATABASE}"
    password = ctx.account.sql_password.get_secret_value()
    args = ["exec", "-T", "-e", "PGPASSWORD", "postgres", "psql", conninfo, "-tAF,", "-c", query]
    output = _compose(ctx, cube_files(ctx.paths), args, {"PGPASSWORD": password})
    _write(f"{query}\n{output}")
    return output


def command_check(ctx: Context) -> int:
    """Start Cube, load the ODS and compare the SQL API figures with platinum.

    Args:
        ctx: The command context.

    Returns:
        0 when all figures are equal, else 1.
    """
    files = cube_files(ctx.paths)
    ctx.paths.data_dir.mkdir(parents=True, exist_ok=True)
    _compose(ctx, files, ["up", "-d", "--wait", "postgres"])
    published = _compose(ctx, files, ["port", "postgres", str(POSTGRES_PORT)]).strip()
    seed_ods(ctx.secrets, int(published.rpartition(":")[2]))
    _compose(ctx, files, ["up", "-d", "--wait", "cube"])
    cube = {**parse_psql(_psql(ctx, WORKFORCE_QUERY)), **parse_psql(_psql(ctx, TOTAL_QUERY))}
    reference = reference_figures(build_tables())
    _write(render_comparison(reference, cube))
    differences = compare_figures(reference, cube)
    for difference in differences:
        logger.error("difference: %s", difference)
    return 1 if differences else 0


def command_open(ctx: Context) -> int:
    """Check the figures, then start the Qlik gateway on the Cube network.

    Args:
        ctx: The command context.

    Returns:
        0 when the route is open, else 1.
    """
    files = gateway_files(ctx.paths)
    if command_check(ctx) != 0:
        return 1
    _compose(ctx, files, ["up", "-d"])
    _write(_compose(ctx, files, ["ps"]))
    logs = _compose(ctx, files, ["logs", "--tail", LOG_TAIL, AGENT_SERVICE])
    _write(mask_text(logs, ctx.secret_values))
    return 0


def _container_names(ctx: Context) -> list[str]:
    output = _docker(
        ctx, ["ps", "-a", "--filter", f"label=com.docker.compose.project={PROJECT}", "--format", "{{.Names}}"]
    )
    return [line for line in output.splitlines() if line.strip()]


def _down(ctx: Context) -> bool:
    """Take the stack down with the gateway files when they work; return True when that worked."""
    if not ctx.paths.qlik_compose.exists():
        _compose(ctx, cube_files(ctx.paths), ["down", "-v", "--remove-orphans"])
        return True
    files = gateway_files(ctx.paths)
    try:
        _compose(ctx, files, ["config", "--quiet"])
    except subprocess.CalledProcessError as err:
        logger.exception("the gateway files do not validate, falling back to the Cube files: %s", err.stderr)
        _compose(ctx, cube_files(ctx.paths), ["down", "-v", "--remove-orphans"])
        return False
    _compose(ctx, files, ["down", "-v", "--remove-orphans"])
    return True


def command_close(ctx: Context) -> int:
    """Remove the whole stack and its data directory, then report whether any container is left.

    Args:
        ctx: The command context.

    Returns:
        0 when no container is left, else 1.
    """
    clean = _down(ctx)
    shutil.rmtree(ctx.paths.data_dir, ignore_errors=True)
    names = _container_names(ctx)
    if not clean and names:
        _docker(ctx, ["rm", "-f", *names])
        names = _container_names(ctx)
    closed, report = closed_report(names)
    _write(report)
    return 0 if closed else 1


COMMANDS = {"check": command_check, "open": command_open, "close": command_close}


def main(argv: list[str] | None = None) -> int:
    """Build the settings once and run one command.

    Args:
        argv: Command line arguments, ``sys.argv[1:]`` when None.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=sorted(COMMANDS))
    command = parser.parse_args(argv).command
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    paths = GatewayPaths(repo_root=REPO_ROOT, qlik_compose=default_qlik_compose())
    secrets, account = CubeSpikeSecrets(), QlikAccount()
    values = [
        value.get_secret_value()
        for value in (
            secrets.pg_password,
            secrets.pg_writer_password,
            secrets.pg_reader_password,
            secrets.api_secret,
            account.sql_password,
        )
    ]
    ctx = Context(
        paths=paths,
        env=compose_env(secrets, account, paths),
        secret_values=values,
        secrets=secrets,
        account=account,
    )
    try:
        return COMMANDS[command](ctx)
    except (FileNotFoundError, subprocess.CalledProcessError) as err:
        stderr = getattr(err, "stderr", "") or ""
        logger.exception("%s failed%s", command, f": {stderr}" if stderr else "")
        return 1


if __name__ == "__main__":
    sys.exit(main())
