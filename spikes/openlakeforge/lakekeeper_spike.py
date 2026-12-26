# SPDX-License-Identifier: MPL-2.0
"""OpenLakeForge spike (#602): is the DuckDB plus PyIceberg commit atomic, and does it work with Lakekeeper?

Runs each scenario against a fresh warehouse and logs one ``RESULT`` line per scenario.
Without arguments it runs the version set ``olf`` in this environment and then ``polder`` in an environment of its own.
"""

import argparse
import importlib.metadata
import json
import logging
import multiprocessing
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import duckdb
import pyarrow as pa
from pyarrow import fs
from pyiceberg.catalog import load_catalog
from pyiceberg.exceptions import NoSuchTableError, SignError
from requests import HTTPError

if TYPE_CHECKING:
    from pyiceberg.catalog import Catalog
    from pyiceberg.table import Table

logger = logging.getLogger("lakekeeper_spike")

PROJECT_ID = "00000000-0000-0000-0000-000000000000"
REGION = "local-01"
# The model lies in the product folder models/spike, and OpenLakeForge names the schema after it.
NAMESPACE = "spike_gold"
ORDERS = "gold_orders"
ROWS = 5_000_000
SMALL_ROWS = 1_000
CHUNK_BYTES = 16 * 1024 * 1024
KILL_AFTER_CHUNKS = 2
ERROR_LENGTH = 300
DELEGATION_HEADER = "X-Iceberg-Access-Delegation"

# The versions of uv.lock on 26 December 2026.
POLDER_PACKAGES = (
    "duckdb==2.0.0",
    "dbt-core==1.11.14",
    "dbt-adapters==1.24.5",
    "dbt-common==1.39.0",
    "dbt-duckdb==1.11.1",
    "pyiceberg[s3fs,pyarrow]==0.12.0",
    "pyiceberg-core==0.11.0",
    "pyarrow==24.0.0",
    "s3fs==2026.6.0",
)
POLDER_PYTHON = "3.13"

Fields = dict[str, object]


@dataclass(frozen=True)
class TableState:
    """What a table holds, and which objects lie below its location."""

    rows: int
    snapshot_id: int | None
    snapshots: int
    metadata_files: int
    data_files: int
    orphan_objects: int


@dataclass(frozen=True)
class Lake:
    """A warehouse in Lakekeeper and how a client reaches its files."""

    warehouse: str
    output: str

    def catalog(self) -> "Catalog":
        """Open the warehouse with PyIceberg, with the key of the store."""
        return load_catalog("spike", **self.properties())

    def properties(self) -> dict[str, str | None]:
        """Return the PyIceberg properties of the keyed output in ``dbt/profiles.yml``."""
        return {
            "type": "rest",
            "uri": f"{os.environ['LAKEKEEPER_URL']}/catalog",
            "warehouse": self.warehouse,
            f"header.{DELEGATION_HEADER}": None,
            "s3.endpoint": os.environ["SPIKE_S3_ENDPOINT"],
            "s3.region": REGION,
            "s3.access-key-id": os.environ["SPIKE_S3_ACCESS_KEY_ID"],
            "s3.secret-access-key": os.environ["SPIKE_S3_SECRET_ACCESS_KEY"],
        }


@dataclass(frozen=True)
class Run:
    """One version set against its warehouse."""

    versions: str
    lake: Lake
    project: Path


@dataclass(frozen=True)
class Build:
    """How a dbt build ended."""

    returncode: int
    error: str

    def outcome(self) -> str:
        """Return ``ok`` only after exit 0, and else the error, or the exit code of a build without one."""
        if self.returncode == 0:
            return "ok"
        return self.error or f"exit {self.returncode}"


class InvalidKillError(RuntimeError):
    """The process was not killed while it wrote, so the scenario proves nothing."""

    def __init__(self, returncode: int | None, new_data_files: int) -> None:
        """Name the exit code and the number of new data files."""
        super().__init__(f"returncode {returncode}, new data files {new_data_files}")


class SetupError(RuntimeError):
    """The stack or the dbt project does not work, so no scenario can run."""


def kill_is_valid(returncode: int | None, new_files: int) -> bool:
    """Tell whether a process ended by SIGKILL after it wrote at least one data file."""
    return returncode == -signal.SIGKILL and new_files > 0


