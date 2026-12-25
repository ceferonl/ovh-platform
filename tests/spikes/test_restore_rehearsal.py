# SPDX-License-Identifier: MPL-2.0
"""Rehearsal of the recovery test (#383): the cluster dump and the DuckLake data path, with containers.

Runs only with SRDP_SPIKE_RESTORE=1, because it starts two PostgreSQL servers, S3 storage and the hr image.
With SRDP_SPIKE_FILM_DIR the video of the rehearsal stays in that folder.
"""

import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import httpx
import pytest

SPIKE = Path(__file__).resolve().parents[2] / "spikes" / "restore-test"
sys.path.insert(0, str(SPIKE))

import rt_compare  # noqa: E402
import rt_dump  # noqa: E402
import rt_film  # noqa: E402
import rt_stand  # noqa: E402
from tests.spikes import restore_film_site  # noqa: E402

from srdp.orchestration.chain import CHAIN_JOB_NAME  # noqa: E402

COMPOSE_FILE = SPIKE / "compose.yml"
PROBE_FILE = SPIKE / "probe_stand.py"
DOCKER = shutil.which("docker")
COMMAND_TIMEOUT_S = 420
BUILD_TIMEOUT_S = 1800
LAKE_PREFIX = "ducklake"
OLD_PATH = rt_dump.lake_path("lake-old", LAKE_PREFIX)
NEW_PATH = rt_dump.lake_path("lake-new", LAKE_PREFIX)
SECRET_NAMES = (
    "REHEARSAL_SUPERUSER_PASSWORD",
    "REHEARSAL_REPLICATION_PASSWORD",
    "REHEARSAL_DUCKLAKE_WRITER_PASSWORD",
    "REHEARSAL_DUCKLAKE_READER_PASSWORD",
    "REHEARSAL_ODS_WRITER_PASSWORD",
    "REHEARSAL_ODS_READER_PASSWORD",
    "REHEARSAL_HR_PASSWORD",
    "REHEARSAL_S3_KEY_ID",
    "REHEARSAL_S3_SECRET",
)
OLD = {"REHEARSAL_DB_HOST": "db-old", "REHEARSAL_BUCKET": "lake-old"}
NEW = {"REHEARSAL_DB_HOST": "db-new", "REHEARSAL_BUCKET": "lake-new"}
# The options of the container `dump` of srdp-offsite-backup, and of the CronJob of the subchart postgresql 18.1.11.
DUMP_COMMAND = (
    'PGPASSWORD="${PGPASSWORD:-$(< "$PGPASSWORD_FILE")}" pg_dumpall --clean --if-exists --load-via-partition-root'
    ' --quote-all-identifiers --no-password --file="${PGDUMP_DIR}/rehearsal.pgdump"'
)
CHAIN = ("dagster", "job", "execute", "-m", "etl.definitions", "-j", CHAIN_JOB_NAME)
# The ATTACH of the platform without its override, like a DuckLake client that knows only the new bucket.
ATTACH_WITHOUT_OVERRIDE = """
import os

import duckdb
from srdp.io.ducklake import ducklake_catalog_from_env

OVERRIDE = ", OVERRIDE_DATA_PATH TRUE"
statements = [item.get_secret_value() for item in ducklake_catalog_from_env().dlt_credentials().attach_statements]
assert sum(OVERRIDE in statement for statement in statements) == 1
baked = {"extension_directory": os.environ["DUCKLAKE_EXTENSION_DIRECTORY"], "autoinstall_known_extensions": False}
with duckdb.connect(config=baked) as conn:
    for statement in statements:
        conn.execute(statement.replace(OVERRIDE, ""))
"""
LIVE_FILE = """
SELECT s.path || t.path || f.path
FROM ducklake_data_file f JOIN ducklake_table t USING (table_id) JOIN ducklake_schema s USING (schema_id)
WHERE f.end_snapshot IS NULL AND t.end_snapshot IS NULL AND s.end_snapshot IS NULL
ORDER BY f.data_file_id LIMIT 1;
"""
PATH_KINDS = """
SELECT count(*), count(*) FILTER (WHERE NOT path_is_relative)
FROM (SELECT path_is_relative FROM ducklake_data_file
      UNION ALL SELECT path_is_relative FROM ducklake_delete_file) files;
"""
DAGSTER_WEBSERVER = shutil.which("dagster-webserver")
DAGSTER_TIMEOUT_S = 60
# Without dagster-daemon, a run of the default QueuedRunCoordinator stays QUEUED.
DAGSTER_YAML = """
run_coordinator:
  module: dagster._core.run_coordinator
  class: DefaultRunCoordinator
telemetry:
  enabled: false
"""
DAGSTER_DEFS = f"""
import dagster as dg


@dg.op
def nothing():
    pass


@dg.job
def {CHAIN_JOB_NAME}():
    nothing()


defs = dg.Definitions(jobs=[{CHAIN_JOB_NAME}])
"""
LAUNCH_RUN = """
mutation($params: ExecutionParams!) {
  launchRun(executionParams: $params) {
    __typename
    ... on LaunchRunSuccess { run { runId } }
    ... on PythonError { message }
  }
}
"""
RUN_STATUS = "query($id: ID!) { runOrError(runId: $id) { ... on Run { status } } }"

