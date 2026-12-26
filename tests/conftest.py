import fcntl
import os
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import dagster as dg
import polars as pl
import pytest
from dagster import DagsterInstance, DagsterRun, RepositoryDefinition
from tests.host_tools import MARKER, HostToolGuard, blocked_message

from srdp.io.ducklake import DuckLakeSettings
from srdp.io.lake import LakeSettings, get_lake_catalog
from srdp.lineage import column_lineage_metadata

if TYPE_CHECKING:
    from iceberg_probe_client import ProbeSettings
    from tests.events.fakes import ProducerFactory
    from tests.fakes import FakeConsumer
    from tests.lakekeeper import IcebergLake

    from srdp.events.model import GoldEventSettings

DOCKER = shutil.which("docker")
MAX_AUTO_WORKERS = 8
WAIT_LINE = "Another pytest run with workers is active in this worktree. Waiting for it to finish."
GUARD = pytest.StashKey[HostToolGuard]()


def pytest_configure(config: pytest.Config) -> None:
    """Put the wrapper that blocks the tools of the host in front of ``just``."""
    folder = tempfile.TemporaryDirectory(prefix="srdp-host-tools-")
    config.add_cleanup(folder.cleanup)
    guard = HostToolGuard(Path(folder.name))
    path = os.environ["PATH"]
    config.add_cleanup(lambda: os.environ.update(PATH=path))
    os.environ["PATH"] = guard.install(path)
    config.stash[GUARD] = guard


@contextmanager
def _fail_on_blocked_calls(item: pytest.Item) -> Generator[None]:
    """Fail the test when one of its recipes called a blocked tool, also when the recipe ignored that."""
    try:
        yield
    finally:
        if calls := item.config.stash[GUARD].take_blocked():
            pytest.fail(blocked_message(calls), pytrace=False)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> Generator[None]:
    """Allow only the tools of the host that the marker of the test names, and guard the fixtures."""
    tools = tuple(tool for marker in item.iter_markers(MARKER) for tool in marker.args)
    item.config.stash[GUARD].allow(tools)
    with _fail_on_blocked_calls(item):
        return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None]:
    """Guard the test itself."""
    with _fail_on_blocked_calls(item):
        return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item: pytest.Item) -> Generator[None]:
    """Guard the end of the fixtures."""
    with _fail_on_blocked_calls(item):
        return (yield)


@pytest.hookimpl(wrapper=True, optionalhook=True)
def pytest_xdist_auto_num_workers() -> Generator[None, int, int]:
    """Cap the workers of ``pytest -n auto``, unless PYTEST_XDIST_AUTO_NUM_WORKERS sets a number."""
    workers = yield
    if os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS", "").isdecimal():
        return workers
    return min(workers, MAX_AUTO_WORKERS)


def _try_lock(descriptor: int) -> bool:
    """Take the exclusive lock if it is free, and report whether that worked."""
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    """Let a run with pytest-xdist workers wait for the active one in the same worktree."""
    config = session.config
    # Only the controller of a run with workers has this plugin.
    if not config.pluginmanager.hasplugin("dsession"):
        return
    # The kernel releases the lock when the process ends, also after a kill.
    lock = os.open(Path(__file__).parent, os.O_RDONLY)
    config.add_cleanup(lambda: os.close(lock))
    if _try_lock(lock):
        return
    config.get_terminal_writer().write(f"{WAIT_LINE}\n", flush=True)
    # Poll, because a blocking flock ignores Ctrl-C after the import of polars.
    while not _try_lock(lock):
        time.sleep(0.5)