def short(text: str) -> str:
    """Return the text on one line, cut to the error length."""
    return " ".join(text.split())[:ERROR_LENGTH]


def describe(err: Exception) -> str:
    """Return the type and the message of an error on one line."""
    return short(f"{type(err).__name__}: {err}")


def is_outcome(err: Exception) -> bool:
    """Tell whether an error comes from a library under test. PyIceberg has no base class for its errors."""
    return type(err).__module__.split(".")[0] in {"pyiceberg", "_duckdb", "duckdb", "floe"}


def attempt(action: Callable[[], object]) -> str:
    """Run a step that may fail, and return ``ok`` or the error of the library.

    Raises:
        Exception: If the error is a bug of the spike or a broken setup.
    """
    try:
        action()
    except Exception as err:
        if not is_outcome(err):
            raise
        return describe(err)
    return "ok"


# --- State of a table and the store ---


def store() -> fs.S3FileSystem:
    """Return the file system of the store."""
    return fs.S3FileSystem(
        access_key=os.environ["SPIKE_S3_ACCESS_KEY_ID"],
        secret_key=os.environ["SPIKE_S3_SECRET_ACCESS_KEY"],
        endpoint_override=os.environ["SPIKE_S3_ENDPOINT"],
        region=REGION,
        allow_bucket_creation=True,
    )


def list_objects(prefix: str) -> set[str]:
    """Return the paths of all objects below ``prefix``, as ``bucket/key``."""
    selector = fs.FileSelector(prefix.removeprefix("s3://"), recursive=True, allow_not_found=True)
    return {info.path for info in store().get_file_info(selector) if info.is_file}


def warehouse_objects(lake: Lake) -> set[str]:
    """Return the paths of all objects of the warehouse, also of tables that the catalog does not know."""
    return list_objects(f"{os.environ['SPIKE_S3_BUCKET']}/{lake.warehouse}")


def data_files(objects: set[str]) -> set[str]:
    """Return the Parquet files with rows. DuckDB also writes Parquet files that only list deleted rows."""
    return {path for path in objects if path.endswith(".parquet") and not path.endswith("-deletes.parquet")}


def referenced_objects(table: "Table") -> set[str]:
    """Return every object that the metadata of the table names, for all its snapshots."""
    metadata = table.metadata
    paths = {table.metadata_location}
    paths |= {entry.metadata_file for entry in metadata.metadata_log}
    paths |= {snapshot.manifest_list for snapshot in metadata.snapshots}
    if metadata.snapshots:
        paths |= set(table.inspect.all_manifests()["path"].to_pylist())
        paths |= set(table.inspect.all_files()["file_path"].to_pylist())
    return {path.removeprefix("s3://") for path in paths}


def first_column(table: "Table") -> pa.ChunkedArray:
    """Read the first column of every row from the data files."""
    name = table.schema().fields[0].name
    return table.scan(selected_fields=(name,)).to_arrow()[name]


def table_state(table: "Table") -> TableState:
    """Read the rows of the table, and count its snapshots and the objects below its location."""
    objects = list_objects(table.location())
    snapshot = table.current_snapshot()
    return TableState(
        rows=len(first_column(table)),
        snapshot_id=snapshot.snapshot_id if snapshot else None,
        snapshots=len(table.metadata.snapshots),
        metadata_files=sum(".metadata.json" in path for path in objects),
        data_files=len(data_files(objects)),
        orphan_objects=len(objects - referenced_objects(table)),
    )


def load(lake: Lake, name: str) -> "Table":
    """Load a table of the Gold namespace."""
    return lake.catalog().load_table((NAMESPACE, name))


def log_state(moment: str, state: TableState | None) -> None:
    """Log the state of a table before or after a step."""
    logger.info("STATE %s %s", moment, json.dumps(asdict(state)) if state else "no table")


def changes(before: TableState, after: TableState) -> Fields:
    """Return the state after a step, and what the step added."""
    return {
        "same_snapshot": before.snapshot_id == after.snapshot_id,
        "rows_before": before.rows,
        "rows_after": after.rows,
        "new_snapshots": after.snapshots - before.snapshots,
        "new_metadata_files": after.metadata_files - before.metadata_files,
        "new_data_files": after.data_files - before.data_files,
        "new_orphans": after.orphan_objects - before.orphan_objects,
    }