pytestmark = pytest.mark.xdist_group("restore-rehearsal")


class ObjectCounts(NamedTuple):
    """Number of objects in the new bucket before a run of the chain, after it, and after a run with a change."""

    before: int
    same: int
    changed: int


def run_compose(
    *args: str, stdin: str | None = None, target: dict[str, str] = OLD, limit: float = COMMAND_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    """Run docker compose on the rehearsal file for one database host and bucket, for at most `limit` seconds."""
    return subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), "--profile", "run", *args],
        capture_output=True, text=True, input=stdin, env={**os.environ, **target}, timeout=limit, check=False,
    )  # fmt: skip


def compose(
    *args: str, stdin: str | None = None, target: dict[str, str] = OLD, limit: float = COMMAND_TIMEOUT_S
) -> str:
    """Run docker compose and return stdout; fail the test on a non-zero exit."""
    result = run_compose(*args, stdin=stdin, target=target, limit=limit)
    if result.returncode != 0:
        pytest.fail(f"docker compose {' '.join(args)} exited {result.returncode}: {result.stderr[-3000:]}")
    return result.stdout


def mc(*args: str) -> str:
    """Run the S3 client in the storage container and return its output."""
    return compose("exec", "-T", "s3", "mc", *args)


def object_count(bucket: str) -> int:
    """Return the number of objects in a bucket."""
    return len(mc("ls", "--recursive", "--json", f"lake/{bucket}").splitlines())


def psql(database: str, sql: str, *options: str) -> subprocess.CompletedProcess[str]:
    """Run SQL from stdin in the new PostgreSQL as the superuser."""
    shell = 'PGPASSWORD="$POSTGRESQL_PASSWORD" exec psql -X -h 127.0.0.1 -U postgres "$@"'
    command = ("exec", "-T", "db-new", "bash", "-c", shell, "psql", "-d", database, *options)
    return run_compose(*command, stdin=sql)