@pytest.fixture(autouse=True)
def _clean_lake_env(monkeypatch, tmp_path):
    """Keep the developer's own DUCKLAKE_* and ICEBERG_* variables and any .env file out of the settings under test."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith(("DUCKLAKE_", "ICEBERG_")):
            monkeypatch.delenv(name)


def docker(*args: str) -> subprocess.CompletedProcess[bytes]:
    """Run the docker CLI with fixed arguments and capture its output."""
    if DOCKER is None:
        pytest.skip("needs Docker for a throwaway container")
    return subprocess.run([DOCKER, *args], capture_output=True, check=False)  # noqa: S603


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass(frozen=True)
class Postgres:
    """A throwaway Postgres container, reachable on 127.0.0.1 at ``port`` as ``postgres`` with password ``pw``."""

    name: str
    port: int

    def createdb(self, database: str) -> None:
        """Create an empty database."""
        assert docker("exec", self.name, "createdb", "-U", "postgres", database).returncode == 0


@contextmanager
def _run_postgres() -> Generator[Postgres]:
    """Start a throwaway Postgres container, wait until it is ready, and remove it afterwards."""
    name = f"srdp-test-pg-{uuid.uuid4().hex[:8]}"
    port = _free_port()
    started = docker(
        "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:5432",
        "-e", "POSTGRES_PASSWORD=pw", "postgres:18-alpine",
    )  # fmt: skip
    if started.returncode != 0:
        pytest.skip(f"cannot start Postgres in Docker: {started.stderr.decode().strip()}")
    try:
        deadline = time.monotonic() + 60
        while docker("exec", name, "pg_isready", "-U", "postgres", "-h", "127.0.0.1").returncode != 0:
            if time.monotonic() > deadline:
                pytest.fail("Postgres did not become ready within 60 s")
            time.sleep(0.5)
        yield Postgres(name, port)
    finally:
        docker("rm", "-f", "-v", name)


@pytest.fixture(scope="session")
def postgres() -> Iterator[Postgres]:
    """Start one throwaway Postgres per test session, or per pytest-xdist worker.

    Every user creates its own database with a unique name, so the tests share the container.
    """
    with _run_postgres() as server:
        yield server


@pytest.fixture
def gold_events_env(monkeypatch):
    """Point the gold event settings at an unreachable broker."""
    monkeypatch.setenv("GOLD_EVENTS_BOOTSTRAP_SERVERS", "127.0.0.1:1")
    monkeypatch.setenv("GOLD_EVENTS_USERNAME", "publisher")
    monkeypatch.setenv("GOLD_EVENTS_PASSWORD", "synthetic")


@pytest.fixture
def dagster_instance() -> Iterator[DagsterInstance]:
    """An ephemeral Dagster instance."""
    with dg.instance_for_test() as test_instance:
        yield test_instance


# The fixtures below import inside their body, so a run without the `platform` extra still loads this file.
@pytest.fixture
def gold_event_settings() -> "GoldEventSettings":
    """Kafka settings from the synthetic ``GOLD_EVENTS_*`` variables."""
    from srdp.events.model import GoldEventSettings

    return GoldEventSettings()


@pytest.fixture
def producer_factory(monkeypatch) -> "ProducerFactory":
    """A fake producer factory in place of ``kafka_producer``."""
    from tests.events.fakes import FakeProducer, ProducerFactory

    fake = ProducerFactory(FakeProducer())
    monkeypatch.setattr("srdp.events.sensor.kafka_producer", fake)
    return fake


@pytest.fixture
def fake_consumer() -> "type[FakeConsumer]":
    """Factory of a fake Kafka consumer over fixed messages per topic."""
    from tests.fakes import FakeConsumer

    return FakeConsumer


@pytest.fixture
def ducklake_settings(monkeypatch, postgres, tmp_path):
    """DuckLake settings for an initialised fresh catalog, with local data files."""
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    settings = DuckLakeSettings()
    get_lake_catalog(LakeSettings()).initialize()
    return settings


@pytest.fixture(scope="module")
def postgres_cluster() -> Iterator[Postgres]:
    """Start a throwaway Postgres for one module that creates a fixed database or cluster-wide roles."""
    with _run_postgres() as server:
        yield server


def _probe_settings(url_variable: str) -> "ProbeSettings":
    """Return the settings of the Iceberg probe stack for the server in a variable, or skip the test without it.

    The other settings come only from the secret file that ``just iceberg-probe-up`` writes.
    """
    url = os.environ.get(url_variable)
    if not url:
        pytest.skip(f"needs {url_variable}, see just iceberg-probe-test")
    from iceberg_probe_client import SECRET_FILE, ProbeSettings
    from pydantic import ValidationError
    from tests.lakekeeper import missing_settings

    try:
        settings = ProbeSettings(lakekeeper_url=url)
        missing = missing_settings(settings)
    except ValidationError as err:
        missing = ["ICEBERG_PROBE_" + "__".join(str(part) for part in error["loc"]).upper() for error in err.errors()]
    if missing:
        pytest.fail(f"{SECRET_FILE} has no {', '.join(missing)}. Run: just iceberg-probe-up")
    return settings


@pytest.fixture
def lakekeeper() -> "ProbeSettings":
    """Return the settings of the Iceberg probe stack, with the Lakekeeper that checks privileges."""
    return _probe_settings("LAKEKEEPER_TEST_URL")


@pytest.fixture
def iceberg_lake(lakekeeper: "ProbeSettings") -> Iterator["IcebergLake"]:
    """Create an empty Iceberg warehouse for one test, and remove it afterwards."""
    from tests.lakekeeper import temporary_warehouse

    with temporary_warehouse(lakekeeper) as lake:
        yield lake


@pytest.fixture
def iceberg_lake_allowall() -> Iterator["IcebergLake"]:
    """Create an empty warehouse on the Lakekeeper that checks no privileges, and remove it afterwards."""
    from tests.lakekeeper import temporary_warehouse

    with temporary_warehouse(_probe_settings("LAKEKEEPER_ALLOWALL_TEST_URL"), with_grants=False) as lake:
        yield lake


@pytest.fixture
def materialized_run() -> Iterator[tuple[DagsterRun, DagsterInstance, RepositoryDefinition]]:
    """Materialize one synthetic asset and yield its run, instance and repository definition."""

    @dg.asset
    def synthetic_asset() -> dg.MaterializeResult:
        return dg.MaterializeResult(metadata={"dagster/row_count": 1})

    repository_def = dg.Definitions(assets=[synthetic_asset]).get_repository_def()
    with dg.instance_for_test() as instance:
        result = dg.materialize([synthetic_asset], instance=instance)
        run = instance.get_run_by_id(result.run_id)
        assert run is not None
        yield run, instance, repository_def


@pytest.fixture
def materialized_chain_run() -> Iterator[tuple[DagsterRun, DagsterInstance, RepositoryDefinition]]:
    """Materialize a parent and a child asset with column lineage, and yield the run of both."""

    @dg.asset
    def parent_asset() -> dg.MaterializeResult:
        return dg.MaterializeResult(metadata={"dagster/row_count": 1})

    @dg.asset(deps=[parent_asset])
    def child_asset() -> dg.MaterializeResult:
        lineage = column_lineage_metadata({"name": pl.col("naam")}, ["parent_asset"])
        return dg.MaterializeResult(metadata={"dagster/row_count": 1, **lineage})

    repository_def = dg.Definitions(assets=[parent_asset, child_asset]).get_repository_def()
    with dg.instance_for_test() as instance:
        result = dg.materialize([parent_asset, child_asset], instance=instance)
        run = instance.get_run_by_id(result.run_id)
        assert run is not None
        yield run, instance, repository_def