# --- Lakekeeper ---


def request_json(url: str, body: Fields | None = None, headers: dict[str, str] | None = None) -> tuple[int, str]:
    """Send a GET, or a POST with a JSON body, and return the status and the response text."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        url, data=data, headers={"Content-Type": "application/json"} | (headers or {})
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read().decode()
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode()


def create_warehouse(name: str, *, sts: bool = False, remote_signing: bool = False) -> None:
    """Create a warehouse in Lakekeeper. The defaults are those of ``src/srdp/setup/lakekeeper.py``.

    Raises:
        SetupError: If Lakekeeper refuses it.
    """
    body: Fields = {
        "warehouse-name": name,
        "project-id": PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": os.environ["SPIKE_S3_BUCKET"],
            "key-prefix": name,
            "endpoint": os.environ["SPIKE_S3_ENDPOINT"],
            "region": REGION,
            "path-style-access": True,
            "flavor": "s3-compat",
            "sts-enabled": sts,
            "remote-signing-enabled": remote_signing,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": os.environ["SPIKE_S3_ACCESS_KEY_ID"],
            "aws-secret-access-key": os.environ["SPIKE_S3_SECRET_ACCESS_KEY"],
        },
        "delete-profile": {"type": "hard"},
    }
    status, text = request_json(f"{os.environ['LAKEKEEPER_URL']}/management/v1/warehouse", body)
    if status != 201:  # noqa: PLR2004 - HTTP Created
        msg = f"Lakekeeper refused warehouse {name}: HTTP {status} {short(text)}"
        raise SetupError(msg)


def offered_config(lake: Lake, table: str, delegation: str | None) -> str:
    """Return the names of the settings that Lakekeeper sends with a table, for one value of the delegation header.

    Args:
        lake: The warehouse.
        table: Name of the table.
        delegation: Value of the header, or None to send no header.
    """
    root = f"{os.environ['LAKEKEEPER_URL']}/catalog/v1"
    _, text = request_json(f"{root}/config?warehouse={lake.warehouse}")
    config = json.loads(text)
    prefix = (config["defaults"] | config["overrides"])["prefix"]
    headers = {DELEGATION_HEADER: delegation} if delegation else None
    status, text = request_json(f"{root}/{prefix}/namespaces/{NAMESPACE}/tables/{table}", headers=headers)
    if status != 200:  # noqa: PLR2004 - HTTP OK
        return f"HTTP {status} {short(text)}"
    return ",".join(sorted(json.loads(text).get("config") or {})) or "none"


# --- Builds ---


def prepare_project() -> Path:
    """Copy the dbt project to a writable directory, install its local package and parse it.

    Raises:
        SetupError: If dbt cannot install or parse the project.
    """
    project = Path(tempfile.mkdtemp()) / "dbt"
    shutil.copytree(Path(__file__).parent / "dbt", project)
    for command in ("deps", "parse"):
        done = run_dbt(project, "unused", command, "--vars", json.dumps({"rows": 0}))
        if done.returncode:
            msg = f"dbt {command} failed: {short(done.stdout[-ERROR_LENGTH:] + done.stderr)}"
            raise SetupError(msg)
    return project


def run_dbt(project: Path, warehouse: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a dbt command in a process of its own."""
    variables = {
        "SPIKE_WAREHOUSE": warehouse,
        "SPIKE_KILL_AFTER_CHUNKS": str(KILL_AFTER_CHUNKS),
        "DBT_PROFILES_DIR": str(project),
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        "DBT_USE_COLORS": "false",
    }
    return subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "-m", "dbt.cli.main", *args],
        cwd=project,
        env=os.environ | variables,
        capture_output=True,
        text=True,
        check=False,
    )


def build(run: Run, variables: Fields, *, output: str | None = None) -> Build:
    """Run dbt in a process of its own.

    Args:
        run: The version set, the warehouse and the dbt project.
        variables: The variables of the model.
        output: Output of the profile, or None for the output of the warehouse.

    Returns:
        The exit code, which is -9 after a SIGKILL, and the error of the model.
    """
    results = run.project / "target" / "run_results.json"
    results.unlink(missing_ok=True)
    target = output or run.lake.output
    done = run_dbt(run.project, run.lake.warehouse, "run", "--target", target, "--vars", json.dumps(variables))
    if done.returncode == 0:
        return Build(0, "")
    message = (
        json.loads(results.read_text())["results"][0]["message"] or ""
        if results.exists()
        else done.stdout[-ERROR_LENGTH:]
    )
    # The result line holds a cut version.
    logger.info("DBT ERROR %s", " ".join(message.split()))
    return Build(done.returncode, short(message))