def query(sql: str) -> list[str]:
    """Return the lines that a query on the new DuckLake catalog gives."""
    result = psql("ducklake", sql, "-tA", "-v", "ON_ERROR_STOP=1")
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def run_hr(*command: str, target: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run a command in a new container of the hr image."""
    return run_compose("run", "--rm", "-T", "hr", *command, target=target)


def probe(target: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run probe_stand.py from stdin in a new container of the hr image."""
    return run_compose("run", "--rm", "-T", "hr", "python", "-", stdin=PROBE_FILE.read_text(), target=target)


def read_stand(target: dict[str, str]) -> rt_stand.Stand:
    """Return the stand that the probe reads; fail the test when it does not write exactly one line."""
    result = probe(target)
    assert result.returncode == 0, result.stderr[-3000:]
    (line,) = result.stdout.splitlines()
    services = {name: frozenset({"not-in-the-rehearsal"}) for name in rt_stand.REQUIRED_SERVICES}
    return rt_stand.Stand.model_validate({"taken_at": datetime.now(UTC), "services": services, **json.loads(line)})


def dagster_query(url: str, text: str, variables: dict[str, object]) -> dict[str, dict[str, object]]:
    """Ask the GraphQL API of the local Dagster and return its data; fail the test on an error."""
    answer = httpx.post(f"{url}/graphql", json={"query": text, "variables": variables}).raise_for_status().json()
    assert "errors" not in answer, answer["errors"]
    return answer["data"]


def launch_run(url: str) -> None:
    """Run the chain job of the local Dagster and wait until it succeeds."""
    selector = {"repositoryLocationName": "defs.py", "repositoryName": "__repository__", "jobName": CHAIN_JOB_NAME}
    launched = dagster_query(url, LAUNCH_RUN, {"params": {"selector": selector, "runConfigData": {}}})["launchRun"]
    assert launched["__typename"] == "LaunchRunSuccess", launched
    run = launched["run"]
    assert isinstance(run, dict)
    status = ""
    deadline = time.monotonic() + DAGSTER_TIMEOUT_S
    while time.monotonic() < deadline:
        status = dagster_query(url, RUN_STATUS, {"id": run["runId"]})["runOrError"]["status"]
        if status in {"SUCCESS", "FAILURE", "CANCELED"}:
            break
        time.sleep(0.5)
    assert status == "SUCCESS"


def wait_for_dagster(url: str, process: subprocess.Popen[bytes], log: Path) -> None:
    """Wait until the web server answers; fail the test when it stops or takes too long."""
    deadline = time.monotonic() + DAGSTER_TIMEOUT_S
    while time.monotonic() < deadline and process.poll() is None:
        with suppress(httpx.TransportError):
            if httpx.get(f"{url}/server_info").is_success:
                return
        time.sleep(0.5)
    pytest.fail(f"dagster-webserver does not answer: {log.read_text()[-3000:]}")


@pytest.fixture(scope="module")
def stack() -> Iterator[None]:
    """Build the hr image, start both PostgreSQL servers and the storage with new passwords, and remove them later."""
    if os.environ.get("SRDP_SPIKE_RESTORE") != "1":
        pytest.skip("set SRDP_SPIKE_RESTORE=1 to run the rehearsal with containers")
    if DOCKER is None:
        pytest.skip("needs the docker CLI")
    with pytest.MonkeyPatch.context() as patch:
        for name in SECRET_NAMES:
            patch.setenv(name, secrets.token_hex(16))
        compose("down", "-v", "--remove-orphans")
        compose("build", "setup", "hr", limit=BUILD_TIMEOUT_S)
        try:
            compose("up", "-d", "--wait", "db-old", "db-new", "s3")
            yield
        finally:
            compose("down", "-v", "--remove-orphans")


@pytest.fixture(scope="module")
def t1(stack: None) -> rt_stand.Stand:
    """Fill the old platform with one run of the chain and return its stand."""
    mc("mb", "lake/lake-old", "lake/lake-new")
    compose("run", "--rm", "-T", "setup")
    for command in (("python", "-m", "seed", "init"), CHAIN):
        result = run_hr(*command, target=OLD)
        assert result.returncode == 0, result.stderr[-3000:]
    return read_stand(OLD)


@pytest.fixture(scope="module")
def loaded(t1: rt_stand.Stand) -> subprocess.CompletedProcess[str]:
    """Dump the old servers, move the data to the new bucket, remove the old platform and load the dump."""
    shell = f'export PGPASSWORD="$POSTGRESQL_PASSWORD" PGHOST=db-old PGUSER=postgres PGDUMP_DIR=/tmp; {DUMP_COMMAND}'
    compose("exec", "-T", "db-old", "bash", "-c", shell)
    dump = compose("exec", "-T", "db-old", "cat", "/tmp/rehearsal.pgdump")  # noqa: S108
    assert rt_dump.is_complete(dump[-1000:])
    mc("mirror", "--quiet", "lake/lake-old", "lake/lake-new")
    assert object_count("lake-new") == object_count("lake-old") > 0
    mc("rb", "--force", "lake/lake-old")
    compose("rm", "--stop", "--force", "--volumes", "db-old")
    return psql("postgres", rt_dump.load_script(dump.encode()).decode(), "-q", "-A", "-t")


@pytest.fixture(scope="module")
def dumped(loaded: subprocess.CompletedProcess[str]) -> dict[str, rt_stand.TableStand]:
    """Read the tables of the HR source and the ODS with psql, before any program uses the restored databases."""
    assert loaded.returncode == 0
    stands: dict[str, rt_stand.TableStand] = {}
    for name in rt_compare.DATABASES:
        result = psql(name, rt_compare.TABLES_SCRIPT, "-q", "-A", "-t")
        assert (result.returncode, result.stderr) == (0, "")
        stands |= rt_compare.parse_tables(name, result.stdout.splitlines())
    return stands


@pytest.fixture(scope="module")
def refused(dumped: dict[str, rt_stand.TableStand]) -> subprocess.CompletedProcess[str]:
    """Attach the restored catalog without the override while it still names the old bucket."""
    return run_hr("python", "-c", ATTACH_WITHOUT_OVERRIDE, target=NEW)


@pytest.fixture(scope="module")
def restored(refused: subprocess.CompletedProcess[str]) -> rt_stand.Stand:
    """Point the catalog to the new bucket and return the stand of the restored platform."""
    rt_dump.require_data_path(query("SELECT value FROM public.ducklake_metadata WHERE key = 'data_path';"), OLD_PATH)
    result = psql(
        "ducklake", rt_dump.UPDATE_DATA_PATH, "-v", "ON_ERROR_STOP=1", "-v", f"new={NEW_PATH}", "-v", f"old={OLD_PATH}"
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "UPDATE 1"
    return read_stand(NEW)


@pytest.fixture(scope="module")
def rerun(restored: rt_stand.Stand) -> ObjectCounts:
    """Run the chain on the restored platform, change the source and run it again."""
    counts = [object_count("lake-new")]
    for commands in ((CHAIN,), (("python", "-m", "seed", "mutate-fte"), CHAIN)):
        for command in commands:
            result = run_hr(*command, target=NEW)
            assert result.returncode == 0, result.stderr[-3000:]
        counts.append(object_count("lake-new"))
    return ObjectCounts(*counts)


@pytest.fixture(scope="module")
def dagster_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Start a web server of Dagster on loopback with one empty job, and stop it later."""
    if DAGSTER_WEBSERVER is None:
        pytest.skip("needs dagster-webserver, from the extra infra")
    home = tmp_path_factory.mktemp("dagster")
    (home / "dagster.yaml").write_text(DAGSTER_YAML)
    (home / "defs.py").write_text(DAGSTER_DEFS)
    log = home / "webserver.log"
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        port = found.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (
        log.open("wb") as output,
        subprocess.Popen(  # noqa: S603
            [DAGSTER_WEBSERVER, "-f", "defs.py", "-h", "127.0.0.1", "-p", str(port)],
            cwd=home, env={**os.environ, "DAGSTER_HOME": str(home)}, stdout=output, stderr=output,
            start_new_session=True,
        ) as process,
    ):  # fmt: skip
        try:
            wait_for_dagster(url, process, log)
            yield url
        finally:
            # The process group also holds the code server. It is gone when the web server failed to start.
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)


def test_stand_covers_every_layer(t1: rt_stand.Stand) -> None:
    """The probe finds a filled table for each prefix that the recovery test requires."""
    rt_stand.require_layers(t1)


def test_dump_loads_with_allowed_errors(loaded: subprocess.CompletedProcess[str]) -> None:
    """The dump of the CronJob loads in a new server as postgres, with only the allowed errors."""
    assert loaded.returncode == 0
    assert loaded.stdout.splitlines()[-1] == rt_dump.LOADED_LINE
    assert rt_dump.unexpected_errors(loaded.stderr) == []


def test_psql_reads_t1_from_the_dump(t1: rt_stand.Stand, dumped: dict[str, rt_stand.TableStand]) -> None:
    """Right after the load, psql gives the row counts and checksums that the probe read in T1."""
    assert dumped == {name: table for name, table in t1.tables.items() if name.startswith(("hr.", "ods."))}
    assert {name.split(".")[0] for name, table in dumped.items() if table.rows} == {"hr", "ods"}


def test_attach_refuses_old_data_path(refused: subprocess.CompletedProcess[str]) -> None:
    """A client without the override of the platform fails while the catalog names the old bucket."""
    assert refused.returncode != 0
    assert "does not match existing data path in the catalog" in refused.stderr


@pytest.mark.usefixtures("restored")
def test_attach_accepts_new_data_path() -> None:
    """The same client attaches after the update of data_path."""
    result = run_hr("python", "-c", ATTACH_WITHOUT_OVERRIDE, target=NEW)
    assert result.returncode == 0, result.stderr[-3000:]


def test_restored_stand_equals_t1(t1: rt_stand.Stand, restored: rt_stand.Stand) -> None:
    """After the update of data_path every table has the rows and the checksum of T1."""
    assert rt_stand.differences(t1, restored) == []


@pytest.mark.usefixtures("restored")
def test_missing_file_fails_stand() -> None:
    """The probe fails and writes no stand when one Parquet file of a table is gone."""
    (path,) = query(LIVE_FILE)
    live = f"lake/lake-new/{LAKE_PREFIX}/{path}"
    aside = f"lake/lake-new/aside/{Path(path).name}"
    mc("mv", live, aside)
    try:
        result = probe(NEW)
    finally:
        mc("mv", aside, live)
    assert result.returncode != 0
    assert result.stdout == ""
    assert Path(path).name in result.stderr


def test_chain_writes_new_bucket(rerun: ObjectCounts) -> None:
    """The chain adds objects to the new bucket, also when the source did not change."""
    assert rerun.before < rerun.same < rerun.changed


@pytest.mark.usefixtures("rerun")
def test_no_absolute_paths() -> None:
    """Every data file and delete file has a path relative to data_path, also after a new run."""
    (line,) = query(PATH_KINDS)
    files, absolute = map(int, line.split("|"))
    assert files > 0
    assert absolute == 0


def test_rehearsal_is_filmed(
    t1: rt_stand.Stand,
    restored: rt_stand.Stand,
    dagster_url: str,
    tmp_path: Path,
) -> None:
    """The stands of the rehearsal and a real Dagster give a finished video."""
    site = restore_film_site.Site(datetime.now(UTC), dagster_url)
    settings = rt_film.FilmSettings(
        domain=site.domain,
        state_dir=tmp_path / "state",
        project_id="project-1",
        output_root=Path(os.environ.get("SRDP_SPIKE_FILM_DIR", tmp_path / "opname")),
    )
    with site.http, restore_film_site.film_browser(tmp_path) as browser:
        outside = rt_film.Outside(browser, lambda: site.open_context(browser), site.http)
        launch_run(dagster_url)
        restore_film_site.write_state(settings.state_dir, t1)
        rt_film.film_before(settings, outside)
        restore_film_site.write_state(settings.state_dir, t1, restored)
        launch_run(dagster_url)
        video = rt_film.film_after(settings, outside)

    assert video.is_file()
    assert video.with_suffix(".srt").is_file()
    assert "| nee |" not in (video.parent / "ondertitels.md").read_text(encoding="utf-8")