def build_and_compare(run: Run, variables: Fields, *, output: str | None = None) -> Fields:
    """Rebuild the orders and return how dbt ended and what changed."""
    before = table_state(load(run.lake, ORDERS))
    log_state("before", before)
    done = build(run, variables, output=output)
    after = table_state(load(run.lake, ORDERS))
    log_state("after", after)
    fields: Fields = {"exit": done.returncode} | changes(before, after)
    return fields | ({"error": done.outcome()} if done.returncode > 0 else {})


# --- Scenarios ---


def first_build(run: Run) -> Fields:
    """Build a table that does not exist."""
    log_state("before", None)
    done = build(run, {"rows": ROWS})
    if done.returncode:
        return {"exit": done.returncode, "error": done.outcome()}
    after = table_state(load(run.lake, ORDERS))
    log_state("after", after)
    return {"exit": 0} | asdict(after)


def rebuild(run: Run) -> Fields:
    """Build the same table again."""
    return build_and_compare(run, {"rows": ROWS})


def sql_error(run: Run) -> Fields:
    """Build a model that names a column that does not exist."""
    before = warehouse_objects(run.lake)
    fields = build_and_compare(run, {"rows": ROWS, "columns": "no_such_column"})
    return fields | {"new_objects": len(warehouse_objects(run.lake) - before)}


def error_while_writing(run: Run) -> Fields:
    """Build a model that fails on its last row."""
    late_error = f"case when id = {ROWS - 1} then error('late row') else id end as order_id"
    return build_and_compare(run, {"rows": ROWS, "columns": late_error})


def killed_while_writing(run: Run) -> Fields:
    """Kill the build after some chunks are in the store.

    Raises:
        InvalidKillError: If the build ended in another way, or wrote nothing.
    """
    before = data_files(warehouse_objects(run.lake))
    fields = build_and_compare(run, {"rows": ROWS}, output="killing")
    returncode = cast("int", fields["exit"])
    require_kill(returncode, data_files(warehouse_objects(run.lake)) - before)
    return fields


def require_kill(returncode: int | None, new_files: set[str]) -> None:
    """Refuse a kill that proves nothing.

    Raises:
        InvalidKillError: If the exit code is not -9, or no data file was written.
    """
    if not kill_is_valid(returncode, len(new_files)):
        raise InvalidKillError(returncode, len(new_files))


def killed_first_build(run: Run) -> Fields:
    """Kill the first build of a table, and then build it without a kill.

    Raises:
        InvalidKillError: If the first build ended in another way, or wrote nothing.
    """
    name = "gold_killed_first"
    before = warehouse_objects(run.lake)
    log_state("before", None)
    done = build(run, {"rows": ROWS, "table": name}, output="killing")
    left = warehouse_objects(run.lake) - before
    require_kill(done.returncode, data_files(left))
    try:
        load(run.lake, name)
        lookup = "table exists"
    except NoSuchTableError:
        lookup = "NoSuchTableError"
    log_state("after", None if lookup == "NoSuchTableError" else table_state(load(run.lake, name)))
    again = build(run, {"rows": SMALL_ROWS, "table": name})
    fields: Fields = {"exit": done.returncode, "load_table": lookup, "objects_left": len(left)}
    fields |= {"data_files_left": len(data_files(left)), "next_build_exit": again.returncode}
    if again.returncode:
        return fields | {"error": again.outcome()}
    location = load(run.lake, name).location().removeprefix("s3://")
    return fields | {"left_below_next_table": sum(path.startswith(f"{location}/") for path in left)}


def rebuild_after_kill(run: Run) -> Fields:
    """Build the table normally after a killed build, with another number of rows."""
    rows = ROWS - 1_000_000
    fields = build_and_compare(run, {"rows": rows})
    ids = first_column(load(run.lake, ORDERS))
    right = ids.combine_chunks().sort().equals(pa.array(range(rows), pa.int64()))
    return fields | {"right_ids": right}


SCHEMA_BASE = "id::integer as id, 'a' as name, 1.5::decimal(18, 2) as amount"
# Each change starts from the columns of the one before it.
SCHEMA_CHANGES = {
    "drop_column": "id::integer as id, 1.5::decimal(18, 2) as amount",
    "add_column": "id::integer as id, 1.5::decimal(18, 2) as amount, true as paid",
    "int_to_bigint": "id::bigint as id, 1.5::decimal(18, 2) as amount, true as paid",
    "decimal_to_varchar": "id::bigint as id, '1.5' as amount, true as paid",
}


def schema_change(run: Run) -> Fields:
    """Rebuild a table with other columns, one change at a time."""
    name = "gold_schema"
    first = build(run, {"rows": SMALL_ROWS, "table": name, "columns": SCHEMA_BASE})
    if first.returncode:
        return {"error": first.outcome()}
    before = table_state(load(run.lake, name))
    log_state("before", before)
    fields: Fields = {}
    for change, columns in SCHEMA_CHANGES.items():
        done = build(run, {"rows": SMALL_ROWS, "table": name, "columns": columns})
        table = load(run.lake, name)
        after = table_state(table)
        log_state(f"after {change}", after)
        logger.info("COLUMNS %s %s", change, ", ".join(f"{f.name}:{f.field_type}" for f in table.schema().fields))
        fields[change] = done.outcome()
        fields[f"{change}_metadata_files"] = after.metadata_files - before.metadata_files
        before = after
    return fields


def interferences(lake: Lake, name: str) -> dict[str, Callable[[], object]]:
    """Return the commits that another writer can do on the table ``name``."""

    def rows() -> pa.Table:
        return pa.table({"order_id": pa.array([-1], pa.int64())})

    return {
        "append": lambda: load(lake, name).append(rows()),
        "overwrite": lambda: load(lake, name).overwrite(rows()),
        "property": lambda: load(lake, name).transaction().set_properties(other="yes").commit_transaction(),
    }


def conflicting_commit(run: Run) -> Fields:
    """Let another writer commit after the plugin wrote its chunks and before it commits."""
    from openlakeforge_runtime.dbt import duckdb_iceberg  # noqa: PLC0415 - only in the runner

    class InterruptedPlugin(duckdb_iceberg.Plugin):
        """The plugin of OpenLakeForge with a commit of another writer before its own."""

        def _chunks(self, reader: pa.RecordBatchReader):  # noqa: ANN202
            yield from super()._chunks(reader)
            other_commit()

    fields: Fields = {}
    for kind in ("append", "overwrite", "property"):
        name = f"gold_conflict_{kind}"
        first = build(run, {"rows": SMALL_ROWS, "table": name, "columns": "id::bigint as order_id"})
        if first.returncode:
            return fields | {"error": first.outcome()}
        other_commit = interferences(run.lake, name)[kind]
        plugin = InterruptedPlugin("duckdb_iceberg", run.lake.properties() | {"chunk_bytes": CHUNK_BYTES})
        plugin.configure_connection(duckdb.connect())
        relation = SimpleNamespace(schema=NAMESPACE, identifier=name)
        sql = f"select id::bigint as order_id from range({SMALL_ROWS * 2}) as source (id)"  # noqa: S608
        log_state(f"before {kind}", table_state(load(run.lake, name)))
        target = SimpleNamespace(relation=relation, config={"sql": sql})
        fields[kind] = attempt(partial(plugin.store, target))
        table = load(run.lake, name)
        after = table_state(table)
        log_state(f"after {kind}", after)
        fields[f"{kind}_rows"] = after.rows
        fields[f"{kind}_other_kept"] = (
            table.properties.get("other") == "yes" if kind == "property" else -1 in first_column(table).to_pylist()
        )
    return fields


ORDERS_COLUMNS = "order_id BIGINT, customer VARCHAR, amount DECIMAL(18, 2), order_date DATE, created_at TIMESTAMP"
ORDERS_SQL = f"""
    select id::bigint as order_id, 'customer-' || (id % 100000) as customer,
        (id % 100000 / 100)::decimal(18, 2) as amount, date '2026-01-01' + (id % 365)::integer as order_date,
        timestamp '2026-01-01' + to_seconds(id) as created_at
    from range({ROWS}) as source (id)
"""  # noqa: S608 - fixed number


def attached(lake: Lake) -> duckdb.DuckDBPyConnection:
    """Attach the warehouse in DuckDB as ``src/srdp/io/iceberg.py`` does, without a login."""
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL avro; LOAD avro; INSTALL iceberg; LOAD iceberg")
    con.execute(
        "CREATE SECRET store (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'path', USE_SSL false)",
        [
            os.environ["SPIKE_S3_ACCESS_KEY_ID"],
            os.environ["SPIKE_S3_SECRET_ACCESS_KEY"],
            REGION,
            os.environ["SPIKE_S3_ENDPOINT"].split("://")[-1],
        ],
    )
    con.execute(
        f"ATTACH '{lake.warehouse}' AS lake (TYPE iceberg, ENDPOINT '{os.environ['LAKEKEEPER_URL']}/catalog', "
        "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none')"
    )
    return con


def delete_insert(lake: Lake, ref: str, *, kill: bool) -> None:
    """Replace the rows as ``IcebergCatalog.replace_table`` does, and stop before the commit when ``kill`` is set."""
    con = attached(lake)
    con.execute("BEGIN")
    con.execute(f"DELETE FROM {ref}")  # noqa: S608 - fixed name
    con.execute(f"INSERT INTO {ref} BY NAME {ORDERS_SQL}")
    if kill:
        os.kill(os.getpid(), signal.SIGKILL)
    con.execute("COMMIT")


def killed_delete_insert(run: Run) -> Fields:
    """Kill the DELETE plus INSERT that polder has, and then run it to the end.

    Raises:
        InvalidKillError: If the process ended in another way, or wrote nothing.
    """
    name = "gold_delete_insert"
    ref = f"lake.{NAMESPACE}.{name}"
    con = attached(run.lake)
    # CREATE TABLE AS fails in DuckDB 1.5.6, so the table under test is made and filled in two steps.
    create_as = attempt(lambda: con.execute(f"CREATE TABLE {ref}_as AS SELECT 1::bigint AS order_id"))
    con.execute(f"CREATE TABLE {ref} ({ORDERS_COLUMNS})")
    con.execute(f"INSERT INTO {ref} BY NAME {ORDERS_SQL}")
    before = table_state(load(run.lake, name))
    log_state("before", before)
    old_files = data_files(list_objects(load(run.lake, name).location()))
    process = multiprocessing.get_context("spawn").Process(
        target=delete_insert, args=(run.lake, ref), kwargs={"kill": True}
    )
    process.start()
    process.join()
    table = load(run.lake, name)
    killed = table_state(table)
    log_state("after kill", killed)
    require_kill(process.exitcode, data_files(list_objects(table.location())) - old_files)
    delete_insert(run.lake, ref, kill=False)
    replaced = table_state(load(run.lake, name))
    log_state("after replace", replaced)
    replace = changes(killed, replaced)
    fields: Fields = {"exit": process.exitcode} | changes(before, killed)
    return fields | {f"replace_{key}": replace[key] for key in replace} | {"create_table_as": create_as}


def delegation(run: Run) -> Fields:
    """Build with the output of the warehouse, read the table in a second build, and list what Lakekeeper sends."""
    name = f"gold_{run.lake.output}"
    done = build(run, {"rows": SMALL_ROWS, "table": name})
    if done.returncode:
        return {"exit": done.returncode, "error": done.outcome()}
    after = table_state(load(run.lake, name))
    log_state("after", after)
    # DuckDB reads this source itself, as a Gold model reads Silver.
    source = f"id::bigint as order_id, (select sum(order_id) from lake.{NAMESPACE}.{name}) as total"  # noqa: S608
    reading = build(run, {"rows": SMALL_ROWS, "table": f"{name}_from_lake", "columns": source})
    return {
        "exit": 0,
        "rows": after.rows,
        "read_by_duckdb": reading.outcome(),
        "config_without_header": offered_config(run.lake, name, None),
        "config_vended": offered_config(run.lake, name, "vended-credentials"),
        "config_remote_signing": offered_config(run.lake, name, "remote-signing"),
    }


def vended(run: Run) -> Fields:
    """Build with vended credentials on a warehouse with STS, with remote signing only, and with neither."""
    lake = Lake(f"{run.lake.warehouse}-sts", "vended")
    create_warehouse(lake.warehouse, sts=True)
    fields = delegation(Run(run.versions, lake, run.project))
    signing = Lake(f"{run.lake.warehouse}-signing", "vended")
    create_warehouse(signing.warehouse, remote_signing=True)
    signed = delegation(Run(run.versions, signing, run.project))
    fields |= {f"signing_{key}": signed[key] for key in signed}
    if "error" not in signed:
        # This table is opened with the key of the store, as the keyed output does.
        table = load(signing, "gold_vended")
        fields |= {"signing_file_access_with_key": type(table.io).__name__, "signing_delete": delete_attempt(table)}
    plain = build(run, {"rows": SMALL_ROWS, "table": "gold_vended"}, output="vended")
    return fields | {"neither": plain.outcome()}


def keyed(run: Run) -> Fields:
    """Build with the key of the store, and write once more with the default delegation header of PyIceberg."""
    fields = delegation(run)
    if "error" in fields:
        return fields
    properties = {key: value for key, value in run.lake.properties().items() if DELEGATION_HEADER not in key}
    table = load_catalog("spike", **properties).load_table((NAMESPACE, "gold_keyed"))
    fields["file_access_with_key"] = type(load(run.lake, "gold_keyed").io).__name__
    fields["write_with_default_header"] = attempt(lambda: table.append(table.scan().to_arrow()))
    return fields


def delete_attempt(table: "Table") -> str:
    """Delete an object below the table with the file access that Lakekeeper gives, as maintenance does."""
    try:
        table.io.delete(f"{table.location()}/data/no-such-file.parquet")
    except SignError as err:
        # The answer of Lakekeeper is only on the HTTP error below.
        return short(err.__cause__.response.text) if isinstance(err.__cause__, HTTPError) else describe(err)
    return "ok"


def maintenance(run: Run) -> Fields:
    """Maintain the orders with Floe, first with its floors and then without."""
    import floe  # noqa: PLC0415 - only in the version set olf
    from floe.config.storage import StorageDefinition  # noqa: PLC0415
    from floe.maintain import expire_snapshots, remove_orphans  # noqa: PLC0415

    # Floe lists the store with the credentials of the process.
    os.environ["AWS_ACCESS_KEY_ID"] = os.environ["SPIKE_S3_ACCESS_KEY_ID"]
    os.environ["AWS_SECRET_ACCESS_KEY"] = os.environ["SPIKE_S3_SECRET_ACCESS_KEY"]
    storage = StorageDefinition(
        name="spike",
        type="s3",
        bucket=None,
        region=REGION,
        account=None,
        container=None,
        prefix=None,
        endpoint=os.environ["SPIKE_S3_ENDPOINT"],
        path_style_access=True,
    )
    table = load(run.lake, ORDERS)
    before, objects = table_state(table), list_objects(table.location())
    log_state("before", before)
    fields: Fields = {}
    below = partial(floe.maintain_table, table, storage=storage, older_than_days=0, retain_last=1, orphan_delay_days=0)
    fields["below_floor"] = attempt(below)
    floored = floe.maintain_table(table, storage=storage)
    fields |= {"floor_expired": floored["expired_snapshots"], "floor_orphans": len(floored["orphan_files"])}
    fields["floor_objects_deleted"] = len(objects - list_objects(table.location()))

    expired, _ = expire_snapshots(table, 0, 1, dry_run=False)
    after_expiry = load(run.lake, ORDERS)
    fields |= {"expired": expired, "expiry_objects_deleted": len(objects - list_objects(table.location()))}
    log_state("after expiry", table_state(after_expiry))
    orphans = remove_orphans(after_expiry, storage, 0, dry_run=False)
    left = list_objects(table.location())
    after = table_state(load(run.lake, ORDERS))
    log_state("after orphans", after)
    return fields | {
        "orphans_reported": len(orphans),
        "orphans_still_in_store": len({uri.removeprefix("s3://") for uri, _ in orphans} & left),
        "objects_before": len(objects),
        "objects_after": len(left),
        "rows_before": before.rows,
        "rows_after": after.rows,
        "orphans_after": after.orphan_objects,
    }


SCENARIOS: dict[str, Callable[[Run], Fields]] = {
    "first-build": first_build,
    "rebuild": rebuild,
    "sql-error": sql_error,
    "error-while-writing": error_while_writing,
    "killed-while-writing": killed_while_writing,
    "killed-first-build": killed_first_build,
    "rebuild-after-kill": rebuild_after_kill,
    "schema-change": schema_change,
    "conflicting-commit": conflicting_commit,
    "killed-delete-insert": killed_delete_insert,
    "vended": vended,
    "keyed": keyed,
    "maintenance": maintenance,
}
KILL_SCENARIOS = ("killed-while-writing", "killed-first-build", "killed-delete-insert")
POLDER_SCENARIOS = ("first-build", "rebuild", "killed-while-writing", "rebuild-after-kill", "killed-delete-insert")


# --- Entry point ---


def result_line(scenario: str, versions: str, fields: Fields) -> str:
    """Return the ``RESULT`` line. A text with a space is quoted."""
    values = {key: str(value) for key, value in fields.items()}
    pairs = [f"{key}={json.dumps(value) if ' ' in value else value}" for key, value in values.items()]
    return " ".join(["RESULT", scenario, f"versions={versions}", *pairs])


def report(run: Run, scenario: str) -> bool:
    """Run one scenario and log its result.

    Returns:
        False when the scenario proves nothing: any error of a kill scenario, or an error of the spike or its setup.
        An error of a library under test is an outcome.
    """
    logger.info("--- %s", scenario)
    valid = True
    fields: Fields
    try:
        fields = SCENARIOS[scenario](run)
    except Exception as err:  # noqa: BLE001 - every error ends in the result line
        kind = "invalid" if scenario in KILL_SCENARIOS else "error" if is_outcome(err) else "broken"
        fields = {kind: describe(err)}
        valid = kind == "error"
    logger.info("%s", result_line(scenario, run.versions, fields))
    return valid


def log_versions(versions: str) -> None:
    """Log every installed package, because only the direct ones are pinned, and the DuckDB extensions."""
    packages = sorted(f"{dist.name}=={dist.version}" for dist in importlib.metadata.distributions())
    logger.info("VERSIONS %s python==%s %s", versions, platform.python_version(), " ".join(packages))
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL avro; LOAD avro; INSTALL iceberg; LOAD iceberg")
    rows = con.execute(
        "SELECT extension_name, extension_version FROM duckdb_extensions() "
        "WHERE extension_name IN ('httpfs', 'avro', 'iceberg') ORDER BY 1"
    ).fetchall()
    logger.info("EXTENSIONS %s %s", versions, " ".join(f"{name}=={version}" for name, version in rows))


def run_version_set(versions: str, scenarios: tuple[str, ...]) -> bool:
    """Run the scenarios in this environment against a new warehouse.

    Returns:
        Whether every scenario was valid.
    """
    log_versions(versions)
    store().create_dir(os.environ["SPIKE_S3_BUCKET"])
    # Lakekeeper refuses a second bootstrap, which changes nothing.
    request_json(f"{os.environ['LAKEKEEPER_URL']}/management/v1/bootstrap", {"accept-terms-of-use": True})
    lake = Lake(f"{versions}-{time.strftime('%H%M%S')}", "keyed")
    create_warehouse(lake.warehouse)
    run = Run(versions, lake, prepare_project())
    valid = [report(run, scenario) for scenario in scenarios]
    return all(valid)


def run_polder_set() -> bool:
    """Run this script in an environment with the versions of polder."""
    command = ["uv", "run", "--isolated", "--no-project", f"--python={POLDER_PYTHON}"]
    command += [f"--with={package}" for package in POLDER_PACKAGES]
    command += ["python", __file__, "polder"]
    return subprocess.run(command, check=False).returncode == 0  # noqa: S603 - fixed command


def main() -> int:
    """Run the version sets.

    Returns:
        0, also when a library fails in a scenario, or 1 when a scenario proves nothing.
    """
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stdout)
    logger.setLevel(logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("versions", nargs="?", choices=("olf", "polder"), help="run only this version set, here")
    parser.add_argument("scenarios", nargs="*", help="run only these scenarios")
    args = parser.parse_args()
    every = POLDER_SCENARIOS if args.versions == "polder" else tuple(SCENARIOS)
    valid = run_version_set(args.versions or "olf", tuple(args.scenarios) or every)
    if args.versions is None:
        valid = run_polder_set() and valid
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())
