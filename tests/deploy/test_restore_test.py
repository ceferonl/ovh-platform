"""Check the recovery test (#383) offline, without credentials."""

import ast
import base64
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tomllib
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
import httpx
import psycopg2
import psycopg2.extensions
import pytest
import yaml
from pydantic import SecretStr
from tests.conftest import docker
from tests.deploy.test_kafka_profile_spike import run_tofu

from srdp.backup.job import Manifest
from srdp.orchestration.check import OrchestrationCheckError

if TYPE_CHECKING:
    from tests.conftest import Postgres

REPO_ROOT = Path(__file__).resolve().parents[2]
RESTORE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "restore-test"

# The rt_* modules import each other by plain name, so the tests use the same names.
sys.path.insert(0, str(REPO_ROOT / "spikes" / "restore-test"))
rt_state = importlib.import_module("rt_state")
rt_stand = importlib.import_module("rt_stand")
rt_dump = importlib.import_module("rt_dump")
rt_shell = importlib.import_module("rt_shell")
rt_secrets = importlib.import_module("rt_secrets")
rt_values = importlib.import_module("rt_values")
probe_stand = importlib.import_module("probe_stand")
rt_ovh = importlib.import_module("rt_ovh")
rt_lake = importlib.import_module("rt_lake")
rt_cluster = importlib.import_module("rt_cluster")
rt_platform = importlib.import_module("rt_platform")
rt_backup = importlib.import_module("rt_backup")
probe_dagster = importlib.import_module("probe_dagster")
rt_phases = importlib.import_module("rt_phases")
rt_report = importlib.import_module("rt_report")
rt_findings = importlib.import_module("rt_findings")
rt_compare = importlib.import_module("rt_compare")
rt_diagnose = importlib.import_module("rt_diagnose")
rt_restore = importlib.import_module("rt_restore")
rt_check = importlib.import_module("rt_check")
rt_recording = importlib.import_module("rt_recording")
seed_source = importlib.import_module("seed.source")
# run.py has no rt_ prefix, so it gets a name of its own in sys.modules.
RUN_SPEC = importlib.util.spec_from_file_location("rt_run_cli", REPO_ROOT / "spikes" / "restore-test" / "run.py")
run_cli = importlib.util.module_from_spec(RUN_SPEC)
RUN_SPEC.loader.exec_module(run_cli)


OVHCLOUD_DIR = RESTORE_DIR.parent


# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize(
    ("root", "runs"),
    [
        (RESTORE_DIR / "access", 1),
        (RESTORE_DIR, 3),
        (OVHCLOUD_DIR / "backup", 3),
        (OVHCLOUD_DIR / "modules" / "backup-bucket", 3),
    ],
    ids=["access", "bucket", "backup", "module"],
)
def test_tofu_roots_pass(root: Path, runs: int) -> None:
    """Tofu test passes for the restore test roots, the backup root and its module with mock providers."""
    init = run_tofu(root, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(root, "test", "-no-color")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"\b{runs} passed\b", result.stdout), result.stdout


@pytest.mark.parametrize(
    ("command", "phase"),
    [
        ("backup", "up_started"),
        ("lose", "up"),
        ("restore", "backed_up"),
        ("restore", "lose_started"),
        ("check", "lost"),
        ("check", "explored"),
        ("up", "backed_up"),
    ],
)
def test_phase_refuses(command: str, phase: str) -> None:
    """A command outside its phases raises and names the current phase."""
    with pytest.raises(rt_state.PhaseError, match=phase):
        rt_state.require(rt_state.Command(command), rt_state.RunState(phase=phase))


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        ("up", {"new", "up_started"}),
        ("backup", {"up", "backup_started"}),
        (
            "lose",
            {"backed_up", "lose_started", "restore_started", "restored", "explored", "check_started", "checked"},
        ),
        ("restore", {"lost"}),
        ("check", {"restored", "check_started"}),
        ("film-before", {"backed_up"}),
        ("film-after", {"checked"}),
    ],
)
def test_phase_table(command: str, allowed: set[str]) -> None:
    """Each command is accepted in exactly the phases of its table row."""
    accepted = set()
    for phase in rt_state.Phase:
        try:
            rt_state.require(rt_state.Command(command), rt_state.RunState(phase=phase))
        except rt_state.PhaseError:
            continue
        accepted.add(phase.value)
    assert accepted == allowed


def test_phase_error_lists_allowed_phases() -> None:
    """The message names the command, the current phase and the allowed phases."""
    with pytest.raises(rt_state.PhaseError) as error:
        rt_state.require(rt_state.Command.BACKUP, rt_state.RunState(phase="lost"))
    message = str(error.value)
    assert message.startswith("'backup' cannot run in phase 'lost'")
    assert "up, backup_started" in message


@pytest.mark.parametrize("phase", ["restore_started", "restored", "explored", "checked"])
def test_lose_runs_after_restore(phase: str) -> None:
    rt_state.require(rt_state.Command.LOSE, rt_state.RunState(phase=phase))


@pytest.mark.parametrize("phase", list(rt_state.Phase))
def test_down_runs_from_every_phase(phase: str) -> None:
    rt_state.require(rt_state.Command.DOWN, rt_state.RunState(phase=phase))


def test_first_loss_until_lost_stamp() -> None:
    """The loss is the first one while the state has no lost_at stamp."""
    assert rt_state.is_first_loss(rt_state.RunState())
    lost = rt_state.RunState(stamps={"lost_at": datetime(2026, 12, 24, 19, 30, tzinfo=UTC)})
    assert not rt_state.is_first_loss(lost)


def test_run_id_is_month_day_time() -> None:
    assert rt_state.new_run_id(datetime(2026, 1, 2, 3, 4, tzinfo=UTC)) == "01020304"


def test_domain_holds_run_id() -> None:
    assert rt_state.domain("12241930") == "rt-12241930.stage.hhs.demo-platform.eu"


def test_run_state_is_frozen() -> None:
    with pytest.raises(ValueError, match="frozen"):
        rt_state.RunState().phase = rt_state.Phase.UP


def test_state_file_is_private(tmp_path: Path) -> None:
    """The saved state loads again and only the owner can read the file."""
    store = rt_state.StateStore(tmp_path / "state.json")
    assert store.load().phase == "new"
    stamp = datetime(2026, 12, 24, 19, 30, tzinfo=UTC)
    store.save(rt_state.RunState(phase="up", run_id="12241930", cluster_ids=("c1",), stamps={"up_started": stamp}))
    assert store.load().cluster_ids == ("c1",)
    assert store.load().stamps == {"up_started": stamp}
    assert (tmp_path / "state.json").stat().st_mode & 0o777 == 0o600


def test_state_temp_file_is_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The temp file has mode 600 next to the target, also with an open umask."""
    seen: list[tuple[Path, int]] = []
    replace = Path.replace

    def spy(source: Path, target: Path) -> Path:
        seen.append((source.parent, source.stat().st_mode & 0o777))
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", spy)
    old_umask = os.umask(0)
    try:
        rt_state.StateStore(tmp_path / "state.json").save(rt_state.RunState())
    finally:
        os.umask(old_umask)
    assert seen == [(tmp_path, 0o600)]


def test_failed_save_keeps_old_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed rename keeps the old state and leaves no temp file."""
    store = rt_state.StateStore(tmp_path / "state.json")
    store.save(rt_state.RunState(run_id="old"))

    def fail(source: Path, target: Path) -> Path:
        raise OSError(target)

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(OSError, match="state"):
        store.save(rt_state.RunState(run_id="new"))
    assert store.load().run_id == "old"
    assert [path.name for path in tmp_path.iterdir()] == ["state.json"]


def test_new_state_directory_is_private(tmp_path: Path) -> None:
    """A parent directory that save creates has mode 700."""
    rt_state.StateStore(tmp_path / "platform" / "state.json").save(rt_state.RunState())
    assert (tmp_path / "platform").stat().st_mode & 0o777 == 0o700


def test_open_state_directory_is_closed(tmp_path: Path) -> None:
    """A parent directory that already exists with mode 755 gets mode 700."""
    directory = tmp_path / "platform"
    directory.mkdir()
    directory.chmod(0o755)
    rt_state.StateStore(directory / "state.json").save(rt_state.RunState())
    assert directory.stat().st_mode & 0o777 == 0o700


def test_unknown_state_key_is_refused() -> None:
    """A state file with a key that RunState does not have fails to load."""
    with pytest.raises(ValueError, match="extra_forbidden"):
        rt_state.RunState.model_validate_json('{"phase": "up", "cluster_id": "c1"}')


def test_naive_stamp_is_refused() -> None:
    """A stamp without a time zone fails validation."""
    with pytest.raises(ValueError, match="timezone"):
        rt_state.RunState(stamps={"lost_at": datetime(2026, 12, 24, 19, 30)})  # noqa: DTZ001


CONTRACT = "lake.gold.contract"
TABLES = (
    "lake.bronze.contract",
    "lake.silver.contract",
    CONTRACT,
    "lake.platinum.contract",
    "ods.public.contract",
    "hr.public.contract",
)
SERVICES = ("zitadel_users", "dagster_runs", "marquez_jobs")


@pytest.fixture
def t1() -> "rt_stand.Stand":
    """A stand with one table per layer and one ID per service."""
    return rt_stand.Stand(
        taken_at=datetime(2026, 12, 24, 12, 0, tzinfo=UTC),
        tables={name: rt_stand.TableStand(rows=3, checksum="a") for name in TABLES},
        services={name: frozenset({"1"}) for name in SERVICES},
    )


def with_table(stand: "rt_stand.Stand", name: str, rows: int = 3, checksum: str = "a") -> "rt_stand.Stand":
    """Return the stand with one table set to a row count and checksum."""
    table = rt_stand.TableStand(rows=rows, checksum=checksum)
    return stand.model_copy(update={"tables": {**stand.tables, name: table}})


def without_table(stand: "rt_stand.Stand", name: str) -> "rt_stand.Stand":
    """Return the stand without one table."""
    return stand.model_copy(update={"tables": {key: value for key, value in stand.tables.items() if key != name}})


def with_ids(stand: "rt_stand.Stand", service: str, ids: set[str]) -> "rt_stand.Stand":
    """Return the stand with the IDs of one service replaced."""
    return stand.model_copy(update={"services": {**stand.services, service: frozenset(ids)}})


def test_equal_stands_match(t1: "rt_stand.Stand") -> None:
    """Two equal stands have no differences and no loss."""
    assert rt_stand.differences(t1, t1.model_copy()) == []
    assert rt_stand.loss(t1, t1.model_copy()) == []


def test_missing_row_fails(t1: "rt_stand.Stand") -> None:
    """A table with one row less gives one difference that names the table."""
    result = rt_stand.differences(t1, with_table(t1, CONTRACT, rows=2))
    assert len(result) == 1
    assert CONTRACT in result[0]


def test_changed_value_fails(t1: "rt_stand.Stand") -> None:
    """Another checksum with the same row count gives one difference."""
    result = rt_stand.differences(t1, with_table(t1, CONTRACT, checksum="b"))
    assert len(result) == 1
    assert CONTRACT in result[0]


def test_missing_table_fails(t1: "rt_stand.Stand") -> None:
    """A table of T1 that is gone gives one difference."""
    result = rt_stand.differences(t1, without_table(t1, CONTRACT))
    assert result == [f"{CONTRACT}: missing"]


def test_extra_table_fails(t1: "rt_stand.Stand") -> None:
    """A table that T1 does not have gives one difference."""
    result = rt_stand.differences(t1, with_table(t1, "lake.gold.other"))
    assert result == ["lake.gold.other: extra"]


def test_new_run_is_no_difference(t1: "rt_stand.Stand") -> None:
    """An ID that T1 does not have is not a difference."""
    assert rt_stand.differences(t1, with_ids(t1, "dagster_runs", {"1", "2"})) == []


def test_lost_run_fails(t1: "rt_stand.Stand") -> None:
    """An ID of T1 that is gone gives one difference."""
    result = rt_stand.differences(t1, with_ids(t1, "dagster_runs", {"2"}))
    assert result == ["dagster_runs: 1 of 1 IDs are missing"]


def test_lost_service_fails(t1: "rt_stand.Stand") -> None:
    """A service that is gone as a whole gives one difference."""
    now = t1.model_copy(update={"services": {k: v for k, v in t1.services.items() if k != "marquez_jobs"}})
    assert rt_stand.differences(t1, now) == ["marquez_jobs: 1 of 1 IDs are missing"]


def test_complete_layers_pass(t1: "rt_stand.Stand") -> None:
    """A stand with all layers and services is accepted."""
    rt_stand.require_layers(t1)


@pytest.mark.parametrize("name", TABLES)
def test_layer_without_table_fails(t1: "rt_stand.Stand", name: str) -> None:
    """A required prefix without a table raises and names the prefix."""
    prefix = name.removesuffix("contract").removesuffix("public.")
    with pytest.raises(rt_stand.StandError, match=re.escape(prefix)):
        rt_stand.require_layers(without_table(t1, name))


@pytest.mark.parametrize("service", SERVICES)
def test_service_without_id_fails(t1: "rt_stand.Stand", service: str) -> None:
    """A service with no ID, or no entry at all, raises and names the service."""
    others = {key: value for key, value in t1.services.items() if key != service}
    for stand in (with_ids(t1, service, set()), t1.model_copy(update={"services": others})):
        with pytest.raises(rt_stand.StandError, match=service):
            rt_stand.require_layers(stand)


def test_loss_counts_rows(t1: "rt_stand.Stand") -> None:
    """The loss of a table is the row count of T2 minus that of T1."""
    result = rt_stand.loss(t1, with_table(t1, CONTRACT, 5, "b"))
    assert result == [rt_stand.TableLoss(table=CONTRACT, rows=2, changed=True)]


def test_loss_of_same_rows_is_a_change(t1: "rt_stand.Stand") -> None:
    """A changed checksum with the same row count shows as a change of 0 rows."""
    result = rt_stand.loss(t1, with_table(t1, CONTRACT, 3, "b"))
    assert result == [rt_stand.TableLoss(table=CONTRACT, rows=0, changed=True)]


def test_loss_counts_table_in_one_stand(t1: "rt_stand.Stand") -> None:
    """A table in only one stand counts as 0 rows in the other stand."""
    t2 = with_table(without_table(t1, CONTRACT), "lake.gold.other", 4)
    assert rt_stand.loss(t1, t2) == [
        rt_stand.TableLoss(table=CONTRACT, rows=-3, changed=True),
        rt_stand.TableLoss(table="lake.gold.other", rows=4, changed=True),
    ]


def test_loss_shows_empty_table_in_one_stand(t1: "rt_stand.Stand") -> None:
    """An empty table in only one stand is still a loss entry."""
    result = rt_stand.loss(t1, with_table(t1, "lake.gold.other", 0))
    assert result == [rt_stand.TableLoss(table="lake.gold.other", rows=0, changed=True)]


def test_stand_needs_time_zone(t1: "rt_stand.Stand") -> None:
    """A stand with a naive time fails validation."""
    values = t1.model_dump() | {"taken_at": datetime(2026, 12, 24, 12, 0)}  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone"):
        rt_stand.Stand.model_validate(values)


def test_unknown_psql_error_stops() -> None:
    """Only the two allowed errors are left out."""
    text = (
        "psql:<stdin>:14: ERROR:  current user cannot be dropped\n"
        'psql:<stdin>:20: ERROR:  role "postgres" already exists\n'
        'psql:<stdin>:99: ERROR:  relation "x" does not exist\n'
    )
    assert rt_dump.unexpected_errors(text) == ['psql:<stdin>:99: ERROR:  relation "x" does not exist']


@pytest.mark.parametrize(
    "line",
    [
        "psql:<stdin>:7: FATAL:  terminating connection",
        "psql:<stdin>:7: PANIC:  could not write",
        "psql: error: connection to server failed",
        "psql:<stdin>:7: error: connection to server was lost",
    ],
)
def test_lost_connection_is_unexpected(line: str) -> None:
    """A fatal error or a client error of psql is unexpected."""
    assert rt_dump.unexpected_errors(f"NOTICE:  skipping\n{line}\n") == [line]


@pytest.mark.parametrize(
    ("tail", "complete"),
    [
        ("COPY public.x", False),
        ("COPY public.x\n--\n-- PostgreSQL database cluster dump complete\n--\n\n", True),
        ("-- PostgreSQL database dump complete\n", False),
        ("1\t-- PostgreSQL database cluster dump complete", False),
    ],
)
def test_truncated_dump_is_incomplete(tail: str, *, complete: bool) -> None:
    """A dump is complete only with the closing line of the cluster dump."""
    assert rt_dump.is_complete(tail) is complete


def test_lake_path_has_one_trailing_slash() -> None:
    """The data path is the bucket and the prefix as an S3 URL."""
    assert rt_dump.lake_path("new", "prod") == "s3://new/prod/"


def test_old_data_path_passes() -> None:
    """Exactly one row with the old path is accepted."""
    rt_dump.require_data_path(["s3://old/prod/"], "s3://old/prod/")


@pytest.mark.parametrize("rows", [[], ["s3://other/prod/"], ["s3://old/prod/", "s3://old/prod/"]])
def test_data_path_needs_one_old_row(rows: list[str]) -> None:
    """Zero rows, another path or two rows are refused."""
    with pytest.raises(rt_dump.DumpError):
        rt_dump.require_data_path(rows, "s3://old/prod/")


def test_empty_layer_fails(t1: "rt_stand.Stand") -> None:
    """A layer whose only table has 0 rows raises and names the prefix."""
    with pytest.raises(rt_stand.StandError, match=re.escape("lake.gold.")):
        rt_stand.require_layers(with_table(t1, CONTRACT, rows=0))


@pytest.mark.parametrize(("rows", "checksum"), [(-1, "a"), (3, "")])
def test_table_stand_refuses_bad_value(rows: int, checksum: str) -> None:
    """A negative row count or an empty checksum fails validation."""
    with pytest.raises(ValueError, match="validation error"):
        rt_stand.TableStand(rows=rows, checksum=checksum)


HIDDEN = "s3cr3t-value"
ENCODED = base64.b64encode(HIDDEN.encode()).decode()
ECHO = "import os, sys; v = os.environ['V']; print(v); print(v, file=sys.stderr); sys.exit(int(os.environ['RC']))"


def echo_call(value: str, rc: int = 0) -> "rt_shell.Call":
    """Return a call that writes a value to stdout and stderr and exits with rc."""
    return rt_shell.Call(argv=(sys.executable, "-c", ECHO), env={"V": value, "RC": str(rc)})


@pytest.mark.parametrize("value", [HIDDEN, ENCODED], ids=["plain", "base64"])
def test_shell_masks_secret(tmp_path: Path, value: str) -> None:
    """A failed command shows and logs a hidden value only as stars."""
    log = tmp_path / "run.log"
    shell = rt_shell.Shell(log)
    shell.hide(HIDDEN)
    with pytest.raises(rt_shell.ShellError) as error:
        shell.run(echo_call(value, rc=3))
    for text in (str(error.value), log.read_text(encoding="utf-8")):
        assert "***" in text
        assert value not in text
    assert "exited with 3" in str(error.value)


def test_shell_log_is_private(tmp_path: Path) -> None:
    """The log file has mode 600, also when it existed with mode 644."""
    log = tmp_path / "run.log"
    log.touch()
    log.chmod(0o644)
    rt_shell.Shell(log).run(echo_call("x"))
    assert log.stat().st_mode & 0o777 == 0o600


def test_shell_returns_raw_output(tmp_path: Path) -> None:
    """The caller gets the output unmasked, and the log gets it masked."""
    shell = rt_shell.Shell(tmp_path / "run.log")
    shell.hide(HIDDEN)
    assert shell.run(echo_call(HIDDEN)) == f"{HIDDEN}\n"
    assert shell.run_split(echo_call(HIDDEN)) == (f"{HIDDEN}\n", f"{HIDDEN}\n")
    assert HIDDEN not in (tmp_path / "run.log").read_text(encoding="utf-8")
    with pytest.raises(rt_shell.ShellError):
        shell.run_split(echo_call("x", rc=1))


def test_shell_masks_argv(tmp_path: Path) -> None:
    """A hidden value in argv is masked in the log and in the error."""
    shell = rt_shell.Shell(tmp_path / "run.log")
    shell.hide(HIDDEN)
    with pytest.raises(rt_shell.ShellError) as error:
        shell.run(rt_shell.Call(argv=(sys.executable, "-c", "raise SystemExit(1)", HIDDEN)))
    assert HIDDEN not in str(error.value) + (tmp_path / "run.log").read_text(encoding="utf-8")


def test_shell_masks_quoted_argv(tmp_path: Path) -> None:
    """A hidden value with a quote in argv is masked before shell quoting."""
    shell = rt_shell.Shell(tmp_path / "run.log")
    shell.hide("pa'ss-word")
    with pytest.raises(rt_shell.ShellError) as error:
        shell.run(rt_shell.Call(argv=(sys.executable, "-c", "raise SystemExit(1)", "pa'ss-word")))
    assert "ss-word" not in str(error.value) + (tmp_path / "run.log").read_text(encoding="utf-8")


UNHIDDEN = "never-hidden-value"
PRINT_OUT = "import os, sys; print(os.environ['V']); print('note', file=sys.stderr); sys.exit(int(os.environ['RC']))"


def out_call(value: str, rc: int = 0, *, show: bool = False) -> "rt_shell.Call":
    """Return a call that writes a value to stdout only and exits with rc."""
    env = {"V": value, "RC": str(rc)}
    return rt_shell.Call(argv=(sys.executable, "-c", PRINT_OUT), env=env, show_output=show)


def test_log_holds_sizes_only(tmp_path: Path) -> None:
    """A successful command logs the exit code and byte counts, not its output."""
    log = tmp_path / "run.log"
    assert rt_shell.Shell(log).run(out_call(UNHIDDEN)) == f"{UNHIDDEN}\n"
    text = log.read_text(encoding="utf-8")
    assert UNHIDDEN not in text
    assert "note\n" not in text
    assert "exited with 0" in text
    assert f"stdout {len(UNHIDDEN) + 1} bytes, stderr 5 bytes" in text


def test_failure_withholds_stdout(tmp_path: Path) -> None:
    """A failed command shows stderr and says that stdout is withheld."""
    log = tmp_path / "run.log"
    with pytest.raises(rt_shell.ShellError, match="stdout withheld") as error:
        rt_shell.Shell(log).run(out_call(UNHIDDEN, rc=2))
    for text in (str(error.value), log.read_text(encoding="utf-8")):
        assert UNHIDDEN not in text
        assert "note" in text
        assert "exited with 2" in text


@pytest.mark.parametrize("rc", [0, 2])
def test_show_output_logs_masked_output(tmp_path: Path, rc: int) -> None:
    """With show_output the masked stdout is in the log, and in the error on failure."""
    log = tmp_path / "run.log"
    shell = rt_shell.Shell(log)
    shell.hide(HIDDEN)
    call = out_call(f"plain {HIDDEN}", rc, show=True)
    texts = []
    if rc:
        with pytest.raises(rt_shell.ShellError) as error:
            shell.run(call)
        texts.append(str(error.value))
    else:
        shell.run(call)
    texts.append(log.read_text(encoding="utf-8"))
    for text in texts:
        assert "plain ***" in text
        assert HIDDEN not in text


def test_error_keeps_last_stderr_lines(tmp_path: Path) -> None:
    """The error and the log of a failure hold the last 40 lines of stderr."""
    code = "import sys; print(*(f'line-{n:02}' for n in range(50)), sep=chr(10), file=sys.stderr); sys.exit(1)"
    log = tmp_path / "run.log"
    with pytest.raises(rt_shell.ShellError) as error:
        rt_shell.Shell(log).run(rt_shell.Call(argv=(sys.executable, "-c", code)))
    for text in (str(error.value), log.read_text(encoding="utf-8").split("--- stderr")[1]):
        assert "line-09\n" not in text
        assert "line-10\n" in text
        assert "line-49" in text


def test_timeout_withholds_stdout(tmp_path: Path) -> None:
    """A timeout shows no stdout of the command."""
    code = "import os, time; print(os.environ['V'], flush=True); time.sleep(30)"
    call = rt_shell.Call(argv=(sys.executable, "-c", code), env={"V": UNHIDDEN}, timeout=1)
    with pytest.raises(rt_shell.ShellError, match="stdout withheld") as error:
        rt_shell.Shell(tmp_path / "run.log").run(call)
    assert UNHIDDEN not in str(error.value) + (tmp_path / "run.log").read_text(encoding="utf-8")


def test_timeout_is_masked(tmp_path: Path) -> None:
    """A timeout raises ShellError that holds no hidden value and no cause."""
    shell = rt_shell.Shell(tmp_path / "run.log")
    shell.hide(HIDDEN)
    code = "import os, time; print(os.environ['V'], flush=True); time.sleep(30)"
    call = rt_shell.Call(argv=(sys.executable, "-c", code, HIDDEN), env={"V": HIDDEN}, timeout=1)
    with pytest.raises(rt_shell.ShellError, match="timed out") as error:
        shell.run(call)
    assert error.value.__context__ is None
    log = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "***" in log
    assert HIDDEN not in str(error.value) + log


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("dial tcp 203.0.113.8:443: i/o timeout", "dial tcp ***:443: i/o timeout"),
        ("from 10.0.0.5.", "from ***."),
        ("cidr=192.0.2.0/24,ip-198.51.100.7", "cidr=***/24,ip-***"),
        ("dial tcp [2001:db8::1]:443: refused", "dial tcp [***]:443: refused"),
        ("addr:2001:db8:0:0:0:0:0:1 ok", "addr:*** ok"),
        ("lookup fe80::1%eth0: no", "lookup ***%eth0: no"),
        ("to ::ffff:203.0.113.8", "to ***:***"),
        ("listen ::1: in use", "listen ***: in use"),
    ],
)
def test_addresses_are_masked(tmp_path: Path, text: str, expected: str) -> None:
    """An address that was never hidden is masked in the error and the log."""
    shell = rt_shell.Shell(tmp_path / "run.log")
    assert shell.clean(text) == expected
    with pytest.raises(rt_shell.ShellError) as error:
        shell.run(echo_call(text, rc=1))
    assert expected in str(error.value)
    log = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert expected in log
    assert text not in str(error.value) + log


@pytest.mark.parametrize(
    "text",
    [
        "chart 0.1.0-rc.8",
        "at 12:30:45",
        "2026-12-24T12:30:45.123Z",
        "v1.32.4-3",
        "mac aa:bb:cc:dd:ee:ff",
        "std::string",
        "sha256:0123456789abcdef",
    ],
)
def test_versions_and_times_stay(tmp_path: Path, text: str) -> None:
    """A version, a time, a digest and other text with dots or colons is not masked."""
    assert rt_shell.Shell(tmp_path / "run.log").clean(text) == text


# SIGINT goes to the whole process group, as from a terminal. The child then needs a moment to save its work.
INTERRUPTED_CHILD = """
import os, pathlib, signal, sys, time
signal.signal(signal.SIGINT, lambda *_: None)
os.killpg(0, signal.SIGINT)
time.sleep(1)
print("x" * 200_000, flush=True)
pathlib.Path(sys.argv[1]).write_text("saved")
"""
INTERRUPTED_PARENT = """
import signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import rt_shell
signal.signal(signal.SIGINT, signal.default_int_handler)
argv = (sys.executable, "-c", sys.argv[2], sys.argv[4])
rt_shell.Shell(Path(sys.argv[3])).run(rt_shell.Call(argv=argv, hold_lock=sys.argv[5] == "True"))
"""


@pytest.mark.parametrize("held", [True, False])
def test_interrupt_waits_for_tofu(tmp_path: Path, *, held: bool) -> None:
    """After Ctrl-C a command with `hold_lock` ends by itself, another one is killed, and the interrupt goes on."""
    saved = tmp_path / "saved"
    args = (str(REPO_ROOT / "spikes/restore-test"), INTERRUPTED_CHILD, str(tmp_path / "x.log"), str(saved), str(held))
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", INTERRUPTED_PARENT, *args],
        capture_output=True, text=True, check=False, timeout=60, start_new_session=True,
    )  # fmt: skip
    assert "KeyboardInterrupt" in done.stderr
    assert done.returncode != 0
    assert saved.exists() == held


def test_missing_program_raises(tmp_path: Path) -> None:
    """A program that cannot start raises ShellError."""
    with pytest.raises(rt_shell.ShellError, match="no-such-program"):
        rt_shell.Shell(tmp_path / "run.log").run(rt_shell.Call(argv=("no-such-program",)))


def test_shell_passes_stdin(tmp_path: Path) -> None:
    """The bytes of stdin reach the command and do not reach the log."""
    code = "import sys; print(len(sys.stdin.buffer.read()))"
    call = rt_shell.Call(argv=(sys.executable, "-c", code), stdin=HIDDEN.encode())
    assert rt_shell.Shell(tmp_path / "run.log").run(call) == f"{len(HIDDEN)}\n"
    assert HIDDEN not in (tmp_path / "run.log").read_text(encoding="utf-8")


def test_ambient_keys_are_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Credential and cluster variables of the parent are dropped, those of the call stay."""
    monkeypatch.setenv("OVH_CLIENT_ID", "ambient")
    monkeypatch.setenv("AWS_PROFILE", "ambient")
    monkeypatch.setenv("TF_VAR_service_name", "ambient")
    monkeypatch.setenv("KUBECONFIG", "ambient")
    monkeypatch.setenv("KEPT", "kept")
    names = "('OVH_CLIENT_ID', 'AWS_PROFILE', 'TF_VAR_service_name', 'KUBECONFIG', 'KEPT', 'AWS_REGION')"
    code = f"import os; print([os.environ.get(k) for k in {names}])"
    call = rt_shell.Call(argv=(sys.executable, "-c", code), env={"AWS_REGION": "gra"})
    assert rt_shell.Shell(tmp_path / "run.log").run(call) == "[None, None, None, None, 'kept', 'gra']\n"


def test_call_repr_hides_env_and_stdin() -> None:
    call = rt_shell.Call(argv=("x",), env={"V": HIDDEN}, stdin=HIDDEN.encode())
    assert HIDDEN not in repr(call)


def test_mask_ignores_empty_values() -> None:
    assert rt_shell.mask("abc", ["", "b"]) == "a***c"


def test_mask_takes_longest_first() -> None:
    assert rt_shell.mask("abcdef ab", ["ab", "abcdef"]) == "*** ***"


def test_mask_hides_json_form() -> None:
    value = 'pa"ss\\wörd'
    text = json.dumps({"a": value}) + json.dumps({"a": value}, ensure_ascii=False)
    assert rt_shell.mask(text, [value]) == '{"a": "***"}{"a": "***"}'


SETTINGS_FILES = {
    "ovhcloud.secrets": (
        "# demo project\n"
        'export TF_VAR_service_name="demo-project-1"\n'
        "export AWS_ACCESS_KEY_ID=state-key-1\n"
        "export AWS_SECRET_ACCESS_KEY='state#secret 1'\n"
        'export OVH_CLIENT_ID="other-client-1"\n'
    ),
    "ovhcloud-admin.secrets": "OVH_CLIENT_ID=admin-id-1\nOVH_CLIENT_SECRET=admin-secret-1 # admin\n",
    "ovhcloud-dev.secrets": (
        "TF_VAR_service_name=dev-project-1\n"
        "OVH_PLAN_CLIENT_ID=plan-id-1\n"
        "OVH_PLAN_CLIENT_SECRET=plan-secret-1\n"
        "TF_VAR_environments='{\n  \"not-read\": 1\n}'\n"
    ),
    "ovhcloud-padc-dns.secrets": "DNS_STAGE_CLIENT_ID=dns-id-1\nDNS_STAGE_CLIENT_SECRET=dns-secret-1\n",
}
VALUES_IN_FILES = (
    "demo-project-1",
    "state-key-1",
    "state#secret 1",
    "admin-id-1",
    "admin-secret-1",
    "dev-project-1",
    "plan-id-1",
    "plan-secret-1",
    "dns-id-1",
    "dns-secret-1",
)


def write_settings(directory: Path, **changes: str) -> Path:
    """Write the synthetic settings files, with whole files replaced by name."""
    for name, content in {**SETTINGS_FILES, **changes}.items():
        (directory / name).write_text(content, encoding="utf-8")
    return directory


def test_settings_read_each_file(tmp_path: Path) -> None:
    """Each field comes from its own file and key, without shell quotes."""
    settings = rt_shell.load_settings(write_settings(tmp_path))
    values = {name: value.get_secret_value() for name, value in settings if isinstance(value, SecretStr)}
    assert values == {
        "demo_project": "demo-project-1",
        "dev_project": "dev-project-1",
        "admin_id": "admin-id-1",
        "admin_secret": "admin-secret-1",
        "dev_plan_id": "plan-id-1",
        "dev_plan_secret": "plan-secret-1",
        "dns_id": "dns-id-1",
        "dns_secret": "dns-secret-1",
        "state_key_id": "state-key-1",
        "state_secret": "state#secret 1",
    }
    assert settings.client_id is None
    assert settings.client_secret is None


def test_settings_read_restore_client(tmp_path: Path) -> None:
    """The client of the test comes from its file once that file exists."""
    client = "RESTORE_TEST_CLIENT_ID=rt-id-1\nRESTORE_TEST_CLIENT_SECRET=rt-secret-1\n"
    settings = rt_shell.load_settings(write_settings(tmp_path, **{"ovhcloud-restore-test.secrets": client}))
    assert settings.client_id.get_secret_value() == "rt-id-1"
    assert settings.client_secret.get_secret_value() == "rt-secret-1"


def test_settings_repr_hides_values(tmp_path: Path) -> None:
    text = repr(rt_shell.load_settings(write_settings(tmp_path)))
    assert not [value for value in VALUES_IN_FILES if value in text]


def test_same_project_refused(tmp_path: Path) -> None:
    """The demo project may not be the dev project, and the error hides it."""
    same = SETTINGS_FILES["ovhcloud-dev.secrets"].replace("dev-project-1", "demo-project-1")
    with pytest.raises(rt_shell.ShellError) as error:
        rt_shell.load_settings(write_settings(tmp_path, **{"ovhcloud-dev.secrets": same}))
    assert "demo-project-1" not in str(error.value)


@pytest.mark.parametrize(
    ("name", "content", "key"),
    [
        ("ovhcloud-admin.secrets", "OVH_CLIENT_ID=admin-id-1\n", "OVH_CLIENT_SECRET"),
        ("ovhcloud-admin.secrets", "OVH_CLIENT_ID=admin-id-1\nOVH_CLIENT_SECRET=\n", "OVH_CLIENT_SECRET"),
        ("ovhcloud-admin.secrets", "OVH_CLIENT_ID='admin-id-1\n", "OVH_CLIENT_ID"),
        ("ovhcloud-restore-test.secrets", "RESTORE_TEST_CLIENT_ID=rt-id-1\n", "RESTORE_TEST_CLIENT_SECRET"),
    ],
    ids=["absent", "empty", "open-quote", "half-client"],
)
def test_bad_key_names_file_and_key(tmp_path: Path, name: str, content: str, key: str) -> None:
    """A missing or unreadable key names the file and the key, without values."""
    with pytest.raises(rt_shell.ShellError) as error:
        rt_shell.load_settings(write_settings(tmp_path, **{name: content}))
    assert name in str(error.value)
    assert key in str(error.value)
    assert "-id-1" not in str(error.value)


def test_missing_file_is_named(tmp_path: Path) -> None:
    with pytest.raises(rt_shell.ShellError, match=re.escape("ovhcloud.secrets")):
        rt_shell.load_settings(tmp_path)


SECRETS_TOML = (REPO_ROOT / "deploy" / "secrets.toml").read_text(encoding="utf-8")


def saved_secrets() -> "list[rt_secrets.SavedSecret]":
    """Return a complete set of saved Secrets with synthetic base64 data."""
    keys = {
        "srdp-zitadel": ("masterkey",),
        "srdp-postgres": ("password", "replication-password"),
        "srdp-oauth2-proxy": ("client-id",),
        "iam-admin": ("key",),
        "iam-admin-pat": ("pat",),
        "login-client": ("pat",),
    }
    return [
        rt_secrets.SavedSecret(name=name, type="Opaque", data=dict.fromkeys(names, ENCODED))
        for name, names in keys.items()
    ]


def test_s3_secrets_are_not_saved() -> None:
    names = rt_secrets.names_to_save(SECRETS_TOML)
    assert {"srdp-zitadel", "srdp-postgres", "login-client", "iam-admin", "iam-admin-pat"} <= set(names)
    assert not set(rt_secrets.S3_SECRETS) & set(names)
    assert len(names) == len(set(names))


def test_scoped_secrets_are_not_saved() -> None:
    """A row with a scope is for another environment, so the cluster of the test does not have its Secret."""
    names = rt_secrets.names_to_save(SECRETS_TOML)
    assert not {"srdp-openmetadata", "srdp-openmetadata-jwt", "srdp-monitoring-write"} & set(names)


def test_manifests_hold_every_secret() -> None:
    """Each saved Secret becomes one Secret manifest with its type and data."""
    documents = list(yaml.safe_load_all(rt_secrets.manifests(saved_secrets(), frozenset())))
    assert [document["metadata"]["name"] for document in documents] == [item.name for item in saved_secrets()]
    assert documents[0] == {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "srdp-zitadel"},
        "type": "Opaque",
        "data": {"masterkey": ENCODED},
    }


def test_omit_leaves_out_zitadel_secrets() -> None:
    text = rt_secrets.manifests(saved_secrets(), frozenset(rt_secrets.ZITADEL_SECRETS))
    assert "srdp-zitadel" in text
    assert "iam-admin-pat" not in text


def test_complete_secret_set_passes() -> None:
    rt_secrets.require_complete(saved_secrets())


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("srdp-zitadel", "masterkey"),
        ("srdp-postgres", "replication-password"),
        ("srdp-oauth2-proxy", "client-id"),
        ("iam-admin", None),
        ("iam-admin-pat", None),
        ("login-client", None),
    ],
)
def test_incomplete_secret_set_stops(name: str, key: str | None) -> None:
    """A missing Secret or key stops and is named."""
    saved = [item for item in saved_secrets() if item.name != name]
    if key:
        saved += [
            item.model_copy(update={"data": {k: v for k, v in item.data.items() if k != key}})
            for item in saved_secrets()
            if item.name == name
        ]
    expected = f"{name}/{key}" if key else name
    with pytest.raises(rt_secrets.SecretsError, match=re.escape(expected)):
        rt_secrets.require_complete(saved)


def test_placeholder_client_id_stops() -> None:
    """A client-id that still holds the generated placeholder is refused."""
    placeholder = base64.b64encode(b"CHANGE_ME_OAUTH2_PROXY_CLIENT_ID").decode()
    saved = [
        item.model_copy(update={"data": {"client-id": SecretStr(placeholder)}})
        if item.name == "srdp-oauth2-proxy"
        else item
        for item in saved_secrets()
    ]
    with pytest.raises(rt_secrets.SecretsError, match="srdp-oauth2-proxy/client-id"):
        rt_secrets.require_complete(saved)


def test_saved_secret_repr_hides_data() -> None:
    assert ENCODED not in repr(saved_secrets())


CHART = REPO_ROOT / "deploy" / "kubernetes" / "srdp-chart"
PARAMS = {
    "domain": "rt-12241930.stage.example.test",
    "version": "0.1.0-rc.8",
    "bucket": "rt-bucket",
    "s3_host": "s3.gra.example.test",
    "s3_region": "gra",
    "backup_bucket": "rt-backup",
    "backup_s3_host": "s3.de.example.test",
    "backup_s3_region": "de",
}


def test_values_hold_no_placeholder() -> None:
    """The rendered values hold the run settings and no example value."""
    example = (CHART / "values-prod.example.yaml").read_text(encoding="utf-8")
    text = rt_values.render_values(example, rt_values.ValuesParams(**PARAMS))
    values = yaml.safe_load(text)
    assert values["global"]["domain"] == PARAMS["domain"]
    assert values["zitadel"]["zitadel"]["configmapConfig"]["ExternalDomain"] == f"auth.{PARAMS['domain']}"
    s3 = values["ducklakeStorage"]["s3"]
    assert (s3["bucket"], s3["endpoint"], s3["region"], s3["prefix"]) == (
        "rt-bucket",
        "s3.gra.example.test",
        "gra",
        "restore-test",
    )
    assert values["setup"]["image"]["tag"] == "0.1.0-rc.8"
    assert values["zitadel-db"]["backup"]["enabled"] is True
    assert "--certificatesresolvers.le.acme.tlschallenge=true" in values["traefik"]["additionalArguments"]
    for unwanted in ("LOAD_BALANCER_IP", "john@doe.com", "acme.email"):
        assert unwanted not in text


def test_values_turn_on_offsite_backup() -> None:
    """The CronJob runs each quarter to the backup bucket, with keys that the chart knows."""
    example = (CHART / "values-prod.example.yaml").read_text(encoding="utf-8")
    values = yaml.safe_load(rt_values.render_values(example, rt_values.ValuesParams(**PARAMS)))
    offsite = values["offsiteBackup"]
    s3 = {"bucket": "rt-backup", "endpoint": "s3.de.example.test", "region": "de"}
    assert offsite == {"enabled": True, "schedule": "*/15 * * * *", "s3": s3}
    known = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))["offsiteBackup"]
    assert offsite.keys() <= known.keys()
    assert s3.keys() <= known["s3"].keys()


def justfile_variable(name: str) -> list[str]:
    """Return a Justfile variable, split like a shell does."""
    command = ["just", "--justfile", str(REPO_ROOT / "Justfile"), "--evaluate", name]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return shlex.split(done.stdout)


def test_database_layer_starts_no_app(tmp_path: Path) -> None:
    args = rt_values.layer_args("database", tmp_path)
    for off in ("setup", "zitadel", "oauth2-proxy", "dagster", "api"):
        assert f"{off}.enabled=false" in args
    assert "zitadel-db.enabled=false" not in args
    assert "-f" not in args


@pytest.mark.parametrize(
    ("layer", "variable"), [("traefik", "prod_traefik_only_args"), ("auth", "prod_auth_only_args")]
)
def test_layer_follows_justfile(tmp_path: Path, layer: str, variable: str) -> None:
    """The traefik and auth layers set what the Justfile variables set."""
    assert rt_values.layer_args(layer, tmp_path) == justfile_variable(variable)


def test_database_layer_is_traefik_plus_db(tmp_path: Path) -> None:
    traefik = justfile_variable("prod_traefik_only_args")
    index = traefik.index("zitadel-db.enabled=false")
    assert rt_values.layer_args("database", tmp_path) == traefik[: index - 1] + traefik[index + 1 :]


def test_full_layer_loads_values_in_order(tmp_path: Path) -> None:
    names = ("values-platform.yaml", "values-hr.yaml", "values-ovhcloud-hr.yaml")
    expected = [arg for name in names for arg in ("-f", str(tmp_path / name))]
    assert rt_values.layer_args("full", tmp_path) == expected


def test_registry_args_follow_justfile() -> None:
    srdp_toml = (REPO_ROOT / "srdp.toml").read_text(encoding="utf-8")
    assert tomllib.loads(srdp_toml)["deploy"]["registry"]
    assert rt_values.registry_args(srdp_toml) == justfile_variable("registry_args")


# Two tables with a column `t` that differ only in the column `other`.
TABLES_WITH_COLUMN_T = (
    "CREATE TABLE {schema}.one AS SELECT 1 AS t, 10 AS other",
    "CREATE TABLE {schema}.two AS SELECT 1 AS t, 20 AS other",
)
TABLE_WITH_ALIAS_COLUMN = f"CREATE TABLE {{schema}}.clash AS SELECT 1 AS {probe_stand.ROW_ALIAS}"


@pytest.fixture
def lake() -> Iterator[duckdb.DuckDBPyConnection]:
    """An in-memory database attached under the name of the DuckLake catalog."""
    with duckdb.connect() as conn:
        conn.execute("ATTACH ':memory:' AS ducklake")
        yield conn


@pytest.fixture
def database(postgres: "Postgres") -> Iterator[psycopg2.extensions.connection]:
    """A connection to a new, empty PostgreSQL database."""
    name = f"probe_{uuid.uuid4().hex[:8]}"
    postgres.createdb(name)
    dsn = f"postgresql://postgres:pw@127.0.0.1:{postgres.port}/{name}"
    with closing(psycopg2.connect(dsn)) as conn:
        yield conn


def test_lake_checksum_reads_past_column_t(lake: duckdb.DuckDBPyConnection) -> None:
    """Lake tables with an equal column `t` and another column that differs get different checksums."""
    for statement in TABLES_WITH_COLUMN_T:
        lake.execute(statement.format(schema="ducklake.main"))
    stands = probe_stand.read_lake(lake)
    assert stands["lake.main.one"]["checksum"] != stands["lake.main.two"]["checksum"]


def test_lake_alias_column_is_refused(lake: duckdb.DuckDBPyConnection) -> None:
    """A lake table with a column named like the row alias stops the probe, and the error names the table."""
    lake.execute(TABLE_WITH_ALIAS_COLUMN.format(schema="ducklake.main"))
    with pytest.raises(probe_stand.ProbeError, match=r"lake\.main\.clash"):
        probe_stand.read_lake(lake)


def test_pg_checksum_reads_past_column_t(database: psycopg2.extensions.connection) -> None:
    """PostgreSQL tables with an equal column `t` and another column that differs get different checksums."""
    with database.cursor() as cur:
        for statement in TABLES_WITH_COLUMN_T:
            cur.execute(statement.format(schema="public"))
    stands = probe_stand.read_postgres(database, "ods")
    assert stands["ods.public.one"]["checksum"] != stands["ods.public.two"]["checksum"]


def test_pg_alias_column_is_refused(database: psycopg2.extensions.connection) -> None:
    """A PostgreSQL table with a column named like the row alias stops the probe, and the error names the table."""
    with database.cursor() as cur:
        cur.execute(TABLE_WITH_ALIAS_COLUMN.format(schema="public"))
    with pytest.raises(probe_stand.ProbeError, match=r"ods\.public\.clash"):
        probe_stand.read_postgres(database, "ods")


def test_rehearsal_uses_postgres_of_chart() -> None:
    """Both PostgreSQL servers of the rehearsal have the repository and the digest of the chart."""
    values = yaml.safe_load((REPO_ROOT / "deploy/kubernetes/srdp-chart/values.yaml").read_text(encoding="utf-8"))
    image = values["zitadel-db"]["image"]
    compose = yaml.safe_load((REPO_ROOT / "spikes/restore-test/compose.yml").read_text(encoding="utf-8"))
    used = {compose["services"][name]["image"] for name in ("db-old", "db-new")}
    assert used == {f"docker.io/{image['repository']}@{image['digest']}"}


class FakeApi:
    """Answer each method and path with a fixed value and record every call."""

    def __init__(self, answers: dict[str, object]) -> None:
        """Keep the answers, keyed by "METHOD path"; an exception is raised."""
        self._answers = answers
        self.calls: list[str] = []
        self.bodies: list[object] = []

    def call(self, method: str, path: str, body: object = None) -> object:
        """Return the answer of a known call and fail on an unknown one."""
        key = f"{method} {path}"
        self.calls.append(key)
        self.bodies.append(body)
        if key not in self._answers:
            msg = f"unexpected call {key}"
            raise AssertionError(msg)
        answer = self._answers[key]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def deletes(self) -> list[str]:
        """Return the paths of the DELETE calls in order."""
        return [call.removeprefix("DELETE ") for call in self.calls if call.startswith("DELETE ")]


PROJECT = "proj-0123"
CLOUD = f"/v1/cloud/project/{PROJECT}"
REGION = f"{CLOUD}/region/GRA11"
BUCKETS = f"/v2/publicCloud/project/{PROJECT}/storage/object/bucket"
ZONE = "/v1/domain/zone/stage.hhs.demo-platform.eu"
LB = f"{REGION}/loadbalancing/loadbalancer"


def quota_row(region: str = "GRA11", **used: int | None) -> dict[str, object]:
    """Return one quota answer with the used counts."""
    return {
        "region": region,
        "instance": {"usedInstances": used.get("usedInstances", 0), "usedCores": used.get("usedCores", 0)},
        "loadbalancer": None,
        "network": {"usedGateways": used.get("usedGateways", 0), "usedFloatingIPs": None},
        "volume": {"volumeCount": used.get("volumeCount", 0)},
    }


def region_answers(**over: object) -> dict[str, object]:
    """Return the answers of an empty region, with overrides by short name."""
    answers = {
        "instance": [],
        "volume": [],
        "loadbalancers": [],
        "floatingips": [],
        "gateways": [],
        "networks": [],
        "quota": [quota_row()],
    } | over
    paths = {
        "instance": f"{CLOUD}/instance",
        "volume": f"{CLOUD}/volume",
        "loadbalancers": LB,
        "floatingips": f"{REGION}/floatingip",
        "gateways": f"{REGION}/gateway",
        "networks": f"{REGION}/network",
        "quota": f"{CLOUD}/quota",
    }
    return {f"GET {paths[name]}": value for name, value in answers.items()}


def private(network_id: str, name: str) -> dict[str, str]:
    """Return one private network of a region answer."""
    return {"id": network_id, "name": name, "visibility": "private"}


def resources(*names: str) -> list[dict[str, str]]:
    """Return resources whose ID is `id-<name>`."""
    return [{"id": f"id-{name}", "name": name} for name in names]


def balancer(balancer_id: str, vip: str, floating: str | None = None) -> dict[str, object]:
    """Return one load balancer of a region answer."""
    floating_ip = {"id": "f", "ip": floating} if floating else None
    return {"id": balancer_id, "name": balancer_id, "region": "GRA11", "vipAddress": vip, "floatingIp": floating_ip}


def volume(volume_id: str, region: str = "GRA11") -> dict[str, str]:
    """Return one volume of the project."""
    return {"id": volume_id, "name": volume_id, "region": region}


OWN = rt_state.RunState(cluster_ids=("mine",), volume_ids=("vol-mine",), lb_ips=("203.0.113.1", "203.0.113.2"))
# The integration cluster of dev runs in the same project and gets its new name later than the code (#356).
DEV_NAMES = ("srdp-hhs-dev-integration", "platform-dev-integration")
GATEWAYS = ("k8s-cluster-mine", "k8s-cluster-other", *DEV_NAMES, "platform", "k8s-cluster-mine-2")


def leftover_region() -> dict[str, object]:
    """Return a region that holds own and foreign resources."""
    return region_answers(
        volume=[volume("vol-mine"), volume("vol-other"), volume("vol-far", "DE1")],
        loadbalancers=[
            balancer("lb-vip", "203.0.113.1"),
            balancer("lb-float", "10.0.0.5", "203.0.113.2"),
            balancer("lb-other", "203.0.113.10", "203.0.113.11"),
        ],
        floatingips=[{"id": "fip-other", "ip": "203.0.113.20"}],
        gateways=resources(*GATEWAYS),
        networks=[private(f"id-{name}", name) for name in GATEWAYS],
    )


def removal_answers() -> dict[str, object]:
    """Return the answers that removing the own leftovers needs."""
    gateway = f"{REGION}/gateway/id-k8s-cluster-mine"
    network = f"{REGION}/network/id-k8s-cluster-mine"
    return {
        f"DELETE {LB}/lb-vip": None,
        f"DELETE {LB}/lb-float": None,
        f"DELETE {CLOUD}/volume/vol-mine": None,
        f"GET {gateway}/interface": [],
        f"DELETE {gateway}": None,
        f"GET {network}/subnet": [],
        f"DELETE {network}": None,
    }


def removable_region() -> object:
    """Return the own leftovers of the region with mixed resources."""
    return rt_ovh.removable(rt_ovh.read_region(FakeApi(leftover_region()), PROJECT, "GRA11"), OWN)


def test_foreign_cluster_refused() -> None:
    """A cluster ID that the state does not hold is refused."""
    state = rt_state.RunState(cluster_ids=("mine",))
    rt_ovh.require_test_cluster("mine", state)
    with pytest.raises(rt_ovh.OvhError, match="other"):
        rt_ovh.require_test_cluster("other", state)


def test_only_known_leftovers_go() -> None:
    """Only resources of the run are deleted, in the order load balancer, volume, gateway, network."""
    api = FakeApi(removal_answers())
    rt_ovh.remove(api, PROJECT, removable_region(), OWN)
    assert api.deletes() == [
        f"{LB}/lb-vip",
        f"{LB}/lb-float",
        f"{CLOUD}/volume/vol-mine",
        f"{REGION}/gateway/id-k8s-cluster-mine",
        f"{REGION}/network/id-k8s-cluster-mine",
    ]


def test_ip_match_is_not_a_substring() -> None:
    """An address that only starts with a known address is not own."""
    answers = region_answers(
        loadbalancers=[balancer("lb", "203.0.113.12")], floatingips=[{"id": "f", "ip": "203.0.113.21"}]
    )
    region = rt_ovh.read_region(FakeApi(answers), PROJECT, "GRA11")
    left = rt_ovh.removable(region, OWN)
    assert (left.loadbalancers, left.floating_ips) == ((), ())


def test_own_floating_ip_goes() -> None:
    """A floating IP with a known address is deleted after the load balancer."""
    answers = region_answers(
        loadbalancers=[balancer("lb", "203.0.113.1")], floatingips=[{"id": "fip", "ip": "203.0.113.2"}]
    )
    region = rt_ovh.removable(rt_ovh.read_region(FakeApi(answers), PROJECT, "GRA11"), OWN)
    api = FakeApi({f"DELETE {LB}/lb": None, f"DELETE {REGION}/floatingip/fip": None})
    rt_ovh.remove(api, PROJECT, region, OWN)
    assert api.deletes() == [f"{LB}/lb", f"{REGION}/floatingip/fip"]


def test_interfaces_and_subnets_go_first() -> None:
    """Interfaces go before their gateway and subnets before their network."""
    answers = removal_answers()
    gateway = f"{REGION}/gateway/id-k8s-cluster-mine"
    network = f"{REGION}/network/id-k8s-cluster-mine"
    answers[f"GET {gateway}/interface"] = [{"id": "if-1"}]
    answers[f"GET {network}/subnet"] = [{"id": "sub-1"}]
    answers[f"DELETE {gateway}/interface/if-1"] = None
    answers[f"DELETE {network}/subnet/sub-1"] = None
    api = FakeApi(answers)
    rt_ovh.remove(api, PROJECT, removable_region(), OWN)
    assert api.deletes()[3:] == [f"{gateway}/interface/if-1", gateway, f"{network}/subnet/sub-1", network]


def test_missing_resource_counts_as_gone() -> None:
    """A 404 on DELETE is no error."""
    answers = removal_answers()
    answers[f"DELETE {LB}/lb-vip"] = rt_ovh.OvhError("DELETE x: status 404", 404)
    rt_ovh.remove(FakeApi(answers), PROJECT, removable_region(), OWN)


def test_failed_delete_tries_the_rest() -> None:
    """Every resource is tried; the error names each failed call without the project ID."""
    answers = removal_answers()
    answers[f"DELETE {LB}/lb-vip"] = rt_ovh.OvhError("refused", 409)
    answers[f"DELETE {CLOUD}/volume/vol-mine"] = rt_ovh.OvhError("refused", 500)
    api = FakeApi(answers)
    with pytest.raises(rt_ovh.OvhError) as caught:
        rt_ovh.remove(api, PROJECT, removable_region(), OWN)
    assert api.deletes()[-1] == f"{REGION}/network/id-k8s-cluster-mine"
    message = str(caught.value)
    assert "DELETE /v1/cloud/project/{project}/region/GRA11/loadbalancing/loadbalancer/lb-vip" in message
    assert "DELETE /v1/cloud/project/{project}/volume/vol-mine" in message
    assert PROJECT not in message


def test_remove_filters_to_own_resources() -> None:
    """A full region passed straight to remove gives no DELETE for foreign resources."""
    region = rt_ovh.read_region(FakeApi(leftover_region()), PROJECT, "GRA11")
    api = FakeApi(removal_answers())
    rt_ovh.remove(api, PROJECT, region, OWN)
    assert api.deletes() == [
        f"{LB}/lb-vip",
        f"{LB}/lb-float",
        f"{CLOUD}/volume/vol-mine",
        f"{REGION}/gateway/id-k8s-cluster-mine",
        f"{REGION}/network/id-k8s-cluster-mine",
    ]


@pytest.mark.parametrize(
    ("section", "value"),
    [
        ("instance", {"usedInstances": 0}),
        ("loadbalancer", {}),
        ("network", {"usedGateways": 0}),
        ("volume", {}),
    ],
)
def test_missing_quota_key_raises(section: str, value: dict[str, int]) -> None:
    """A present quota section without a used count is an error."""
    api = FakeApi(region_answers(quota=[quota_row() | {section: value}]))
    with pytest.raises(rt_ovh.OvhError, match="unexpected answer"):
        rt_ovh.read_region(api, PROJECT, "GRA11")


def test_null_quota_sections_count_as_zero() -> None:
    """A null or absent quota section gives no use."""
    rows = [{"region": "GRA11", "instance": None, "network": None}]
    region = rt_ovh.read_region(FakeApi(region_answers(quota=rows)), PROJECT, "GRA11")
    assert rt_ovh.in_use(region) == []


def test_full_gateway_page_raises() -> None:
    """A gateway list as long as the page maximum can be cut off."""
    names = [f"g{number}" for number in range(50)]
    with pytest.raises(rt_ovh.OvhError, match="50"):
        rt_ovh.read_region(FakeApi(region_answers(gateways=resources(*names))), PROJECT, "GRA11")
    region = rt_ovh.read_region(FakeApi(region_answers(gateways=resources(*names[:49]))), PROJECT, "GRA11")
    assert len(region.gateways) == 49


def test_quota_in_use_blocks() -> None:
    """A used quota blocks a region with empty lists; zero and null do not."""
    busy = region_answers(quota=[quota_row(usedGateways=1)])
    assert rt_ovh.in_use(rt_ovh.read_region(FakeApi(busy), PROJECT, "GRA11")) == ["quota usedGateways=1"]
    idle = region_answers(quota=[quota_row(usedCores=None)])
    assert rt_ovh.in_use(rt_ovh.read_region(FakeApi(idle), PROJECT, "GRA11")) == []


def test_public_network_is_no_leftover() -> None:
    """Only private networks count as part of the region."""
    public = {"id": "ext", "name": "Ext-Net", "visibility": "public"}
    region = rt_ovh.read_region(FakeApi(region_answers(networks=[public])), PROJECT, "GRA11")
    assert region.networks == ()
    assert rt_ovh.in_use(region) == []
    answers = region_answers(networks=[public, private("n1", "rest")])
    assert rt_ovh.in_use(rt_ovh.read_region(FakeApi(answers), PROJECT, "GRA11")) == ["network rest"]


def test_missing_quota_row_raises() -> None:
    """A quota answer without the region is an error."""
    api = FakeApi(region_answers(quota=[quota_row("DE1")]))
    with pytest.raises(rt_ovh.OvhError, match="GRA11"):
        rt_ovh.read_region(api, PROJECT, "GRA11")


def test_failed_read_is_not_empty() -> None:
    """A 500 on the gateways makes the whole read fail."""
    api = FakeApi(region_answers(gateways=rt_ovh.OvhError("status 500", 500)))
    with pytest.raises(rt_ovh.OvhError):
        rt_ovh.read_region(api, PROJECT, "GRA11")


@pytest.mark.parametrize("answer", [None, {}, [{"name": "no id"}]])
def test_odd_answer_is_not_empty(answer: object) -> None:
    """An answer with another shape is an error, not an empty list."""
    api = FakeApi(region_answers(gateways=answer))
    with pytest.raises(rt_ovh.OvhError, match="unexpected answer"):
        rt_ovh.read_region(api, PROJECT, "GRA11")


def test_wait_free_times_out() -> None:
    """A region that stays busy ends in an error that names the rest."""
    api = FakeApi(region_answers(gateways=resources("stuck")))
    slept: list[float] = []
    with pytest.raises(rt_ovh.OvhError, match="gateway stuck"):
        rt_ovh.wait_free(
            lambda: rt_ovh.read_region(api, PROJECT, "GRA11"), rt_ovh.Watch(timeout=60, interval=15), slept.append
        )
    assert sum(slept) == 60


def test_wait_free_returns_when_free() -> None:
    """A region that becomes free ends the wait."""
    regions = iter(
        [
            rt_ovh.read_region(FakeApi(region_answers(gateways=resources("g"))), PROJECT, "GRA11"),
            rt_ovh.read_region(FakeApi(region_answers()), PROJECT, "GRA11"),
        ]
    )
    slept: list[float] = []
    rt_ovh.wait_free(lambda: next(regions), rt_ovh.Watch(), slept.append)
    assert slept == [15]


def network(vlan: int | None, name: str = "k8s-cluster-mine") -> object:
    """Return a network of a snapshot."""
    return rt_ovh.Network(id=f"id-{name}-{vlan}", name=name, vlan=vlan)


def snapshot(**over: object) -> object:
    """Return a snapshot, empty unless overridden."""
    return rt_ovh.Snapshot(**{"clusters": {}, "networks": (), "user_ids": (), "buckets": ()} | over)


def test_dev_vlan_conflicts() -> None:
    """The network of the cluster conflicts on a forbidden VLAN only."""
    forbidden = frozenset({10})
    assert rt_ovh.vlan_conflict([network(10)], "mine", forbidden) == network(10)
    assert rt_ovh.vlan_conflict([network(1234)], "mine", forbidden) is None


@pytest.mark.parametrize("networks", [[], [(10, "k8s-cluster-mine-2")], [(None, "k8s-cluster-mine")]])
def test_unchecked_vlan_raises(networks: list[tuple[int | None, str]]) -> None:
    """Without a network of the cluster with a VLAN, nothing is checked."""
    with pytest.raises(rt_ovh.OvhError):
        rt_ovh.vlan_conflict([network(vlan, name) for vlan, name in networks], "mine", frozenset({10}))


def test_dev_project_vlan_is_forbidden() -> None:
    """VLANs of the dev project, of the earlier state and VLAN 10 are forbidden."""
    before = snapshot(networks=(network(20, "demo"),))
    assert rt_ovh.dev_vlans(before, [network(30, "dev"), network(None, "public")]) == frozenset({10, 20, 30})


def record(field_type: str, sub_domain: str | None, record_id: int = 1) -> object:
    """Return a DNS record."""
    return rt_ovh.Record(id=record_id, fieldType=field_type, subDomain=sub_domain, target="203.0.113.1")


def test_stage_record_is_foreign() -> None:
    """Only apex NS and SOA and the own A records are not foreign."""
    records = [
        record("A", "stage"),
        record("NS", ""),
        record("SOA", None),
        record("A", "rt-12241000"),
        record("A", "*.rt-12241000"),
        record("TXT", "rt-12241000"),
        record("A", "rt-12230900"),
        record("NS", "sub"),
    ]
    assert rt_ovh.foreign_records(records, "12241000") == [
        "A stage",
        "TXT rt-12241000",
        "A rt-12230900",
        "NS sub",
    ]


def zone_answers(*records: tuple[int, str, str]) -> dict[str, object]:
    """Return the answers of a zone with records as (ID, type, subdomain)."""
    answers: dict[str, object] = {f"GET {ZONE}/record": [record_id for record_id, _, _ in records]}
    for record_id, field_type, sub_domain in records:
        answers[f"GET {ZONE}/record/{record_id}"] = {
            "id": record_id,
            "fieldType": field_type,
            "subDomain": sub_domain,
            "target": "203.0.113.9",
            "ttl": 0,
        }
    answers[f"POST {ZONE}/refresh"] = None
    return answers


def test_dns_removes_own_records_only() -> None:
    """Two own records are deleted and the zone is refreshed."""
    answers = zone_answers(
        (1, "A", "rt-12241000"), (2, "A", "*.rt-12241000"), (3, "A", "stage"), (4, "TXT", "rt-12241000")
    )
    answers |= {f"DELETE {ZONE}/record/1": None, f"DELETE {ZONE}/record/2": None}
    api = FakeApi(answers)
    rt_ovh.remove_records(api, "12241000")
    assert [call for call in api.calls if not call.startswith("GET ")] == [
        f"DELETE {ZONE}/record/1",
        f"DELETE {ZONE}/record/2",
        f"POST {ZONE}/refresh",
    ]


def test_read_records_returns_the_zone() -> None:
    """Every record of the zone is returned, own or not."""
    api = FakeApi(zone_answers((1, "A", "rt-12241000"), (3, "A", "stage")))
    assert [(item.id, item.subDomain) for item in rt_ovh.read_records(api)] == [(1, "rt-12241000"), (3, "stage")]


@pytest.mark.parametrize("refresh", [None, "refused"])
def test_refused_record_delete_is_reported(refresh: str | None) -> None:
    """A refused delete is reported, also when the refresh fails too."""
    answers = zone_answers((1, "A", "rt-12241000"), (2, "A", "*.rt-12241000"))
    answers |= {f"DELETE {ZONE}/record/1": rt_ovh.OvhError("refused", 403), f"DELETE {ZONE}/record/2": None}
    if refresh:
        answers[f"POST {ZONE}/refresh"] = rt_ovh.OvhError(refresh, 500)
    api = FakeApi(answers)
    with pytest.raises(rt_ovh.OvhError) as caught:
        rt_ovh.remove_records(api, "12241000")
    message = str(caught.value)
    assert f"DELETE {ZONE}/record/1: status 403" in message
    assert (f"POST {ZONE}/refresh: status 500" in message) == bool(refresh)
    assert api.deletes() == [f"{ZONE}/record/1", f"{ZONE}/record/2"]
    assert api.calls[-1] == f"POST {ZONE}/refresh"


def test_dns_creates_and_updates_own_records() -> None:
    """An existing own record is updated, a missing one created, then the zone is refreshed."""
    answers = zone_answers((1, "A", "rt-12241000"), (3, "A", "stage"))
    answers |= {f"PUT {ZONE}/record/1": None, f"POST {ZONE}/record": {}}
    api = FakeApi(answers)
    rt_ovh.set_records(api, "12241000", "203.0.113.1")
    writes = [(call, body) for call, body in zip(api.calls, api.bodies, strict=True) if not call.startswith("GET ")]
    assert writes == [
        (f"PUT {ZONE}/record/1", {"subDomain": "rt-12241000", "target": "203.0.113.1", "ttl": 60}),
        (
            f"POST {ZONE}/record",
            {"fieldType": "A", "subDomain": "*.rt-12241000", "target": "203.0.113.1", "ttl": 60},
        ),
        (f"POST {ZONE}/refresh", None),
    ]


@pytest.mark.parametrize(("run_id", "ip"), [("", "203.0.113.1"), ("12241000", "example.org"), ("12241000", "::1")])
def test_dns_refuses_bad_input(run_id: str, ip: str) -> None:
    """An empty run ID or a target that is no IPv4 address changes nothing."""
    api = FakeApi({})
    with pytest.raises(rt_ovh.OvhError):
        rt_ovh.set_records(api, run_id, ip)
    assert api.calls == []


def snapshot_answers() -> dict[str, object]:
    """Return the answers of a project with one cluster, network, user and bucket."""
    return {
        f"GET {CLOUD}/kube": ["c1", "gone"],
        f"GET {CLOUD}/kube/c1": {"id": "c1", "name": "dev", "region": "GRA11", "status": "READY"},
        f"GET {CLOUD}/kube/gone": rt_ovh.OvhError("status 404", 404),
        f"GET {CLOUD}/network/private": [{"id": "pn-1", "name": "net", "vlanId": 10}],
        f"GET {CLOUD}/user": [{"id": 7, "username": "u"}],
        f"GET {BUCKETS}": [{"id": "b", "targetSpec": {"name": "lake"}}],
    }


def test_snapshot_reads_the_project() -> None:
    """The snapshot holds clusters with status, networks, users and buckets."""
    result = rt_ovh.read_snapshot(FakeApi(snapshot_answers()), PROJECT)
    assert result == snapshot(
        clusters={"c1": "dev GRA11 READY"},
        networks=(rt_ovh.Network(id="pn-1", name="net", vlan=10),),
        user_ids=("7",),
        buckets=("lake",),
    )


def test_failed_cluster_read_raises() -> None:
    """A cluster that cannot be read is an error."""
    answers = snapshot_answers() | {f"GET {CLOUD}/kube/c1": rt_ovh.OvhError("status 500", 500)}
    with pytest.raises(rt_ovh.OvhError):
        rt_ovh.read_snapshot(FakeApi(answers), PROJECT)


def test_changed_dev_cluster_is_reported() -> None:
    """A status change, a new and a lost cluster are reported."""
    before = snapshot(clusters={"a": "dev GRA11 READY", "b": "old GRA11 READY"})
    after = snapshot(clusters={"a": "dev GRA11 UPDATING", "c": "new GRA11 READY"})
    assert rt_ovh.snapshot_changes(before, after) == [
        "cluster changed: a (dev GRA11 READY -> dev GRA11 UPDATING)",
        "cluster removed: b (old GRA11 READY)",
        "cluster added: c (new GRA11 READY)",
    ]


def test_new_network_is_reported() -> None:
    """Networks, users and buckets are reported in both directions."""
    before = snapshot(networks=(network(10, "old"),), user_ids=("1",), buckets=("a",))
    after = snapshot(networks=(network(20, "new"),), user_ids=("2",), buckets=("b",))
    assert rt_ovh.snapshot_changes(before, after) == [
        "network removed: id-old-10 (old vlan 10)",
        "network added: id-new-20 (new vlan 20)",
        "user removed: 1",
        "user added: 2",
        "bucket removed: a",
        "bucket added: b",
    ]
    assert rt_ovh.snapshot_changes(before, before) == []


def mock_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    """Return a client that answers from a handler."""
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_login_and_call_send_the_token() -> None:
    """Login posts the client credentials and each call sends the token."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "www.ovh.com":
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(200, json=["x"])

    api = rt_ovh.login(mock_client(handler), SecretStr("id"), SecretStr("secret"))
    assert api.call("GET", "/v1/me") == ["x"]
    assert str(seen[0].url) == "https://www.ovh.com/auth/oauth2/token"
    assert seen[0].content == b"grant_type=client_credentials&scope=all&client_id=id&client_secret=secret"
    assert str(seen[1].url) == "https://eu.api.ovh.com/v1/me"
    assert seen[1].headers["Authorization"] == "Bearer tok"


@pytest.mark.parametrize(
    "response",
    [httpx.Response(401, text="secret"), httpx.Response(200, json={}), httpx.Response(200, text="secret")],
)
def test_failed_login_raises(response: httpx.Response) -> None:
    """A refused or odd token answer raises without the body."""
    with pytest.raises(rt_ovh.OvhError) as caught:
        rt_ovh.login(mock_client(lambda _: response), SecretStr("id"), SecretStr("secret"))
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("response", [httpx.Response(500, text="hidden"), httpx.Response(200, text="hidden")])
def test_api_error_holds_no_body_or_project(response: httpx.Response) -> None:
    """The error has method, path and status, without the body and the project ID."""
    api = rt_ovh.OvhApi(mock_client(lambda _: response), SecretStr("tok"))
    with pytest.raises(rt_ovh.OvhError) as caught:
        api.call("GET", f"{CLOUD}/kube")
    message = str(caught.value)
    assert f"GET /v1/cloud/project/{{project}}/kube: status {response.status_code}" in message
    assert PROJECT not in message
    assert "hidden" not in message
    assert caught.value.status == response.status_code


def test_transport_error_hides_the_url() -> None:
    """A connection failure raises OvhError without context that holds the URL."""

    def handler(request: httpx.Request) -> httpx.Response:
        msg = f"cannot reach {request.url}"
        raise httpx.ConnectError(msg)

    api = rt_ovh.OvhApi(mock_client(handler), SecretStr("tok"))
    with pytest.raises(rt_ovh.OvhError) as caught:
        api.call("GET", f"{BUCKETS}")
    assert PROJECT not in str(caught.value)
    assert caught.value.__suppress_context__


def test_api_refuses_other_paths() -> None:
    """A path outside /v1 and /v2 is refused."""
    api = rt_ovh.OvhApi(mock_client(lambda _: httpx.Response(200)), SecretStr("tok"))
    with pytest.raises(rt_ovh.OvhError):
        api.call("GET", "https://example.org/x")


def test_api_follows_every_page() -> None:
    """A paginated list is read to its last page."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "X-Pagination-Cursor" not in request.headers:
            return httpx.Response(200, json=[1], headers={"X-Pagination-Cursor-Next": "two"})
        assert request.headers["X-Pagination-Cursor"] == "two"
        return httpx.Response(200, json=[2])

    api = rt_ovh.OvhApi(mock_client(handler), SecretStr("tok"))
    assert api.call("GET", BUCKETS) == [1, 2]


def test_repeated_page_cursor_raises() -> None:
    """A cursor that repeats ends in an error."""
    response = httpx.Response(200, json=[1], headers={"X-Pagination-Cursor-Next": "same"})
    api = rt_ovh.OvhApi(mock_client(lambda _: response), SecretStr("tok"))
    with pytest.raises(rt_ovh.OvhError, match="cursor"):
        api.call("GET", BUCKETS)


class MemoryStore:
    """Objects in a dict; `cut` shortens each written body by that many bytes.

    Each write makes a version. Without `keeps_versions`, a write also changes the old versions.
    """

    def __init__(self, objects: dict[str, bytes], cut: int = 0) -> None:
        """Keep the objects and the number of bytes to cut."""
        self.objects = dict(objects)
        self.versions: dict[str, tuple[str, bytes]] = {}
        self.keeps_versions = True
        self._cut = cut

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size of each object under a prefix."""
        return {key: len(body) for key, body in self.objects.items() if key.startswith(prefix)}

    def read(self, key: str, version: str = "") -> bytes:
        """Return one object, or one version of it."""
        return self.versions[version][1] if version else self.objects[key]

    def write(self, key: str, body: bytes) -> str:
        """Store one object and return its version."""
        self.objects[key] = body[: len(body) - self._cut]
        if not self.keeps_versions:
            self.versions = {name: (old, body if old == key else kept) for name, (old, kept) in self.versions.items()}
        version = f"v{len(self.versions) + 1}"
        self.versions[version] = (key, body)
        return version

    def delete(self, key: str, version: str = "") -> None:
        """Delete one object, or one version of it."""
        if version:
            del self.versions[version]
        else:
            del self.objects[key]


ROUTE = rt_lake.Route(source_prefix="lake/", target_prefix="copy/")


def test_copy_moves_the_prefix() -> None:
    """Objects under the source prefix arrive under the target prefix."""
    source = MemoryStore({"lake/a": b"12", "lake/b/c": b"345", "other": b"x"})
    target = MemoryStore({"keep": b"z"})
    assert rt_lake.copy_objects(source, target, ROUTE) == {"copy/a": 2, "copy/b/c": 3}
    assert target.objects == {"keep": b"z", "copy/a": b"12", "copy/b/c": b"345"}


def test_copy_size_difference_fails() -> None:
    """A cut object ends in an error with its key."""
    with pytest.raises(rt_lake.CopyError, match="copy/a"):
        rt_lake.copy_objects(MemoryStore({"lake/a": b"12"}), MemoryStore({}, cut=1), ROUTE)


@pytest.mark.parametrize(
    ("objects", "prefix"), [({}, "lake/"), ({"lake/a": b"1"}, "lak3/")], ids=["empty", "wrong-prefix"]
)
def test_empty_source_fails(objects: dict[str, bytes], prefix: str) -> None:
    """A source listing without objects ends in an error before any write."""
    target = MemoryStore({"copy/old": b"1"})
    route = rt_lake.Route(source_prefix=prefix, target_prefix="copy/")
    with pytest.raises(rt_lake.CopyError, match="no object"):
        rt_lake.copy_objects(MemoryStore(objects), target, route)
    assert target.objects == {"copy/old": b"1"}


def test_extra_target_object_fails() -> None:
    """A target object without source ends in an error."""
    with pytest.raises(rt_lake.CopyError, match="copy/old"):
        rt_lake.copy_objects(MemoryStore({"lake/a": b"1"}), MemoryStore({"copy/old": b"1"}), ROUTE)


def test_source_object_added_during_copy_fails() -> None:
    """A source object that the target lacks ends in an error."""
    source = MemoryStore({"lake/a": b"1"})
    target = MemoryStore({})

    def write(key: str, body: bytes) -> None:
        source.objects["lake/late"] = b"1"
        target.objects[key] = body

    target.write = write
    with pytest.raises(rt_lake.CopyError, match="copy/late"):
        rt_lake.copy_objects(source, target, ROUTE)


class KeyRefusedError(Exception):
    """A stand-in for botocore's ClientError."""

    def __init__(self, code: str) -> None:
        """Keep the error code in the botocore shape."""
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


@pytest.mark.parametrize("code", ["SignatureDoesNotMatch", "NoSuchBucket", "InvalidAccessKeyId", "AccessDenied"])
def test_new_key_gets_time(code: str) -> None:
    """A refused new key is retried until it works."""
    failures = [KeyRefusedError(code), KeyRefusedError(code)]
    slept: list[float] = []

    def probe() -> None:
        if failures:
            raise failures.pop()

    rt_lake.wait_for_key(probe, slept.append)
    assert len(slept) == 2


def test_refused_key_times_out() -> None:
    """A refusal that stays ends after 300 seconds."""
    slept: list[float] = []

    def probe() -> None:
        code = "AccessDenied"
        raise KeyRefusedError(code)

    with pytest.raises(rt_lake.CopyError, match="AccessDenied"):
        rt_lake.wait_for_key(probe, slept.append)
    assert sum(slept) == 300


@pytest.mark.parametrize("error", [KeyRefusedError("InternalError"), ValueError("boom")])
def test_other_key_error_raises_at_once(error: Exception) -> None:
    """Another error is not retried."""
    slept: list[float] = []

    def probe() -> None:
        raise error

    with pytest.raises(type(error)):
        rt_lake.wait_for_key(probe, slept.append)
    assert slept == []


class FakeS3:
    """The S3 calls of the lake store, over a dict, with one object per page."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        """Keep the objects."""
        self.objects = objects
        self.requests: list[dict[str, object]] = []

    def get_paginator(self, operation_name: str) -> "FakeS3":
        """Return itself as the paginator of the listing."""
        assert operation_name == "list_objects_v2"
        return self

    def paginate(self, **listing: str) -> list[dict[str, object]]:
        """Return the pages, and an empty page without `Contents`."""
        pages = [
            {"Contents": [{"Key": key, "Size": len(body)}]}
            for key, body in self.objects.items()
            if key.startswith(listing.get("Prefix", ""))
        ]
        return [*pages, {}]

    def get_object(self, **request: str) -> dict[str, object]:
        """Return one object as a stream."""
        self.requests.append(request)
        return {"Body": io.BytesIO(self.objects[request["Key"]])}

    def put_object(self, **request: object) -> dict[str, str]:
        """Store one object."""
        self.objects[request["Key"]] = request["Body"]
        return {"VersionId": "v7"}

    def delete_object(self, **request: str) -> dict[str, object]:
        """Record the request."""
        self.requests.append(request)
        return {}


def test_s3_store_reads_every_page() -> None:
    """The store lists all pages under a prefix, reads and writes."""
    client = FakeS3({"lake/a": b"1", "lake/b": b"22", "x": b""})
    store = rt_lake.S3Store(client, "bucket")
    assert store.sizes("lake/") == {"lake/a": 1, "lake/b": 2}
    assert store.write("lake/c", b"333") == "v7"
    assert store.read("lake/c") == b"333"


def test_s3_store_names_the_version() -> None:
    """A read and a delete send a version only when they get one."""
    client = FakeS3({"a": b"1"})
    store = rt_lake.S3Store(client, "bucket")
    for call in (store.read, store.delete):
        client.requests.clear()
        call("a")
        call("a", "v1")
        assert client.requests == [
            {"Bucket": "bucket", "Key": "a"},
            {"Bucket": "bucket", "Key": "a", "VersionId": "v1"},
        ]


class VersionS3:
    """The S3 calls of a versioned bucket that holds versions and delete markers, with one entry per page."""

    def __init__(self, versions: list[tuple[str, str]], markers: list[tuple[str, str]]) -> None:
        """Keep the key and the ID of each version and delete marker."""
        self.entries = {"Versions": versions, "DeleteMarkers": markers}
        self.kept: set[str] = set()
        self.batches: list[int] = []

    def get_paginator(self, operation_name: str) -> "VersionS3":
        """Return itself as the paginator of the listing."""
        assert operation_name == "list_object_versions"
        return self

    def paginate(self, **listing: str) -> list[dict[str, object]]:
        """Return the pages, and an empty page."""
        assert listing == {"Bucket": "lake"}
        pages = [
            {kind: [{"Key": key, "VersionId": version, "IsLatest": True}]}
            for kind, entries in self.entries.items()
            for key, version in entries
        ]
        return [*pages, {}]

    def delete_objects(self, **request: object) -> dict[str, object]:
        """Delete exactly the named versions, and refuse those in `kept`."""
        objects = request["Delete"]["Objects"]
        assert all(entry.keys() == {"Key", "VersionId"} for entry in objects)
        self.batches.append(len(objects))
        gone = {(entry["Key"], entry["VersionId"]) for entry in objects if entry["VersionId"] not in self.kept}
        self.entries = {kind: [item for item in items if item not in gone] for kind, items in self.entries.items()}
        return {"Errors": [{"Key": "a", "Code": "AccessDenied"}]} if self.kept else {}


def version_client(monkeypatch: pytest.MonkeyPatch, client: VersionS3) -> object:
    """Patch make_client to return the client, and return the settings to use."""
    monkeypatch.setattr(rt_lake.padc_lake, "make_client", lambda _settings: client)
    return rt_lake.padc_lake.LakeSettings("lake", "https://s3.example.org", "gra", "id", "secret")


def test_empty_deletes_every_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Old versions and delete markers go too, over more pages and more than one delete request."""
    versions = [("a", f"v{number}") for number in range(1200)]
    client = VersionS3(versions, [("a", "m1"), ("b", "m2")])
    assert rt_lake.empty_versions(version_client(monkeypatch, client)) == 1202
    assert client.entries == {"Versions": [], "DeleteMarkers": []}
    assert client.batches == [1000, 202]


def test_kept_version_fails_the_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """A version that S3 does not delete ends in an error with its key and the reason."""
    client = VersionS3([("a", "v1"), ("b", "v2")], [])
    client.kept = {"v1"}
    with pytest.raises(RuntimeError, match=r"1 versions remain, first: \['a'\].*AccessDenied"):
        rt_lake.empty_versions(version_client(monkeypatch, client))


class BucketS3:
    """The S3 calls of listing and deleting, over several buckets."""

    def __init__(self, buckets: dict[str, list[str]]) -> None:
        """Keep the keys of each bucket."""
        self.buckets = buckets

    def get_paginator(self, operation_name: str) -> "BucketS3":
        """Return itself as the paginator of the listing."""
        assert operation_name == "list_objects_v2"
        return self

    def paginate(self, **listing: str) -> list[dict[str, object]]:
        """Return one page with the keys of the bucket."""
        return [{"Contents": [{"Key": key, "Size": 1} for key in self.buckets[listing["Bucket"]]]}]

    def delete_objects(self, **request: object) -> dict[str, object]:
        """Delete the keys of one batch."""
        gone = {entry["Key"] for entry in request["Delete"]["Objects"]}
        name = request["Bucket"]
        self.buckets[name] = [key for key in self.buckets[name] if key not in gone]
        return {}


def lake_client(monkeypatch: pytest.MonkeyPatch) -> tuple[BucketS3, list[object], object]:
    """Patch make_client and return the client, the settings it got and the settings to use."""
    client = BucketS3({"lake": ["a", "b"], "other": ["c"]})
    seen: list[object] = []

    def make_client(settings: object) -> BucketS3:
        seen.append(settings)
        return client

    monkeypatch.setattr(rt_lake.padc_lake, "make_client", make_client)
    settings = rt_lake.padc_lake.LakeSettings("lake", "https://s3.example.org", "gra", "id", "secret")
    return client, seen, settings


def test_empty_lake_empties_its_bucket_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the bucket of the settings is emptied, with a client from these settings."""
    client, seen, settings = lake_client(monkeypatch)
    assert rt_lake.empty_lake(settings) == 2
    assert client.buckets == {"lake": [], "other": ["c"]}
    assert seen == [settings]


def test_open_store_uses_its_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    """The store lists the bucket of the settings."""
    _, seen, settings = lake_client(monkeypatch)
    assert rt_lake.open_store(settings).sizes("") == {"a": 1, "b": 1}
    assert seen == [settings]


DEMO = "demo-project-1"
DEMO_CLOUD = f"/v1/cloud/project/{DEMO}"
DEMO_REGION = f"{DEMO_CLOUD}/region/GRA11"
DEMO_LB = f"{DEMO_REGION}/loadbalancing/loadbalancer"
DEV_CLUSTER = {"id": "dev", "name": "platform-dev-integration", "region": "RBX-A", "status": "READY"}
DEV_NETWORK = {"id": "pn-dev", "name": "platform-dev-integration", "vlanId": 10}
LB_IP = "203.0.113.1"
RUN_ID = "12241000"
TOFU_ROOTS = {"ovhcloud": "platform", "restore-test": "bucket", "access": "access"}
PLATFORM_OUTPUTS = {
    "ducklake_bucket": "rt-lake",
    "s3_host": "s3.gra.example.test",
    "s3_region": "gra",
    "ducklake_writer_access_key_id": "writer-id-1",
    "ducklake_writer_secret_access_key": "writer-secret-1",
    "ducklake_reader_access_key_id": "reader-id-1",
    "ducklake_reader_secret_access_key": "reader-secret-1",
}
BUCKET_OUTPUTS = {
    "bucket": "rt-backup",
    "s3_host": "s3.de.example.test",
    "s3_region": "de",
    "access_key_id": "backup-id-1",
    "secret_access_key": "backup-secret-1",
    "writer_access_key_id": "nightly-id-1",
    "writer_secret_access_key": "backup-secret-2",
}
NEW_PLATFORM_OUTPUTS = PLATFORM_OUTPUTS | {
    "ducklake_bucket": "rt-lake-2",
    "ducklake_writer_secret_access_key": "writer-secret-2",
    "ducklake_reader_secret_access_key": "reader-secret-2",
}
DATABASES = ("zitadel", "dagster", "marquez", "ducklake", "ods", "hr")
ALLOWED_LOAD_ERRORS = 'ERROR:  current user cannot be dropped\nERROR:  role "postgres" already exists\n'
ACCESS_OUTPUTS = {"client_id": "rt-id-1", "client_secret": "rt-secret-1"}
NOT_TEXT = b"\xff\xfe\x00\r\n\x80 "
DUMP_BODY = b"--\n" + NOT_TEXT + b"\n-- PostgreSQL database cluster dump complete\n--\n\n"


def pod_item(name: str, *, ready: bool = True, phase: str = "Running", **spec: object) -> dict[str, object]:
    """Return one pod of `kubectl get pods -o json`."""
    status = {"phase": phase, "conditions": [{"type": "Ready", "status": str(ready)}]}
    return {"kind": "Pod", "metadata": {"name": name}, "spec": spec, "status": status}


def tofu_resource(address: str, **values: str) -> dict[str, object]:
    """Return one resource of `tofu show -json`."""
    return {"address": address, "type": address.split(".", maxsplit=1)[0], "values": values}


BUCKET_RESOURCE = tofu_resource("ovh_cloud_storage_object_bucket.x", id="b")


def cluster_resource(cluster_id: str = "c1") -> dict[str, object]:
    """Return the cluster resource of `tofu show -json`."""
    kubeconfig = f"kubeconfig of {cluster_id}"
    return tofu_resource("ovh_cloud_project_kube.srdp", id=cluster_id, region="GRA11", kubeconfig=kubeconfig)


class LoggedStore(MemoryStore):
    """The objects of one bucket of the world, which records each write."""

    def __init__(self, name: str, events: list[str]) -> None:
        """Start empty."""
        super().__init__({})
        self._name = name
        self._events = events

    def write(self, key: str, body: bytes) -> str:
        """Store one object and return its version."""
        self._events.append(f"put {self._name} {key}")
        return super().write(key, body)


class NightlyStore:
    """The backup bucket for the key of the nightly Job, which can only list and write, plus the `extra` rights."""

    def __init__(self, store: LoggedStore, extra: set[str]) -> None:
        """Keep the bucket and the extra rights."""
        self._store = store
        self._extra = extra
        self.sizes = store.sizes
        self.write = store.write

    def _need(self, right: str) -> None:
        """Refuse a call without its right."""
        if right not in self._extra:
            code = "AccessDenied"
            raise KeyRefusedError(code)

    def read(self, key: str, version: str = "") -> bytes:
        """Return one object."""
        self._need("read")
        return self._store.read(key, version)

    def delete(self, key: str, version: str = "") -> None:
        """Delete one object, or one version of it."""
        self._need("delete version" if version else "delete")
        self._store.delete(key, version)


class World:
    """A fake project, cluster, DNS zone and set of tofu states that keep one list of events."""

    def __init__(self) -> None:
        """Start with the dev cluster and its network, and nothing of the test."""
        self.events: list[str] = []
        self.calls: list[object] = []
        self.failures: dict[str, int] = {}
        self.tofu: dict[str, tuple[list[object], dict[str, str]]] = {}
        self.tofu_shown = ""
        self.clusters = {"dev": dict(DEV_CLUSTER)}
        self.networks = [dict(DEV_NETWORK)]
        self.dev_networks: list[dict[str, object]] = [{"id": "pn-d", "name": "dev", "vlanId": 30}]
        self.region: dict[str, list[dict[str, object]]] = {
            name: [] for name in ("instance", "volume", "loadbalancer", "gateway", "network")
        }
        self.buckets: list[str] = ["lake-of-others"]
        self.records: dict[int, dict[str, object]] = {}
        self.pvs = ["v1", "v2"]
        self.project_id = "project-1"
        self.stderr: dict[str, str] = {}
        self.service = False
        self.vlan = 20
        self.reachable = True
        self.lb_leaves = True
        self.bucket_status = 403
        self.emptied: list[str] = []
        self.logins: list[str] = []
        self.slept = 0.0
        self.named = ""
        self.releases: list[dict[str, object]] = []
        self.stores = {name: LoggedStore(name, self.events) for name in ("rt-lake", "rt-backup")}
        self.data_path = "s3://rt-lake/restore-test/"
        self.secrets: dict[str, dict[str, str]] = {}
        self.instigators = [
            {"kind": kind, "location": "hr", "name": name, "id": f"id-{name}", "status": status}
            for kind, name, status in (
                ("schedule", "chain_schedule", "RUNNING"),
                ("sensor", "run_success_sensor", "RUNNING"),
                ("sensor", "optional_sensor", "STOPPED"),
            )
        ]
        self.stuck = ""
        self.active: list[int] = []
        self.runs = ["run-1"]
        self.tables = {name: {"rows": 3, "checksum": "a"} for name in TABLES}
        self.sql_errors: dict[str, str] = {}
        self.on_stand: Callable[[], object] = lambda: None
        self.cron_suspended = False
        self.nightly = 0
        self.lost_answers: list[str] = []
        self.on_active: Callable[[], object] = lambda: None
        self._prepare_offsite()
        self._prepare_restore()

    def _prepare_offsite(self) -> None:
        """Set what the CronJob of the off-site backup reads and leaves; without `offsite` it is not installed."""
        self.offsite = False
        self.offsite_jobs: list[tuple[str, datetime, str]] = []
        self.offsite_result = "Complete"
        self.offsite_manifest = True
        self.chart_values = (CHART / "values.yaml").read_text(encoding="utf-8")
        self.dump_body = DUMP_BODY
        self.offsite_copy: Callable[[dict[str, bytes]], dict[str, bytes]] = dict
        self.on_dump: Callable[[], object] = lambda: None
        self.nightly_rights: set[str] = set()

    def _prepare_restore(self) -> None:
        """Set what only a restore and its check read."""
        self.new_platform = ("c1", PLATFORM_OUTPUTS)
        self.lost = False
        self.databases: set[str] = set()
        self.loaded_databases = set(DATABASES)
        self.load_errors = ALLOWED_LOAD_ERRORS
        self.load_reaches_end = True
        self.update_works = True
        self.old_runs = {"run-1": "SUCCESS"}
        self.pods = [pod_item("srdp-traefik-1"), pod_item("db-postgresql-primary-0")]
        self.logs = "log line"
        self.workloads: list[dict[str, object]] = []
        self.chain_writes = True
        self.on_accounts: Callable[[], object] = lambda: None

    def now(self) -> datetime:
        """Return a clock that moves with each sleep."""
        return datetime(2026, 12, 24, 10, 0, tzinfo=UTC) + timedelta(seconds=self.slept)

    def fill(self) -> None:
        """Put objects in the data bucket and the Secrets of an installed platform in the cluster."""
        for key, body in (("bronze/a.parquet", b"a1"), ("gold/b.parquet", b"b22")):
            self.stores["rt-lake"].objects[f"restore-test/{key}"] = body
        keys = {
            "srdp-zitadel": ("masterkey",),
            "srdp-postgres": ("password", "replication-password"),
            "srdp-oauth2-proxy": ("client-id",),
            "srdp-ducklake-s3-writer": ("secret",),
            "iam-admin": ("key",),
            "iam-admin-pat": ("pat",),
            "login-client": ("pat",),
        }
        self.secrets = {
            name: {key: base64.b64encode(f"{key}-value".encode()).decode() for key in names}
            for name, names in keys.items()
        }

    def lose_everything(self) -> None:
        """Leave only what survives a real loss, and let the next apply make a cluster and a bucket with new names."""
        self.lost = True
        self.secrets = {}
        self.databases = set()
        self.stores["rt-lake"].objects.clear()
        self.stores["rt-lake-2"] = LoggedStore("rt-lake-2", self.events)
        self.new_platform = ("c2", NEW_PLATFORM_OUTPUTS)

    def load_dump(self, script: str) -> str:
        """Load a dump and return the last line when the script asks for it.

        The load needs the CronJob to be off and no Job of it to run.
        """
        assert self.cron_suspended
        assert not self.nightly
        self.databases = set(self.loaded_databases)
        return "restore-test-loaded\n" if self.load_reaches_end and "\\echo restore-test-loaded" in script else "\n"

    def running(self) -> list[str]:
        """Return the names of the schedules and sensors that are on."""
        return [item["name"] for item in self.instigators if item["status"] == "RUNNING"]

    def open_store(self, settings: object) -> LoggedStore | NightlyStore:
        """Return the objects of a bucket, with the rights of the key."""
        store = self.stores[settings.bucket]
        if settings.access_key_id == BUCKET_OUTPUTS["writer_access_key_id"]:
            assert settings.secret_access_key == BUCKET_OUTPUTS["writer_secret_access_key"]
            return NightlyStore(store, self.nightly_rights)
        return store

    def probe(self, command: str, items: str = "[]") -> str:
        """Answer probe_dagster.py."""
        if command == "run":
            if items not in self.old_runs:
                msg = "ProbeError: runOrError: RunNotFoundError"
                raise rt_shell.ShellError(msg)
            return f"{self.old_runs[items]}\n"
        if command == "active":
            self.on_active()
            return f"{self.active.pop(0) if self.active else 0}\n"
        status = {"stop": "STOPPED", "start": "RUNNING"}.get(command)
        names = {item["name"] for item in json.loads(items)} - ({self.stuck} if command == "stop" else set())
        if status:
            self.instigators = [
                item | {"status": status} if item["name"] in names else item for item in self.instigators
            ]
        return json.dumps(self.instigators) if command == "list" else ""

    def query(self, database: str, script: str, variables: dict[str, str]) -> str:
        """Answer psql."""
        if database in self.sql_errors:
            return ""
        if self.lost and database != "postgres" and database not in self.databases:
            msg = f'psql: error: FATAL:  database "{database}" does not exist'
            raise rt_shell.ShellError(msg)
        if database == "postgres":
            answers = {
                "SELECT 1;": "1\n",
                "SELECT datname FROM pg_database;": "".join(f"{name}\n" for name in ["postgres", *self.databases]),
                "SHOW server_version;": "18.6\n",
            }
            return answers[script] if script in answers else self.load_dump(script)
        if script.startswith("UPDATE"):
            assert script == rt_dump.UPDATE_DATA_PATH
            if self.update_works and self.data_path == variables["old"]:
                self.data_path = variables["new"]
            return ""
        if script == rt_compare.TABLES_SCRIPT:
            self.events.append(f"read tables {database}")
            return self.table_lines(database)
        rows = {
            "zitadel": ["user-1", "user-2"],
            "dagster": self.runs,
            "marquez": ["hr/chain", "hr/gold"],
            "ducklake": [self.data_path],
            "hr": ["t" if self.tables["hr.public.contract"]["checksum"] == "b" else "f"],
        }
        return "".join(f"{row}\n" for row in rows[database])

    def table_lines(self, database: str) -> str:
        """Return the row count and the checksum of each table of a database, as psql gives them."""
        lines = [
            json.dumps({"table": name.removeprefix(f"{database}."), "rows": table["rows"], "checksum": checksum})
            for name, table in self.tables.items()
            if name.startswith(f"{database}.")
            for checksum in [table["checksum"] if table["rows"] else None]
        ]
        return "".join(f"{line}\n" for line in lines)

    def seed_source(self) -> None:
        """Fill an empty HR source with the rows of T1, like the Job hr-source-seed."""
        if not self.tables.get("hr.public.contract", {"rows": 0})["rows"]:
            self.tables["hr.public.contract"] = {"rows": 3, "checksum": "a"}

    def run_offsite(self, created: datetime) -> None:
        """Run the Job of the off-site CronJob; without data files it fails and writes no folder."""
        name = f"srdp-offsite-backup-{len(self.offsite_jobs) + 1}"
        source = self.stores[self.new_platform[1]["ducklake_bucket"]]
        result = self.offsite_result if source.objects else "Failed"
        self.offsite_jobs.append((name, created, result))
        if result == "Complete":
            self.write_folder(created, source)
            self.on_dump()

    def write_folder(self, started: datetime, source: LoggedStore) -> str:
        """Write one backup folder with the key of the nightly Job, the manifest last, and return its prefix.

        `offsite_copy` gives the data files that the Job copies, and the manifest describes that copy.
        """
        stamp = f"{started:%Y%m%dT%H%M%SZ}"
        folder, dump = f"{stamp}-{len(self.offsite_jobs):08x}/", f"pg_dumpall-{stamp}.pgdump"
        digest = hashlib.sha256(self.dump_body).hexdigest()
        prefix = "restore-test/"
        found = {key.removeprefix(prefix): body for key, body in source.objects.items() if key.startswith(prefix)}
        lake = self.offsite_copy(found)
        manifest = Manifest(
            started_at=started,
            finished_at=started,
            data_path=self.data_path,
            dump_name=dump,
            dump_sha256=digest,
            lake_objects=len(lake),
            lake_bytes=sum(map(len, lake.values())),
        )
        files = {f"dump/{dump}": self.dump_body, f"dump/{dump}.sha256": f"{digest}  {dump}\n".encode()}
        files |= {f"lake/{key}": body for key, body in lake.items()}
        if self.offsite_manifest:
            files["manifest.json"] = manifest.model_dump_json().encode()
        for key, body in files.items():
            self.stores["rt-backup"].write(f"{folder}{key}", body)
        return folder

    def fails(self, event: str) -> bool:
        """Record an event and tell whether it has to fail this time."""
        self.events.append(event)
        left = self.failures.get(event, 0)
        self.failures[event] = left - 1
        return left > 0

    def index(self, text: str) -> int:
        """Return the position of the first event that holds a text."""
        return next(number for number, event in enumerate(self.events) if text in event)

    def count(self, text: str) -> int:
        """Return how many events hold a text."""
        return sum(text in event for event in self.events)

    def add_cluster(self, cluster_id: str = "") -> None:
        """Put a cluster with a node, a gateway and a network in the project."""
        cluster_id = cluster_id or self.new_platform[0]
        name = f"k8s-cluster-{cluster_id}"
        self.clusters[cluster_id] = {"id": cluster_id, "name": "platform", "region": "GRA11", "status": "READY"}
        self.region["instance"] = [{"id": "node", "name": "node", "region": "GRA11"}]
        self.region["volume"] = [volume(item) for item in self.pvs]
        self.tofu["platform"] = ([cluster_resource(cluster_id), BUCKET_RESOURCE], self.new_platform[1])
        self.region["gateway"] = [{"id": f"gw-{cluster_id}", "name": name}]
        self.region["network"] = [private(f"net-{cluster_id}", name)]
        self.networks.append({"id": f"pn-{cluster_id}", "name": name, "vlanId": self.vlan})

    def add_half_cluster(self, cluster_id: str = "") -> None:
        """Put a cluster that never became READY in the project; the tofu state holds only the data bucket."""
        cluster_id = cluster_id or self.new_platform[0]
        self.add_cluster(cluster_id)
        self.clusters[cluster_id]["status"] = "INSTALLING"
        self.region |= {"instance": [], "volume": []}
        self.tofu["platform"] = ([BUCKET_RESOURCE], PLATFORM_OUTPUTS)

    def add_service(self) -> None:
        """Put the Traefik Service and its load balancer in the project."""
        self.service = True
        self.region["loadbalancer"] = [balancer("lb-1", "10.0.0.5", LB_IP)]

    def drop_cluster(self) -> None:
        """Remove what goes with a cluster: its nodes, not its volumes, gateway or network."""
        for cluster_id in [item for item in self.clusters if item != "dev"]:
            del self.clusters[cluster_id]
        self.region["instance"] = []
        self.service = False
        self.offsite = False
        self.offsite_jobs.clear()

    def sleep(self, seconds: float) -> None:
        """Count the seconds; a deleted cluster and a load balancer without its Service leave meanwhile.

        The off-site CronJob runs at each quarter of an hour that passes.
        """
        self.events.append(f"sleep {seconds:g}")
        quarter, start = int(self.slept // 900), self.now() - timedelta(seconds=self.slept)
        self.slept += seconds
        while self.offsite and (quarter := quarter + 1) * 900 <= self.slept:
            self.run_offsite(start + timedelta(seconds=quarter * 900))
        self.clusters = {key: value for key, value in self.clusters.items() if value["status"] != "DELETING"}
        if not self.service and self.lb_leaves:
            self.region["loadbalancer"] = []

    def connect(self, client_id: SecretStr, _secret: SecretStr) -> "World":
        """Log in; the client of the test works only while tofu holds it."""
        name = client_id.get_secret_value()
        self.logins.append(name)
        if name == "rt-id-1" and "access" not in self.tofu:
            msg = "login: status 400"
            raise rt_ovh.OvhError(msg, 400)
        return self

    def empty(self, settings: object) -> int:
        """Empty a bucket without versions."""
        self.events.append(f"empty {settings.bucket}")
        self.emptied.append(settings.bucket)
        objects = self.stores[settings.bucket].objects
        count = len(objects)
        objects.clear()
        return count

    def empty_versions(self, settings: object) -> int:
        """Empty a bucket with versions."""
        self.events.append(f"empty versions of {settings.bucket}")
        self.emptied.append(settings.bucket)
        store = self.stores[settings.bucket]
        count = len(store.versions)
        store.objects.clear()
        store.versions.clear()
        return count

    def status(self, url: str) -> int:
        """Answer an anonymous GET."""
        return self.bucket_status if "rt-backup" in url else 200

    def call(self, method: str, path: str, body: object = None) -> object:
        """Answer an API call from the current state."""
        if method == "GET":
            return self._get(path)
        if self.fails(f"{method} {path}"):
            msg = f"{method} refused"
            raise rt_ovh.OvhError(msg, 409)
        if path.startswith(ZONE):
            self._change_record(method, path, body)
            return None
        if path.startswith(f"{DEMO_CLOUD}/kube/"):
            self.clusters[path.rsplit("/", 1)[1]]["status"] = "DELETING"
            return None
        for items in self.region.values():
            items[:] = [item for item in items if item["id"] != path.rsplit("/", 1)[1]]
        gone = path.rsplit("/", 1)[1].replace("net-", "pn-")
        self.networks = [item for item in self.networks if item["id"] != gone]
        return None

    def _change_record(self, method: str, path: str, body: object) -> None:
        """Create or delete a DNS record."""
        if method == "POST" and path.endswith("/record"):
            number = len(self.records) + 1
            self.records[number] = {"id": number, **body}
        elif method == "DELETE":
            del self.records[int(path.rsplit("/", 1)[1])]

    def _get(self, path: str) -> object:
        """Answer a GET."""
        if path.startswith(f"{ZONE}/record"):
            name = path.removeprefix(f"{ZONE}/record")
            return self.records[int(name[1:])] if name else list(self.records)
        if path.endswith(("/interface", "/subnet")):
            return []
        answers = {
            f"{DEMO_CLOUD}/kube": list(self.clusters),
            f"{DEMO_CLOUD}/network/private": self.networks,
            "/v1/cloud/project/dev-project-1/network/private": self.dev_networks,
            f"{DEMO_CLOUD}/user": [{"id": 1}],
            f"/v2/publicCloud/project/{DEMO}/storage/object/bucket": [
                {"targetSpec": {"name": name}} for name in self.buckets
            ],
            f"{DEMO_CLOUD}/quota": [quota_row(usedInstances=len(self.region["instance"]))],
            f"{DEMO_CLOUD}/instance": self.region["instance"],
            f"{DEMO_CLOUD}/volume": self.region["volume"],
            DEMO_LB: self.region["loadbalancer"],
            f"{DEMO_REGION}/floatingip": [],
            f"{DEMO_REGION}/gateway": self.region["gateway"],
            f"{DEMO_REGION}/network": self.region["network"],
        }
        answers |= {f"{DEMO_CLOUD}/kube/{key}": value for key, value in self.clusters.items()}
        if path.startswith(f"{DEMO_CLOUD}/kube/") and path not in answers:
            msg = "no such cluster"
            raise rt_ovh.OvhError(msg, 404)
        return answers[path]


class FakeShell(rt_shell.Shell):
    """Answer tofu, kubectl and the other programs from a world, and record every call."""

    def __init__(self, log_path: Path, world: World) -> None:
        """Keep the world."""
        super().__init__(log_path)
        self._world = world

    def run_split(self, call: "rt_shell.Call") -> tuple[str, str]:
        """Return the answer of one command."""
        self._world.calls.append(call)
        name = call.argv[0]
        answer = {"tofu": self._tofu, "kubectl": self._kubectl}.get(name, self._other)(call)
        text = " ".join(call.argv)
        for lost in [part for part in self._world.lost_answers if part in text]:
            self._world.lost_answers.remove(lost)
            msg = "Unable to connect to the server: EOF"
            raise rt_shell.ShellError(msg)
        if "psql" not in call.argv:
            return answer, next((shown for part, shown in self._world.stderr.items() if part in text), "")
        if DUMP_BODY in call.stdin:
            return answer, self._world.load_errors
        return answer, self._world.sql_errors.get(call.argv[call.argv.index("psql") + 1], "")

    def _event(self, event: str) -> None:
        if self._world.fails(event):
            named = f"\nError: timeout while waiting kube {self._world.named} to be READY" if self._world.named else ""
            raise rt_shell.ShellError(event + named)

    def _tofu(self, call: "rt_shell.Call") -> str:
        step = call.argv[2]
        root = TOFU_ROOTS[Path(call.argv[1]).name]
        if step == "apply":
            self._tofu_apply(root)
        self._event(f"tofu {root} {step}")
        if step == "destroy":
            self._tofu_destroy(root, call.argv)
        return self._tofu_show(root) if step == "show" else ""

    def _tofu_apply(self, root: str) -> None:
        """Create the resources of a root; an apply that then fails keeps the cluster out of the tofu state."""
        world = self._world
        if root == "platform":
            if root not in world.tofu:
                fails = world.failures.get("tofu platform apply", 0) > 0
                (world.add_half_cluster if fails else world.add_cluster)()
            return
        if root == "bucket":
            world.tofu[root] = ([BUCKET_RESOURCE], BUCKET_OUTPUTS)
            world.buckets = [name for name in world.buckets if name != "rt-backup"] + ["rt-backup"]
        else:
            world.tofu[root] = ([tofu_resource("ovh_me_api_oauth2_client.x", id="o")], ACCESS_OUTPUTS)
        path = next(arg for arg in self._init_args(root) if "path=" in arg).split("path=")[1]
        Path(path).write_text("{}")

    def _tofu_destroy(self, root: str, argv: tuple[str, ...]) -> None:
        """Remove the resources of a root; with a target the data bucket stays."""
        world = self._world
        resources, outputs = world.tofu.pop(root, ([], {}))
        if root == "platform":
            # tofu only destroys what its state holds.
            if any(item["type"] == "ovh_cloud_project_kube" for item in resources):
                world.drop_cluster()
            if any(arg.startswith("-target=") for arg in argv):
                world.tofu[root] = ([BUCKET_RESOURCE], outputs)
        if root == "bucket":
            world.buckets.remove("rt-backup")

    def _tofu_show(self, root: str) -> str:
        """Return the state of a root like `tofu show -json`."""
        if self._world.tofu_shown:
            return self._world.tofu_shown
        resources, outputs = self._world.tofu.get(root, ([], {}))
        if not resources:
            return '{"format_version":"1.0"}'
        shown = {key: {"sensitive": "key" in key or "secret" in key, "value": value} for key, value in outputs.items()}
        module = {"resources": resources}
        root_module = {"child_modules": [{"address": "module.backup_bucket", **module}]} if root == "bucket" else module
        return json.dumps({"values": {"outputs": shown, "root_module": root_module}})

    def _init_args(self, root: str) -> tuple[str, ...]:
        """Return the arguments of the last init of a root."""
        inits = [c.argv for c in self._world.calls if c.argv[0] == "tofu" and c.argv[2] == "init"]
        return [argv for argv in inits if TOFU_ROOTS[Path(argv[1]).name] == root][-1]

    def _kubectl(self, call: "rt_shell.Call") -> str:
        text = " ".join(call.argv)
        self._event(text)
        if not self._world.reachable:
            raise rt_shell.ShellError(text)
        return self._exec(call) if "exec" in call.argv else self._objects(call, text)

    def _objects(self, call: "rt_shell.Call", text: str) -> str:
        """Answer a command on the objects of the cluster."""
        world = self._world
        if "delete svc srdp-traefik" in text:
            world.service = False
        if "get svc srdp-traefik" in text:
            return json.dumps({"status": {"loadBalancer": {"ingress": [{"ip": LB_IP}]}}}) if world.service else ""
        if (answer := self._installed(call, text)) is not None:
            return answer
        if " jobs " in text or " cronjob " in text:
            return self._cronjobs(text)
        if "get secret" in text:
            return self._secret(call.argv)
        if "get deployment" in text:
            return "deployment.apps/api\ndeployment.apps/hub\n"
        return ""

    def _installed(self, call: "rt_shell.Call", text: str) -> str | None:
        """Answer a command that mostly a restore or its check gives, or return None."""
        world = self._world
        volumes = [{"spec": {"csi": {"volumeHandle": item}}} for item in world.pvs]
        if world.lost and "apply --server-side" in text and text.endswith("-f -"):
            for item in yaml.safe_load_all(call.stdin):
                if item["kind"] == "Secret":
                    world.events.append(f"secret {item['metadata']['name']}")
                    world.secrets[item["metadata"]["name"]] = item["data"]
            return ""
        answers = {
            " get configmap srdp-oeapi ": world.project_id,
            " get pv ": json.dumps({"items": [*volumes, {"spec": {}}]}),
            " get pods ": json.dumps({"items": world.pods}),
            " get events ": json.dumps({"items": [{"reason": "FailedMount", "message": 'secret "x" not found'}]}),
            " logs ": world.logs,
            " get deployment,statefulset,": json.dumps({"items": world.workloads}),
            " get deployment srdp-zitadel ": "ghcr.io/zitadel/zitadel:v4.11.1@sha256:1",
            " version ": json.dumps({"serverVersion": {"gitVersion": "v1.35.1"}}),
        }
        return next((answer for part, answer in answers.items() if part in text), None)

    def _secret(self, argv: tuple[str, ...]) -> str:
        """Return a Secret, or the names that exist; before `fill`, every Secret holds the admin token."""
        secrets = self._world.secrets
        if argv[-2:] == ("-o", "name"):
            return "".join(f"secret/{name}\n" for name in argv if name in secrets)
        name = argv[argv.index("secret") + 1]
        data = secrets.get(name) if secrets or self._world.lost else {"pat": base64.b64encode(b"admin-pat-1").decode()}
        return json.dumps({"metadata": {"name": name}, "type": "Opaque", "data": data}) if data else ""

    def _cronjobs(self, text: str) -> str:
        """Answer a command on the CronJob of the subchart, on the off-site one or on the Jobs."""
        world = self._world
        if "srdp-offsite-backup" in text and not world.offsite:
            msg = 'Error from server (NotFound): cronjobs.batch "srdp-offsite-backup" not found'
            raise rt_shell.ShellError(msg)
        if "get jobs" in text:
            return self._jobs()
        if "patch cronjob" in text:
            world.cron_suspended = json.loads(text.rsplit(" -p ", 1)[1])["spec"]["suspend"]
            return ""
        assert "get cronjob" in text
        return str(world.cron_suspended).lower()

    def _jobs(self) -> str:
        """Return the Jobs of the off-site CronJob, and Jobs of others.

        These are a finished nightly Job, a running one while `nightly` is not 0, and a running and a new failed Job.
        """
        world = self._world
        done = {"conditions": [{"type": "Complete", "status": "True"}]}
        failed = {"conditions": [{"type": "Failed", "status": "True"}]}
        created = "2026-12-24T02:00:00Z"
        now = f"{world.now():%Y-%m-%dT%H:%M:%SZ}"
        jobs = [
            ("db-postgresql-primary-pgdumpall", "nightly-1", created, done),
            ("other", "other-1", created, {"active": 1}),
            ("other", "other-2", now, failed),
        ]
        if world.nightly:
            world.nightly -= 1
            # A new Job has no status yet.
            jobs.append(("db-postgresql-primary-pgdumpall", "nightly-2", created, {}))
        for name, moment, result in world.offsite_jobs:
            ended = result and world.now() > moment
            status = {"conditions": [{"type": result, "status": "True"}]} if ended else {}
            jobs.append(("srdp-offsite-backup", name, f"{moment:%Y-%m-%dT%H:%M:%SZ}", status))
        items = [
            {
                "metadata": {
                    "name": name,
                    "creationTimestamp": moment,
                    "ownerReferences": [{"kind": "CronJob", "name": owner}],
                },
                "status": status,
            }
            for owner, name, moment, status in jobs
        ]
        return json.dumps({"items": [*items, {"metadata": {"name": "free", "creationTimestamp": created}}]})

    def _exec(self, call: "rt_shell.Call") -> str:
        """Answer a program in a pod."""
        world, command = self._world, call.argv[call.argv.index("--") + 1 :]
        if command[:2] == ("python", "-") and len(command) == 2:
            assert call.stdin == (REPO_ROOT / "spikes/restore-test/probe_stand.py").read_bytes()
            world.events.append("probe_stand")
            world.on_stand()
            return json.dumps({"tables": world.tables}) + "\n"
        if command[:2] == ("python", "-"):
            assert call.stdin == (REPO_ROOT / "spikes/restore-test/probe_dagster.py").read_bytes()
            return world.probe(*command[2:])
        if command == ("python", "-m", "seed", "mutate-fte"):
            if world.tables["hr.public.contract"]["checksum"] == "b":
                msg = "contract 100042-1 must have fte 0.6, found (Decimal('1.0000'),)"
                raise rt_shell.ShellError(msg)
            world.tables["hr.public.contract"] = {"rows": 3, "checksum": "b"}
            return ""
        if "psql" in command:
            rest = command[command.index("psql") + 1 :]
            variables = dict(arg.split("=", 1) for arg in rest[2::2])
            return world.query(rest[0], call.stdin.decode(errors="replace"), variables)
        if command[:2] == ("python", "-c"):
            return {"dagster": "1.13.20", "duckdb": "2.0.0", "dlt": "1.33.0"}[command[-1]] + "\n"
        msg = f"unexpected program in a pod: {command}"
        raise AssertionError(msg)

    def _recipe(self, argv: tuple[str, ...]) -> None:
        """Run a recipe of the Justfile."""
        world = self._world
        if "prod-demo-accounts" in argv:
            if world.lost and "iam-admin-pat" not in world.secrets:
                msg = "Secret iam-admin-pat not found, is Zitadel deployed?"
                raise rt_shell.ShellError(msg)
            world.on_accounts()
        if argv[-1] == "prod-hr-chain":
            if world.lost and world.chain_writes:
                world.stores["rt-lake-2"].objects[f"restore-test/gold/new-{len(world.runs)}.parquet"] = b"new"
            world.runs.append(f"run-{len(world.runs) + 1}")
            if world.tables["hr.public.contract"]["checksum"] == "b":
                world.tables["lake.gold.contract"] = {"rows": 4, "checksum": "b"}

    def _other(self, call: "rt_shell.Call") -> str:
        text = shlex.join(call.argv)
        self._event(text)
        if text.startswith("helm show values"):
            return self._world.chart_values
        if text.startswith("helm pull"):
            chart = Path(call.argv[call.argv.index("--untardir") + 1]) / "srdp-chart"
            chart.mkdir(parents=True)
            shutil.copy(CHART / "values-prod.example.yaml", chart)
        if text.startswith("helm upgrade"):
            values = yaml.safe_load(Path(call.argv[call.argv.index("-f") + 1]).read_text())
            offsite = values["offsiteBackup"]
            assert offsite["s3"]["bucket"] == "rt-backup"
            self._world.offsite = offsite["enabled"] and "offsiteBackup.enabled=false" not in call.argv
            if not self._world.service:
                self._world.add_service()
        if text.startswith("helm upgrade") and "values-platform.yaml" in text and self._world.lost:
            self._world.seed_source()
        if text.startswith("helm list"):
            return json.dumps([item for item in self._world.releases[-1:] if item["status"].startswith("pending")])
        if text.startswith("helm history"):
            return json.dumps(self._world.releases)
        if text.startswith("helm uninstall"):
            self._world.service = False
            self._world.releases.clear()
        self._recipe(call.argv)
        if text.startswith("dig"):
            return "ns1.example.test.\n" if " NS" in text else f"{LB_IP}\n"
        return ""


@pytest.fixture
def world() -> World:
    """Return a project with only the resources of dev."""
    return World()


@pytest.fixture
def ctx(tmp_path: Path, world: World) -> "rt_cluster.Context":
    """Return a context on the fake world, without a client of the test."""
    config = tmp_path / "platform"
    config.mkdir()
    write_settings(config)
    state_dir = config / "restore-test"
    context = rt_cluster.Context(
        settings=rt_shell.load_settings(config),
        shell=FakeShell(tmp_path / "x.log", world),
        store=rt_state.StateStore(state_dir / "state.json"),
        state_dir=state_dir,
        repo_root=REPO_ROOT,
        effects=rt_cluster.Effects(
            connect=world.connect,
            status=world.status,
            empty=world.empty,
            empty_versions=world.empty_versions,
            open_store=world.open_store,
            sleep=world.sleep,
            now=world.now,
            which=lambda name: f"/bin/{name}",
        ),
    )
    rt_cluster.hide_known(context)
    return context


@pytest.fixture
def built(ctx: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after `up` stopped at the network check, with cluster c1."""
    rt_phases.up(ctx, "0.1.0-rc.8", "network")
    world.events.clear()
    world.calls.clear()
    return ctx.model_copy(update={"settings": rt_shell.load_settings(ctx.settings.config_dir)})


def test_up_reaches_phase_up(ctx: "rt_cluster.Context", world: World) -> None:
    """A full `up` runs its steps in the order of the plan."""
    rt_phases.up(ctx, "0.1.0-rc.8", "")
    order = [
        "tofu access apply",
        "tofu bucket apply",
        "tofu platform apply",
        "local_secrets.py kind srdp",
        "helm pull",
        "helm upgrade --install srdp",
        f"POST {ZONE}/record",
        "@ns1.example.test.",
        "zitadel.enabled=true",
        "local_secrets.py oidc-kind srdp",
        "values-platform.yaml",
        "prod-demo-accounts",
        "rollout status",
        "rt_login.py ensure",
        "prod-hr-chain",
        "prod-oeapi-check",
        "rt_login.py login",
    ]
    positions = [world.index(text) for text in order]
    assert positions == sorted(positions)
    assert world.count("oidc-kind") == 2
    state = ctx.store.load()
    assert (state.phase, state.run_id, state.version) == ("up", RUN_ID, "0.1.0-rc.8")
    assert (state.cluster_ids, state.lb_ips, state.volume_ids) == (("c1",), (LB_IP,), ("v1", "v2"))


def test_up_keeps_secrets_out_of_argv(ctx: "rt_cluster.Context", world: World) -> None:
    """No secret and no project ID is an argument of a program."""
    rt_phases.up(ctx, "0.1.0-rc.8", "")
    text = "\n".join(shlex.join(call.argv) for call in world.calls)
    keys = ("writer-secret-1", "reader-secret-1", "backup-secret-1", "nightly-id-1", "backup-secret-2")
    hidden = (*VALUES_IN_FILES, "rt-secret-1", *keys, "admin-pat-1")
    assert not [value for value in hidden if value in text]
    files = [path for path in ctx.settings.config_dir.rglob("*") if path.is_file()]
    written = [path for path in files if path.name not in SETTINGS_FILES and path.suffix != ".tfstate"]
    assert {path.name for path in written} >= {"kubeconfig.yaml", "before.json", "ovhcloud-restore-test.secrets"}
    assert {path.stat().st_mode & 0o777 for path in written if "chart-" not in str(path)} == {0o600}


def test_up_resumes_with_own_cluster(built: "rt_cluster.Context", world: World) -> None:
    """A second `up` keeps the run ID and does not refuse its own cluster in the region."""
    rt_phases.up(built, "0.1.0-rc.8", "")
    state = built.store.load()
    assert (state.phase, state.run_id, state.cluster_ids) == ("up", RUN_ID, ("c1",))


@pytest.mark.parametrize("version", ["--set", "0.1.0; id", "latest", ""])
def test_up_refuses_odd_version(ctx: "rt_cluster.Context", world: World, version: str) -> None:
    with pytest.raises(rt_cluster.StepError, match="version"):
        rt_phases.up(ctx, version, "")
    assert world.events == []


@pytest.mark.parametrize("number", range(1, 8))
def test_up_refuses_old_modules(built: "rt_cluster.Context", world: World, number: int) -> None:
    """A release from before #467 stops `up` at once, and `down` still removes an existing run."""
    before = built.store.load()
    with pytest.raises(rt_cluster.StepError, match=r"#467.*newer"):
        rt_phases.up(built, f"0.1.0-rc.{number}", "")
    assert world.events == []
    assert built.store.load() == before
    rt_phases.down(built)
    assert list(world.clusters) == ["dev"]


@pytest.mark.parametrize("version", ["0.1.0-rc.10", "0.1.0-rc.70", "0.1.0", "0.2.0-rc.1"])
def test_up_accepts_later_version(ctx: "rt_cluster.Context", version: str) -> None:
    rt_phases.up(ctx, version, "network")
    assert ctx.store.load().version == version


def test_up_refuses_unpublished_chart(ctx: "rt_cluster.Context", world: World) -> None:
    """A version that the registry does not have stops `up` before the client, and is not saved."""
    ref = rt_values.chart_ref((REPO_ROOT / "srdp.toml").read_text(encoding="utf-8"))
    show = f"helm show values {ref} --version 0.1.0-rc.99"
    world.failures[show] = 1
    with pytest.raises(rt_shell.ShellError, match="helm show values"):
        rt_phases.up(ctx, "0.1.0-rc.99", "")
    assert world.events == [show]
    assert ctx.store.load() == rt_state.RunState()


def test_up_refuses_chart_without_backup(ctx: "rt_cluster.Context", world: World) -> None:
    """A chart from before #422 stops `up` before the client and the cluster, and is not saved."""
    values = yaml.safe_load(world.chart_values)
    del values["offsiteBackup"]
    world.chart_values = yaml.safe_dump(values)
    with pytest.raises(rt_cluster.StepError, match=r"chart 0\.1\.0-rc\.8 has no offsiteBackup.*#422"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert [event for event in world.events if not event.startswith("helm show values")] == []
    assert ctx.store.load() == rt_state.RunState()


def test_up_names_missing_program(ctx: "rt_cluster.Context", world: World) -> None:
    effects = ctx.effects.model_copy(update={"which": lambda name: None if name == "dig" else name})
    with pytest.raises(rt_cluster.StepError, match="dig"):
        rt_phases.up(ctx.model_copy(update={"effects": effects}), "0.1.0-rc.8", "")
    assert world.events == []


def test_up_refuses_busy_region(ctx: "rt_cluster.Context", world: World) -> None:
    """One instance in GRA11 stops `up` before any paid resource, and `down` then removes the client."""
    world.region["instance"] = [{"id": "i", "name": "other", "region": "GRA11"}]
    with pytest.raises(rt_ovh.OvhError, match="GRA11"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == world.count("tofu bucket apply") == 0
    rt_phases.down(ctx)
    assert "access" not in world.tofu
    assert not ctx.state_dir.exists()


def test_up_refuses_stage_records(ctx: "rt_cluster.Context", world: World) -> None:
    """A record of stage stops `up` before any paid resource."""
    world.records[1] = {"id": 1, "fieldType": "A", "subDomain": "auth", "target": "203.0.113.9"}
    with pytest.raises(rt_ovh.OvhError, match="A auth"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == world.count("tofu bucket apply") == 0


def test_up_refuses_leftover_state(ctx: "rt_cluster.Context", world: World) -> None:
    """Resources in the tofu state without before.json come from another run, and `down` removes them."""
    world.add_cluster("old")
    with pytest.raises(rt_cluster.StepError, match="restore-test-down"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == 0
    rt_phases.down(ctx)
    assert list(world.clusters) == ["dev"]


def test_up_refuses_unknown_cluster(built: "rt_cluster.Context", world: World) -> None:
    """A new cluster that the tofu state does not hold stops a resumed `up`."""
    world.tofu.pop("platform")
    world.region = {name: [] for name in world.region}
    with pytest.raises(rt_ovh.OvhError, match="cluster c1"):
        rt_phases.up(built, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == 0


@pytest.mark.parametrize(("status", "slept"), [(200, False), (0, True)])
def test_public_bucket_stops_up(ctx: "rt_cluster.Context", world: World, status: int, *, slept: bool) -> None:
    """An anonymous 200 stops at once, and an answer that proves nothing stops after a wait."""
    world.bucket_status = status
    with pytest.raises(rt_cluster.StepError, match="backup bucket"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == 0
    assert (world.slept > 0) == slept


@pytest.mark.parametrize("vlan", [10, 30], ids=["dev-in-demo", "dev-project"])
def test_dev_vlan_stops_up(ctx: "rt_cluster.Context", world: World, vlan: int) -> None:
    """A VLAN of dev removes the Service, the gateway and the network, and no layer follows."""
    world.vlan = vlan
    with pytest.raises(rt_ovh.OvhError, match=f"VLAN {vlan}"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    order = [
        world.index("delete svc srdp-traefik"),
        world.index(f"DELETE {DEMO_REGION}/gateway/gw-c1"),
        world.index(f"DELETE {DEMO_REGION}/network/net-c1"),
    ]
    assert order == sorted(order)
    assert not [event for event in world.events[order[0] :] if event.startswith("helm")]
    assert world.networks == [DEV_NETWORK]
    assert ctx.store.load().phase == "up_started"


def test_unchecked_vlan_disconnects(ctx: "rt_cluster.Context", world: World) -> None:
    """A network whose VLAN stays unknown is removed like one with a VLAN of dev."""
    world.vlan = None
    with pytest.raises(rt_ovh.OvhError, match="cannot check the VLAN"):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert world.networks == [DEV_NETWORK]


def test_reused_lb_ip_is_returned(built: "rt_cluster.Context", world: World) -> None:
    """The address of the Service is returned, also when the state knew it before a newer one."""
    built.store.save(built.store.load().model_copy(update={"lb_ips": (LB_IP, "203.0.113.7")}))
    assert rt_cluster.guard_network(built) == LB_IP


def test_lb_ip_never_comes(ctx: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a load balancer address the wait ends with an error."""
    monkeypatch.setattr(world, "add_service", lambda: None)
    with pytest.raises(rt_cluster.StepError, match="address"):
        rt_phases.up(ctx, "0.1.0-rc.8", "network")
    assert ctx.store.load().lb_ips == ()


@pytest.fixture
def half(ctx: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after an apply that failed while cluster c1 was not READY yet."""
    world.failures["tofu platform apply"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    world.events.clear()
    return ctx.model_copy(update={"settings": rt_shell.load_settings(ctx.settings.config_dir)})


def test_failed_apply_records_cluster(half: "rt_cluster.Context", world: World) -> None:
    """A failed apply leaves the ID of its cluster in the state file, although the tofu state lacks it."""
    assert [item["type"] for item in world.tofu["platform"][0]] == ["ovh_cloud_storage_object_bucket"]
    assert half.store.load().cluster_ids == ("c1",)


def test_failed_apply_with_own_state(built: "rt_cluster.Context", world: World) -> None:
    """A failure after the cluster was READY, such as of the node pool, needs no search in the project."""
    world.failures["tofu platform apply"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_cluster.build_cluster(built)
    assert (built.store.load().cluster_ids, built.store.load().creating) == (("c1",), False)


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "killed"])
def test_down_deletes_half_cluster(half: "rt_cluster.Context", world: World, *, recorded: bool) -> None:
    """A cluster outside the tofu state goes through the API before its gateway and network."""
    if not recorded:
        half.store.save(half.store.load().model_copy(update={"cluster_ids": ()}))
        world.tofu.pop("platform")
    rt_phases.down(half)
    assert list(world.clusters) == ["dev"]
    assert world.networks == [DEV_NETWORK]
    delete = world.index(f"DELETE {DEMO_CLOUD}/kube/c1")
    assert delete < world.index(f"DELETE {DEMO_REGION}/gateway/gw-c1")
    assert not half.state_dir.exists()


def test_half_cluster_delete_is_retried(half: "rt_cluster.Context", world: World) -> None:
    """A delete that is refused while the cluster installs is sent again, and then the code waits for the 404."""
    path = f"DELETE {DEMO_CLOUD}/kube/c1"
    world.failures[path] = 2
    rt_cluster.destroy_cluster(half)
    assert world.count(path) == 3
    assert list(world.clusters) == ["dev"]
    assert not half.store.load().creating


def test_stuck_half_cluster_fails_down(half: "rt_cluster.Context", world: World) -> None:
    """A cluster that cannot be deleted makes `down` fail, and the client stays."""
    world.failures[f"DELETE {DEMO_CLOUD}/kube/c1"] = 10_000
    with pytest.raises(rt_cluster.StepError, match="cluster c1"):
        rt_phases.down(half)
    assert world.count("tofu access destroy") == 0
    assert half.state_dir.exists()


def test_up_after_half_cluster_stops(half: "rt_cluster.Context", world: World) -> None:
    """A second `up` names the half cluster and the command to run, and changes nothing."""
    half.store.save(half.store.load().model_copy(update={"cluster_ids": ()}))
    with pytest.raises(rt_cluster.StepError, match=r"c1.*restore-test-down"):
        rt_phases.up(half, "0.1.0-rc.8", "")
    assert world.count("tofu platform apply") == world.count(f"DELETE {DEMO_CLOUD}") == 0
    assert half.store.load().cluster_ids == ("c1",)


@pytest.mark.parametrize(
    "change",
    [
        *({"name": name} for name in (*DEV_NAMES, "srdp-hhs", "platform-kafka-profile-spike")),
        {"region": "RBX-A"},
        None,
        "named",
    ],
    ids=["dev-old", "dev-new", "old-name", "spike", "region", "two", "provider-id"],
)
def test_unclear_half_cluster_is_refused(
    ctx: "rt_cluster.Context", world: World, change: dict[str, str] | str | None
) -> None:
    """Another name, another region, a second candidate or another ID from the provider: nothing is deleted."""
    world.failures["tofu platform apply"] = 1
    world.named = "c9" if change == "named" else ""
    add = world.add_half_cluster

    def other() -> None:
        add()
        if isinstance(change, dict):
            world.clusters["c1"] |= change
        if change is None:
            world.clusters["c2"] = world.clusters["c1"] | {"id": "c2"}

    world.add_half_cluster = other
    with pytest.raises(rt_shell.ShellError):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert "c1" not in ctx.store.load().cluster_ids
    for command in (lambda: rt_phases.up(ctx, "0.1.0-rc.8", ""), lambda: rt_phases.down(ctx)):
        with pytest.raises((rt_ovh.OvhError, rt_cluster.StepError), match=r"refuse.*c1") as error:
            command()
        assert change is not None or "c2" in str(error.value)
    assert world.count(f"DELETE {DEMO_CLOUD}/kube") == 0
    assert world.count("tofu platform destroy") == 0


@pytest.mark.parametrize("named", ["", "c2"], ids=["unnamed", "named"])
def test_refused_cluster_is_never_adopted(
    ctx: "rt_cluster.Context", world: World, named: str, caplog: pytest.LogCaptureFixture
) -> None:
    """When c1 of two refused clusters is gone, `down` only deletes c2 when the provider named it."""
    world.failures["tofu platform apply"] = 1
    world.named = named
    add = world.add_half_cluster

    def two() -> None:
        add()
        world.clusters["c2"] = world.clusters["c1"] | {"id": "c2"}

    world.add_half_cluster = two
    with pytest.raises(rt_shell.ShellError):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    # The operator deletes c1 with its gateway and network by hand.
    del world.clusters["c1"]
    world.region |= {"gateway": [], "network": []}
    world.networks = [dict(DEV_NETWORK)]
    if named:
        rt_phases.down(ctx)
        assert list(world.clusters) == ["dev"]
        return
    with pytest.raises(rt_cluster.StepError, match="cluster added: c2"):
        rt_phases.down(ctx)
    assert world.clusters["c2"]["status"] == "INSTALLING"
    assert world.count(f"DELETE {DEMO_CLOUD}/kube") == 0
    (warning,) = [text for text in caplog.messages if "Refused before" in text]
    assert "c2" in warning
    assert "by hand" in warning
    assert "costs money" in warning
    # The own resources in the tofu state still go.
    assert world.count("tofu platform destroy") == 1


def test_later_cluster_after_refusal_stays(half: "rt_cluster.Context", world: World) -> None:
    """After a refusal no other new cluster is adopted either, because no apply ran since."""
    changes = {"cluster_ids": (), "refused_ids": ("c8", "c9")}
    half.store.save(half.store.load().model_copy(update=changes))
    with pytest.raises(rt_cluster.StepError, match=r"refuse.*c1"):
        rt_phases.down(half)
    assert world.count(f"DELETE {DEMO_CLOUD}/kube") == 0


def test_recorded_cluster_goes_first(half: "rt_cluster.Context", world: World) -> None:
    """A second new cluster does not block the deletion of c1, and only the last check reports it."""
    world.clusters["c2"] = world.clusters["c1"] | {"id": "c2"}
    with pytest.raises(rt_cluster.StepError, match="cluster added: c2") as error:
        rt_phases.down(half)
    assert "refuse" not in str(error.value)
    assert list(world.clusters) == ["dev", "c2"]
    assert world.count(f"DELETE {DEMO_CLOUD}/kube/c2") == 0


def test_failed_apply_warns_about_costs(
    ctx: "rt_cluster.Context", world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """The log says that the cluster still costs money and which command removes it."""
    world.failures["tofu platform apply"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    warnings = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert [text for text in warnings if "c1" in text and "costs money" in text and "restore-test-down" in text]


def test_provider_names_the_cluster(ctx: "rt_cluster.Context", world: World) -> None:
    """The ID in the message of the provider fits the cluster in the project."""
    world.failures["tofu platform apply"] = 1
    world.named = "c1"
    with pytest.raises(rt_shell.ShellError):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert (ctx.store.load().cluster_ids, ctx.store.load().created_id) == (("c1",), "c1")


def test_later_cluster_is_never_adopted(built: "rt_cluster.Context", world: World) -> None:
    """After a good apply, a new cluster with the same name and region is of somebody else."""
    world.clusters["c2"] = {"id": "c2", "name": "platform", "region": "GRA11", "status": "READY"}
    world.tofu["platform"] = ([BUCKET_RESOURCE], PLATFORM_OUTPUTS)
    world.clusters.pop("c1")
    with pytest.raises(rt_cluster.StepError, match="cluster added: c2"):
        rt_phases.down(built)
    assert "c2" in world.clusters


@pytest.mark.parametrize("name", DEV_NAMES)
def test_down_keeps_dev(built: "rt_cluster.Context", world: World, name: str) -> None:
    """The cluster, network, gateway and state bucket of dev stay, also in the region of the test."""
    world.clusters["dev"] |= {"name": name, "region": "GRA11"}
    world.networks[0] |= {"name": name}
    world.region["gateway"].append({"id": "gw-dev", "name": name})
    world.region["network"].append(private("net-dev", name))
    world.buckets.append("platform-tfstate-1a2b3c4d")
    with pytest.raises(rt_cluster.StepError, match=f"gateway {name}, network {name}"):
        rt_phases.down(built)
    assert world.clusters["dev"]["status"] == "READY"
    assert [item["id"] for item in world.networks] == ["pn-dev"]
    assert [item["id"] for item in world.region["gateway"]] == ["gw-dev"]
    assert [item["id"] for item in world.region["network"]] == ["net-dev"]
    assert world.emptied == ["rt-lake", "rt-backup"]
    assert world.buckets == ["lake-of-others", "platform-tfstate-1a2b3c4d"]


def test_down_fails_without_tofu_state(built: "rt_cluster.Context", world: World) -> None:
    """When the state key holds no cluster of the run, such as after a new key, `down` names it and keeps the client."""
    world.tofu.pop("platform")
    with pytest.raises(rt_cluster.StepError, match="cluster added: c1"):
        rt_phases.down(built)
    assert list(world.clusters) == ["dev", "c1"]
    assert world.count("tofu access destroy") == 0
    assert built.state_dir.exists()


def test_delete_refuses_other_cluster(world: World) -> None:
    """A cluster that the state does not name is never deleted through the API."""
    with pytest.raises(rt_ovh.OvhError, match="refuse: cluster dev"):
        rt_ovh.delete_cluster(world, DEMO, "dev", rt_state.RunState(cluster_ids=("c1",)))
    assert world.events == []
    assert world.clusters["dev"]["status"] == "READY"


def test_cluster_name_comes_from_root() -> None:
    """The expected name is the one in the platform root."""
    text = (REPO_ROOT / "deploy/opentofu/ovhcloud/cluster.tf").read_text()
    assert f'"{rt_cluster.cluster_name(REPO_ROOT)}"' in text


def test_unknown_lb_needs_a_manual_step(built: "rt_cluster.Context", world: World) -> None:
    """A load balancer without a known address is not deleted, and the error gives its ID and what to do."""
    world.region["loadbalancer"].append(balancer("lb-9", "10.0.0.9", "203.0.113.99"))
    world.lb_leaves = False
    with pytest.raises(rt_cluster.StepError, match=r"load balancer lb-9 .*by hand.*restore-test-down"):
        rt_cluster.destroy_cluster(built)
    assert world.count(f"DELETE {DEMO_LB}/lb-9") == 0


def test_second_up_keeps_the_layers(built: "rt_cluster.Context", world: World) -> None:
    """With the Service in place the layer `traefik`, which switches the rest off, is not installed again."""
    rt_phases.up(built, "0.1.0-rc.8", "")
    upgrades = [event for event in world.events if event.startswith("helm upgrade")]
    assert len(upgrades) == 2
    assert "zitadel.enabled=false" not in " ".join(upgrades)


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["pending-install"], "helm uninstall srdp"),
        (["failed", "pending-upgrade"], "helm uninstall srdp"),
        (["superseded", "deployed", "pending-upgrade"], "helm rollback srdp 2"),
        (["deployed"], ""),
    ],
)
def test_pending_release_is_cleared(
    built: "rt_cluster.Context", world: World, statuses: list[str], expected: str
) -> None:
    """A release that a killed helm left goes back to its deployed revision, or away without its hooks."""
    world.releases = [{"revision": number, "status": item} for number, item in enumerate(statuses, start=1)]
    rt_phases.up(built, "0.1.0-rc.8", "network")
    repairs = [event for event in world.events if event.startswith(("helm uninstall", "helm rollback"))]
    assert len(repairs) == bool(expected)
    # The post-delete hook of Zitadel deletes the Secrets of its setup.
    assert all(event.startswith(expected) and "--no-hooks" in event for event in repairs)
    assert world.count("helm upgrade") == ("uninstall" in expected)


def test_crds_are_ready_before_helm(built: "rt_cluster.Context", world: World) -> None:
    """The definitions of Traefik are applied and established before the release that uses them."""
    world.events.clear()
    rt_phases.install(built, "traefik")
    steps = [" ".join(event.split()[:2]) for event in world.events]
    assert steps == ["kubectl apply", "kubectl wait", "helm upgrade"]
    assert "--for=condition=Established" in world.events[1]
    assert all("charts/traefik/crds" in event for event in world.events[:2])


def drop_dials(ctx: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch, drops: int) -> None:
    """Let the first calls fail to connect, and answer the ones after that."""
    errors = iter([rt_shell.ShellError("Unable to connect to the server: dial tcp ***:443")] * drops)

    def run(call: "rt_shell.Call") -> str:
        error = next(errors, None)
        if error:
            raise error
        return "pong"

    monkeypatch.setattr(ctx.shell, "run", run)


def test_kubectl_dials_again(built: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch) -> None:
    """A lost connection is tried again."""
    drop_dials(built, monkeypatch, 2)
    assert rt_cluster.kubectl(built, "get", "pv") == "pong"


@pytest.mark.parametrize(
    "message",
    [
        "Unable to connect to the server: EOF",
        "The connection to the server *** was refused - did you specify the right host or port?",
        "error dialing backend: dial tcp ***:10250: connect: connection refused",
    ],
)
def test_lost_connection_is_recognised(
    built: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """Every message of kubectl about a lost connection gives a second try."""
    answers: list[str | Exception] = [rt_shell.ShellError(message), "pong"]

    def run(_call: "rt_shell.Call") -> str:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(built.shell, "run", run)
    assert rt_cluster.kubectl(built, "get", "pv") == "pong"


def test_poll_waits_through_lost_connection(
    built: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server that stays away does not make a poll longer than its own timeout."""
    drop_dials(built, monkeypatch, 10_000)
    with pytest.raises(rt_cluster.StepError, match="active runs"):
        rt_platform.wait_idle(built)
    assert world.slept == rt_platform.IDLE_WATCH.timeout


def test_poll_raises_other_errors(built: "rt_cluster.Context", world: World) -> None:
    """An error that is no lost connection ends a poll at once."""

    def broken() -> bool:
        msg = "forbidden"
        raise rt_shell.ShellError(msg)

    with pytest.raises(rt_shell.ShellError, match="forbidden"):
        rt_cluster.poll(built, broken, rt_platform.IDLE_WATCH)
    assert world.slept == 0


def test_lb_wait_survives_lost_connection(built: "rt_cluster.Context", world: World) -> None:
    """One lost answer while waiting for the address does not stop `up`."""
    world.lost_answers = ["get svc srdp-traefik"]
    assert rt_cluster.guard_network(built) == LB_IP


def test_kubectl_stops_dialling(built: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch) -> None:
    """A server that stays away gives the error of the last dial."""
    drop_dials(built, monkeypatch, 99)
    with pytest.raises(rt_shell.ShellError, match="dial tcp"):
        rt_cluster.kubectl(built, "get", "pv")


def test_kubectl_raises_other_errors_at_once(built: "rt_cluster.Context", world: World) -> None:
    """An answer of the server is final."""
    world.failures["kubectl get pv"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_cluster.kubectl(built, "get", "pv")
    assert world.count("kubectl get pv") == 1


def test_helm_outlives_its_hooks(built: "rt_cluster.Context", world: World) -> None:
    """The call lasts longer than all five hook Jobs of the chart at their full timeout."""
    rt_phases.install(built, "full")
    call = world.calls[-1]
    assert "15m" in call.argv
    assert call.timeout > 5 * 15 * 60


def test_apply_output_stays_out_of_log(built: "rt_cluster.Context", world: World) -> None:
    """No apply writes its output, which holds access key IDs and a client ID, to the log."""
    rt_phases.up(built, "0.1.0-rc.8", "network")
    applies = [call for call in world.calls if call.argv[0] == "tofu" and call.argv[2] == "apply"]
    assert len(applies) == 3
    assert not any(call.show_output for call in applies)


def test_tofu_and_helm_hold_the_lock(built: "rt_cluster.Context", world: World) -> None:
    """The programs that change the project or the release keep the lock of the command."""
    rt_phases.up(built, "0.1.0-rc.8", "")
    assert {call.argv[0] for call in world.calls if call.hold_lock} == {"tofu", "helm"}
    assert all(call.hold_lock for call in world.calls if call.argv[0] in {"tofu", "helm"})


def test_platform_state_is_separate(ctx: "rt_cluster.Context", world: World) -> None:
    """Every init of the platform names the own state key and an own data directory."""
    rt_phases.up(ctx, "0.1.0-rc.8", "network")
    calls = [call for call in world.calls if call.argv[0] == "tofu" and call.argv[1].endswith("/ovhcloud")]
    inits = [call for call in calls if call.argv[2] == "init"]
    assert inits
    assert all("-backend-config=key=platform/restore-test.tfstate" in call.argv for call in inits)
    assert {call.env["TF_DATA_DIR"] for call in calls} == {str(ctx.state_dir / "tofu-platform")}
    assert {call.env["TF_VAR_kube_region"] for call in calls} == {"GRA11"}
    data_dirs = {call.env["TF_DATA_DIR"] for call in world.calls if call.argv[0] == "tofu"}
    assert len(data_dirs) == 3


def test_read_tofu_sees_module_resources(ctx: "rt_cluster.Context", world: World) -> None:
    """`read_tofu` returns the resources of the root and of nested child modules."""
    inner = {"resources": [tofu_resource("ovh_cloud_storage_object_bucket.x", id="b")]}
    root_module = {"resources": [tofu_resource("random_id.x", id="r")], "child_modules": [{"child_modules": [inner]}]}
    world.tofu_shown = json.dumps({"values": {"root_module": root_module}})
    state = rt_cluster.read_tofu(ctx, rt_cluster.BACKUP)
    assert [item.address for item in state.resources] == ["random_id.x", "ovh_cloud_storage_object_bucket.x"]


def test_destroy_empties_module_bucket(built: "rt_cluster.Context", world: World) -> None:
    """A bucket in a module is emptied before `tofu destroy`."""
    rt_cluster.destroy_root(built, rt_cluster.BACKUP)
    assert world.emptied == ["rt-backup"]
    assert world.index("empty versions of rt-backup") < world.index("tofu bucket destroy")


@pytest.mark.parametrize(
    ("root", "operations"),
    [("PLATFORM", {"list_objects_v2"}), ("BACKUP", {"list_object_versions"})],
)
def test_lake_bucket_is_emptied_without_versions(
    built: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch, root: str, operations: set[str]
) -> None:
    """Only the backup bucket is emptied by version, because the key of the data bucket has no right to versions."""
    seen: set[str] = set()

    class EmptyS3:
        """An empty bucket that records the list operations."""

        def get_paginator(self, operation_name: str) -> "EmptyS3":
            seen.add(operation_name)
            return self

        def paginate(self, **_listing: str) -> list[dict[str, object]]:
            return [{}]

    monkeypatch.setattr(rt_lake.padc_lake, "make_client", lambda _settings: EmptyS3())
    real = {"empty": rt_lake.empty_lake, "empty_versions": rt_lake.empty_versions}
    ctx = built.model_copy(update={"effects": built.effects.model_copy(update=real)})
    rt_cluster.destroy_root(ctx, getattr(rt_cluster, root))
    assert seen == operations


def test_state_key_is_not_shared() -> None:
    """No root in the repo uses the state key of the test, because `down` destroys all that this state holds."""
    texts = [path.read_text() for path in (REPO_ROOT / "deploy" / "opentofu").rglob("*.tf")]
    keys = {key for text in texts for key in re.findall(r'^\s*key\s*=\s*"([^"]+\.tfstate)"', text, re.MULTILINE)}
    assert {"platform/prod.tfstate", "platform/backup.tfstate"} <= keys
    assert rt_cluster.STATE_KEY == "platform/restore-test.tfstate"
    assert rt_cluster.STATE_KEY not in keys


def _cleanup_lists() -> tuple[str, str]:
    """Return what the manual cleanup lets the operator delete, and what it says must stay."""
    runbook = (REPO_ROOT / "docs" / "06-deployment.md").read_text().split("### Runbook: recovery test")[1]
    delete, keep = runbook.split("#### When a recipe fails")[1].split("## 8) Clean up")[0].split("Never delete ")
    return delete, keep


def _backup_module_users(root: Path) -> list[str]:
    """Return the descriptions of the users that the backup bucket module makes for a root."""
    (description,) = re.findall(r'^  description\s*=\s*"([^"]+)"', (root / "main.tf").read_text(), re.MULTILINE)
    module = (OVHCLOUD_DIR / "modules" / "backup-bucket" / "main.tf").read_text()
    values = re.findall(r"description\s*=\s*(.+)\n\s*role_names", module)
    assert len(values) == module.count('resource "ovh_cloud_project_user" ')
    return [re.sub(r"\$\{var\.description\}|var\.description", description, value).strip('"') for value in values]


def test_runbook_names_what_to_delete() -> None:
    """The manual cleanup gives the full names of the users and buckets of the test, and no short name."""
    test_roots = (OVHCLOUD_DIR / "storage.tf").read_text() + (RESTORE_DIR / "main.tf").read_text()
    users = re.findall(r'description\s*=\s*"([^"]+)"\s*role_names', test_roots) + _backup_module_users(RESTORE_DIR)
    buckets = re.findall(r'bucket\s*=\s*"([^"$]+)\$\{random_id', test_roots)
    assert (len(users), len(buckets)) == (4, 2)
    delete, _ = _cleanup_lists()
    assert all(f"`{name}`" in delete for name in users)
    assert all(f"`{name}<suffix>`" in delete for name in buckets)
    assert "`platform`" not in delete
    assert "`srdp-hhs`" not in delete


def test_runbook_names_what_to_keep() -> None:
    """The manual cleanup names the state, the nightly backups and the cluster of dev as resources that stay."""
    bootstrap = (REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "bootstrap" / "main.tf").read_text()
    (state_user,) = re.findall(r'description\s*=\s*"([^"]+)"', bootstrap)
    (state_bucket,) = re.findall(r'state_bucket\s*=\s*"([^"$]+)\$\{random_id', bootstrap)
    backup = OVHCLOUD_DIR / "backup"
    (backup_bucket,) = re.findall(r'bucket_name\s*=\s*"([^"$]+)\$\{random_id', (backup / "main.tf").read_text())
    backups = (*_backup_module_users(backup), f"{backup_bucket}<suffix>")
    assert len(backups) == 3
    delete, keep = _cleanup_lists()
    old_names = ("<old-prefix> OpenTofu state", "<old-prefix>-tfstate-<suffix>", "<old-prefix>-dev-integration")
    kept = (state_user, f"{state_bucket}<suffix>", *old_names, DEV_NAMES[1])
    assert all(f"`{name}`" in keep for name in (*kept, *backups))
    assert not any(f"`{name}`" in delete for name in backups)


def test_access_uses_admin_only(ctx: "rt_cluster.Context", world: World) -> None:
    """The admin client reaches the access root and no other root."""
    rt_phases.up(ctx, "0.1.0-rc.8", "network")
    changes = [call for call in world.calls if call.argv[0] == "tofu" and call.argv[2] == "apply"]
    used = {TOFU_ROOTS[Path(call.argv[1]).name]: call.env["OVH_CLIENT_ID"] for call in changes}
    assert used == {"access": "admin-id-1", "bucket": "rt-id-1", "platform": "rt-id-1"}


def test_down_removes_client_last(built: "rt_cluster.Context", world: World) -> None:
    """The last destroy is the access root, and then the client, its file and the state directory are gone."""
    rt_phases.down(built)
    destroys = [event for event in world.events if event.startswith("tofu") and event.endswith("destroy")]
    assert destroys == ["tofu platform destroy", "tofu bucket destroy", "tofu access destroy"]
    assert world.emptied == ["rt-lake", "rt-backup"]
    assert world.logins[-1] == "rt-id-1"
    assert not built.state_dir.exists()
    assert sorted(path.name for path in built.settings.config_dir.iterdir()) == sorted(SETTINGS_FILES)


@pytest.mark.parametrize("rest", ["volume", "user", "bucket"])
def test_rest_keeps_client(built: "rt_cluster.Context", world: World, rest: str) -> None:
    """Something that is left makes `down` fail and keeps the client and the state directory."""
    if rest == "volume":
        world.region["volume"].append(volume("v-unknown"))
    if rest == "bucket":
        world.buckets.append("extra")
    if rest == "user":
        before = built.state_dir / "before.json"
        before.write_text(before.read_text().replace('"1"', ""))
    with pytest.raises(rt_cluster.StepError, match=rest):
        rt_phases.down(built)
    assert world.count("tofu access destroy") == 0
    assert built.state_dir.exists()
    assert (built.settings.config_dir / "ovhcloud-restore-test.secrets").exists()


def test_down_runs_again_after_failure(built: "rt_cluster.Context", world: World) -> None:
    """A second `down` finishes what the first one left."""
    world.buckets.append("extra")
    with pytest.raises(rt_cluster.StepError):
        rt_phases.down(built)
    world.buckets.remove("extra")
    rt_phases.down(built)
    assert not built.state_dir.exists()


def test_down_after_corrected_snapshot(built: "rt_cluster.Context", world: World) -> None:
    """New items of dev stop `down`, and it finishes once before.json has them as the message shows them."""
    added = {"id": "dev2", "name": "srdp-dev", "region": "RBX-A", "status": "READY"}
    world.clusters["dev2"] = added
    world.buckets.append("dev-bucket")
    # The fake removes every cluster but `dev` with the cluster of the test.
    drop = world.drop_cluster
    world.drop_cluster = lambda: (drop(), world.clusters.update(dev2=added))
    world.networks.append({"id": "pn-2", "name": "dev-net", "vlanId": 40})
    with pytest.raises(rt_cluster.StepError) as error:
        rt_phases.down(built)
    message = str(error.value)
    assert "the project differs from before.json: cluster added: dev2 (srdp-dev RBX-A READY); " in message
    assert "network added: pn-2 (dev-net vlan 40); bucket added: dev-bucket" in message
    path = built.state_dir / "before.json"
    before = json.loads(path.read_text())
    before["clusters"]["dev2"] = "srdp-dev RBX-A READY"
    before["networks"].append({"id": "pn-2", "name": "dev-net", "vlan": 40})
    before["buckets"].append("dev-bucket")
    path.write_text(json.dumps(before))
    rt_phases.down(built)
    assert not built.state_dir.exists()


@pytest.mark.parametrize("bucket", [False, True], ids=["access-only", "with-bucket"])
def test_down_without_cluster(ctx: "rt_cluster.Context", world: World, *, bucket: bool) -> None:
    """From up_started without a cluster `down` succeeds and the client goes."""
    world.failures["tofu platform apply" if bucket else "tofu bucket apply"] = 1
    if bucket:
        world.tofu["platform"] = ([], {})
    else:
        world.records[1] = {"id": 1, "fieldType": "A", "subDomain": "auth", "target": "203.0.113.9"}
    with pytest.raises((rt_shell.ShellError, rt_ovh.OvhError)):
        rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert ctx.store.load().cluster_ids == ()
    rt_phases.down(ctx)
    assert "access" not in world.tofu
    assert not ctx.state_dir.exists()


def test_down_without_a_run(ctx: "rt_cluster.Context", world: World) -> None:
    """A `down` without a run creates no client and changes nothing in the project."""
    rt_phases.down(ctx)
    assert world.count("apply") == 0
    assert not [event for event in world.events if event.startswith("DELETE")]
    assert not ctx.state_dir.exists()


def test_down_finds_unrecorded_cluster(built: "rt_cluster.Context", world: World) -> None:
    """A cluster that only the tofu state names is destroyed too."""
    built.store.save(built.store.load().model_copy(update={"cluster_ids": ()}))
    rt_phases.down(built)
    assert list(world.clusters) == ["dev"]
    assert world.region["gateway"] == []


def test_cluster_from_before_is_refused(built: "rt_cluster.Context", world: World) -> None:
    """A cluster that existed before the run is never destroyed, also when the tofu state names it."""
    world.tofu["platform"] = ([cluster_resource("dev")], PLATFORM_OUTPUTS)
    built.store.save(built.store.load().model_copy(update={"cluster_ids": ()}))
    with pytest.raises(rt_cluster.StepError, match="refuse"):
        rt_phases.down(built)
    assert world.count("tofu platform destroy") == 0
    assert not [event for event in world.events if event.startswith("kubectl")]
    assert "dev" in world.clusters


@pytest.mark.parametrize("phase", ["up_started", "checked"])
def test_down_records_volumes(
    built: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    """The volumes are in the state before the destroy, and the ones left behind are deleted."""
    built.store.save(built.store.load().model_copy(update={"volume_ids": (), "phase": rt_state.Phase(phase)}))
    seen: list[tuple[str, ...]] = []
    drop = world.drop_cluster

    def watched() -> None:
        seen.append(built.store.load().volume_ids)
        drop()

    monkeypatch.setattr(world, "drop_cluster", watched)
    rt_phases.down(built)
    assert seen == [("v1", "v2")]
    for item in ("v1", "v2"):
        assert world.index("tofu platform destroy") < world.index(f"DELETE {DEMO_CLOUD}/volume/{item}")


def test_service_goes_before_destroy(built: "rt_cluster.Context", world: World) -> None:
    """The Service and its load balancer are gone before the cluster is destroyed."""
    left: list[int] = []
    empty = built.effects.empty
    effects = built.effects.model_copy(
        update={"empty": lambda *lake: left.append(len(world.region["loadbalancer"])) or empty(*lake)}
    )
    rt_cluster.destroy_cluster(built.model_copy(update={"effects": effects}))
    assert world.index("delete svc srdp-traefik -n srdp --ignore-not-found") < world.index("tofu platform destroy")
    assert left == [0]
    assert world.count(f"DELETE {DEMO_LB}") == 0


def test_stuck_lb_goes_through_api(built: "rt_cluster.Context", world: World) -> None:
    """A load balancer that outlives its Service for five minutes is deleted through the API."""
    world.lb_leaves = False
    rt_cluster.destroy_cluster(built)
    assert world.index(f"DELETE {DEMO_LB}/lb-1") < world.index("tofu platform destroy")
    assert world.slept >= 300


def test_unreachable_cluster_is_destroyed(built: "rt_cluster.Context", world: World) -> None:
    """Without an API server the load balancer goes through the API and the volume IDs stay."""
    world.reachable = False
    before = built.store.load().volume_ids
    rt_cluster.destroy_cluster(built)
    kubectl = [event for event in world.events if event.startswith("kubectl")]
    assert kubectl
    assert all("--raw=/readyz" in event for event in kubectl)
    assert world.index(f"DELETE {DEMO_LB}/lb-1") < world.index("tofu platform destroy")
    assert built.store.load().volume_ids == before == ("v1", "v2")


def test_cluster_in_other_region_stays(built: "rt_cluster.Context", world: World) -> None:
    """A tofu state with a cluster outside the region of the test is of another stack, also without before.json."""
    (built.state_dir / "before.json").unlink()
    world.tofu["platform"][0][0]["values"] |= {"id": "dev", "region": "RBX-A"}
    with pytest.raises(rt_ovh.OvhError, match="refuse: cluster dev is in RBX-A"):
        rt_cluster.destroy_cluster(built)
    assert world.count("destroy") == world.count("DELETE") == world.count("kubectl") == 0


def test_cluster_without_region_goes(built: "rt_cluster.Context", world: World) -> None:
    """A cluster whose creation did not finish can lack its region in the tofu state, and `down` still removes it."""
    world.tofu["platform"][0][0]["values"]["region"] = None
    rt_phases.down(built)
    assert list(world.clusters) == ["dev"]


def test_failed_destroy_retries_once(built: "rt_cluster.Context", world: World) -> None:
    """The leftovers go between a failed and a good destroy, and the second one skips the refresh."""
    world.failures["tofu platform destroy"] = 1
    rt_cluster.destroy_cluster(built)
    destroys = [call.argv for call in world.calls if "destroy" in call.argv]
    assert [("-refresh=false" in argv) for argv in destroys] == [False, True]
    first = world.index("tofu platform destroy")
    second = world.events.index("tofu platform destroy", first + 1)
    assert first < world.index(f"DELETE {DEMO_REGION}/gateway/gw-c1") < second


def test_two_failed_destroys_raise(built: "rt_cluster.Context", world: World) -> None:
    """After two failed destroys there is no third one, the leftovers still go and the error names it."""
    world.failures["tofu platform destroy"] = 2
    with pytest.raises(rt_cluster.StepError, match="tofu platform destroy"):
        rt_cluster.destroy_cluster(built)
    assert world.count("tofu platform destroy") == 2
    assert world.region["gateway"] == world.region["volume"] == []


def test_cleanup_error_keeps_second_try(built: "rt_cluster.Context", world: World) -> None:
    """A delete that is refused between the attempts does not skip the second destroy."""
    world.failures["tofu platform destroy"] = 1
    refused = f"DELETE {DEMO_REGION}/network/net-c1"
    world.failures[refused] = 25
    rt_cluster.destroy_cluster(built)
    assert world.count("tofu platform destroy") == 2
    assert world.region["network"] == []


def test_refused_delete_is_retried(built: "rt_cluster.Context", world: World) -> None:
    """A network that is still in use is deleted in a later round."""
    refused = f"DELETE {DEMO_REGION}/network/net-c1"
    world.failures[refused] = 2
    rt_cluster.destroy_cluster(built)
    assert world.count(refused) == 3
    assert world.region["network"] == []


def test_refused_delete_times_out(built: "rt_cluster.Context", world: World) -> None:
    """A delete that stays refused is an error after the timeout, and the state directory stays."""
    world.failures[f"DELETE {DEMO_REGION}/network/net-c1"] = 10_000
    with pytest.raises(rt_cluster.StepError, match="network"):
        rt_phases.down(built)
    assert world.count("tofu access destroy") == 0
    assert built.state_dir.exists()


def test_full_bucket_keeps_its_keys(built: "rt_cluster.Context", world: World) -> None:
    """When the data bucket cannot be emptied, only the cluster is destroyed and the error says so."""

    def refuse(_settings: object) -> int:
        msg = "1 object is left"
        raise RuntimeError(msg)

    broken = built.model_copy(update={"effects": built.effects.model_copy(update={"empty": refuse})})
    with pytest.raises(rt_cluster.StepError, match="cannot empty"):
        rt_cluster.destroy_cluster(broken)
    destroys = [call.argv for call in world.calls if "destroy" in call.argv]
    assert destroys
    assert all("-target=ovh_cloud_project_kube.srdp" in argv for argv in destroys)


def test_helm_releases_leave_the_state(built: "rt_cluster.Context", world: World) -> None:
    """The Helm releases leave the tofu state first, so the destroy needs no API server."""
    resources, outputs = world.tofu["platform"]
    world.tofu["platform"] = ([*resources, tofu_resource("helm_release.flux", id="f")], outputs)
    rt_cluster.destroy_cluster(built)
    call = next(call for call in world.calls if call.argv[2:4] == ("state", "rm"))
    assert call.argv[-1] == "helm_release.flux"
    assert world.index("tofu platform state") < world.index("tofu platform destroy")


def test_down_reports_changed_dev(built: "rt_cluster.Context", world: World) -> None:
    """Another status of the integration cluster of dev makes `down` fail."""
    world.clusters["dev"]["status"] = "ERROR"
    with pytest.raises(rt_cluster.StepError, match="cluster changed: dev"):
        rt_phases.down(built)
    assert built.state_dir.exists()


def test_live_client_makes_down_fail(
    built: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A login with the old client that still works after the destroy is an error."""
    monkeypatch.setattr(world, "connect", lambda *_: world)
    effects = built.effects.model_copy(update={"connect": lambda *_: world})
    with pytest.raises(rt_cluster.StepError, match="old client"):
        rt_phases.down(built.model_copy(update={"effects": effects}))
    assert built.state_dir.exists()


@pytest.mark.parametrize("status", [404, 408, 429, 503])
def test_unchecked_old_login_fails_down(built: "rt_cluster.Context", world: World, status: int) -> None:
    """Only 400, 401 and 403 at the login with the old client prove that the client is gone."""

    def connect(client_id: SecretStr, secret: SecretStr) -> World:
        if "access" in world.tofu or client_id.get_secret_value() != "rt-id-1":
            return world.connect(client_id, secret)
        msg = f"login: status {status}"
        raise rt_ovh.OvhError(msg, status)

    effects = built.effects.model_copy(update={"connect": connect})
    with pytest.raises(rt_cluster.StepError, match="old client"):
        rt_phases.down(built.model_copy(update={"effects": effects}))
    assert built.state_dir.exists()


def test_workloads_stop_before_emptying(built: "rt_cluster.Context", world: World) -> None:
    """The Deployments and Jobs go before the data bucket is emptied, so nothing writes to it."""
    rt_cluster.destroy_cluster(built)
    assert world.index("kubectl delete deployment,job") < world.index("empty rt-lake")


def test_unknown_error_skips_no_cleanup(built: "rt_cluster.Context", world: World) -> None:
    """An unexpected error in one step of `down` does not skip the later steps."""
    world.records["bad"] = {}
    with pytest.raises(rt_cluster.StepError, match="DNS"):
        rt_phases.down(built)
    assert world.count("tofu bucket destroy") == 1


def test_down_keeps_foreign_records(built: "rt_cluster.Context", world: World) -> None:
    """Only the two records of the run leave the zone."""
    for number, name in enumerate((f"rt-{RUN_ID}", f"*.rt-{RUN_ID}", "auth"), start=1):
        world.records[number] = {"id": number, "fieldType": "A", "subDomain": name, "target": LB_IP}
    rt_phases.down(built)
    assert list(world.records) == [3]


def test_psql_reads_password_in_pod(built: "rt_cluster.Context", world: World) -> None:
    """The script goes through stdin and the password stays in the pod."""
    rt_platform.psql(built, "zitadel", b"SELECT 1;")
    call = world.calls[-1]
    assert call.stdin == b"SELECT 1;"
    assert "POSTGRES_PASSWORD_FILE" in " ".join(call.argv)
    assert call.argv[-1] == "zitadel"
    assert not call.show_output


# Backup and loss


def test_saved_secrets_survive_the_file() -> None:
    """The text of secrets.json gives the same manifests, so it holds values and no stars."""
    text = rt_secrets.dump_saved(saved_secrets())
    assert ENCODED in text
    again = rt_secrets.load_saved(text)
    assert rt_secrets.manifests(again, frozenset()) == rt_secrets.manifests(saved_secrets(), frozenset())


# probe_dagster.py


class FakeDagster:
    """The GraphQL answers of a webserver, with a schedule and a sensor in location hr."""

    def __init__(self) -> None:
        """Start with a running schedule and a stopped sensor."""
        self.status = {"chain": "RUNNING", "watch": "STOPPED"}
        self.entry: dict[str, object] = {
            "name": "hr",
            "loadStatus": "LOADED",
            "locationOrLoadError": {"__typename": "RepositoryLocation"},
        }
        self.answers: dict[str, dict[str, object]] = {}
        self.errors: list[dict[str, str]] = []
        self.sent: list[tuple[str, object]] = []

    def post(self, url: str, query: str, variables: object = None) -> dict[str, object]:
        """Answer one document."""
        assert url == "http://srdp-dagster-webserver.srdp.svc.cluster.local:80/graphql"
        field = next(name for name in self._data() if f"{name}(" in query or f"{name} {{" in query)
        self.sent.append((field, variables))
        names = [name for name in self._data() if name in query]
        if self.errors:
            return {"data": None, "errors": self.errors}
        return {"data": {name: self.answers.get(name) or self._data(variables)[name]() for name in names}}

    def _set(self, name: str, status: str) -> dict[str, str]:
        self.status[name] = status
        return self._state(name)

    def _state(self, name: str) -> dict[str, str]:
        return {"id": f"id-{name}", "status": self.status[name]}

    def _data(self, variables: object = None) -> dict[str, Callable[[], dict[str, object]]]:
        """Return a function per root field."""
        done, sensor = "ScheduleStateResult", "StopSensorMutationResult"
        repository = {
            "location": {"name": "hr"},
            "schedules": [{"name": "chain", "scheduleState": self._state("chain")}],
            "sensors": [{"name": "watch", "sensorState": self._state("watch")}],
        }
        return {
            "workspaceOrError": lambda: {"__typename": "Workspace", "locationEntries": [self.entry]},
            "repositoriesOrError": lambda: {"__typename": "RepositoryConnection", "nodes": [repository]},
            "runOrError": lambda: (
                {"__typename": "Run", "status": "SUCCESS"}
                if variables == {"id": "run-1"}
                else {"__typename": "RunNotFoundError", "message": "no run"}
            ),
            "runsOrError": lambda: {"__typename": "Runs", "count": 2},
            "stopRunningSchedule": lambda: {
                "__typename": done,
                "scheduleState": self._set(variables["id"].removeprefix("id-"), "STOPPED"),
            },
            "stopSensor": lambda: {
                "__typename": sensor,
                "instigationState": self._set(variables["id"].removeprefix("id-"), "STOPPED"),
            },
            "startSchedule": lambda: {
                "__typename": done,
                "scheduleState": self._set(variables["selector"]["scheduleName"], "RUNNING"),
            },
            "startSensor": lambda: {
                "__typename": "Sensor",
                "sensorState": self._set(variables["selector"]["sensorName"], "RUNNING"),
            },
        }


@pytest.fixture
def dagster(monkeypatch: pytest.MonkeyPatch) -> FakeDagster:
    """Return a fake webserver that probe_dagster.py talks to."""
    fake = FakeDagster()
    monkeypatch.setattr(probe_dagster, "post_graphql", fake.post)
    return fake


CHAIN_ITEM = {"kind": "schedule", "location": "hr", "name": "chain", "id": "id-chain", "status": "RUNNING"}
WATCH_ITEM = {"kind": "sensor", "location": "hr", "name": "watch", "id": "id-watch", "status": "STOPPED"}


def test_probe_lists_schedules_and_sensors(dagster: FakeDagster, capsys: pytest.CaptureFixture[str]) -> None:
    """`list` gives every schedule and sensor with its status."""
    probe_dagster.main(["list"])
    assert json.loads(capsys.readouterr().out) == [CHAIN_ITEM, WATCH_ITEM]


@pytest.mark.parametrize(
    "entry",
    [
        {"locationOrLoadError": {"__typename": "PythonError"}},
        {"locationOrLoadError": None},
        {"loadStatus": "LOADING"},
    ],
    ids=["error", "nothing", "loading"],
)
def test_unloaded_location_fails_list(
    dagster: FakeDagster, entry: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    """A location that did not load hides its schedules, so `list` fails and writes nothing."""
    dagster.entry |= entry
    with pytest.raises(probe_dagster.ProbeError, match="hr"):
        probe_dagster.main(["list"])
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(("command", "status"), [("stop", "STOPPED"), ("start", "RUNNING")])
def test_probe_switches_the_list(dagster: FakeDagster, command: str, status: str) -> None:
    """`stop` passes the ID, and `start` passes the selector, for a schedule and for a sensor."""
    dagster.status = dict.fromkeys(dagster.status, "RUNNING" if command == "stop" else "STOPPED")
    probe_dagster.main([command, json.dumps([CHAIN_ITEM, WATCH_ITEM])])
    assert dagster.status == {"chain": status, "watch": status}
    place = {"repositoryLocationName": "hr", "repositoryName": "__repository__"}
    assert (
        dagster.sent
        == {
            "stop": [("stopRunningSchedule", {"id": "id-chain"}), ("stopSensor", {"id": "id-watch"})],
            "start": [
                ("startSchedule", {"selector": {**place, "scheduleName": "chain"}}),
                ("startSensor", {"selector": {**place, "sensorName": "watch"}}),
            ],
        }[command]
    )


def test_probe_counts_active_runs(dagster: FakeDagster, capsys: pytest.CaptureFixture[str]) -> None:
    probe_dagster.main(["active"])
    assert capsys.readouterr().out == "2\n"
    statuses = ["QUEUED", "NOT_STARTED", "STARTING", "STARTED", "CANCELING"]
    assert dagster.sent == [("runsOrError", {"statuses": statuses})]


@pytest.mark.parametrize(
    ("command", "field", "typename"),
    [
        ("list", "repositoriesOrError", "PythonError"),
        ("list", "workspaceOrError", "PythonError"),
        ("active", "runsOrError", "InvalidPipelineRunsFilterError"),
        ("stop", "stopRunningSchedule", "UnauthorizedError"),
        ("stop", "stopSensor", "PythonError"),
        ("start", "startSchedule", "ScheduleNotFoundError"),
        ("start", "startSensor", "SensorNotFoundError"),
    ],
)
def test_error_type_fails_the_probe(dagster: FakeDagster, command: str, field: str, typename: str) -> None:
    """An error type in the answer ends the probe with that type and its message."""
    dagster.answers[field] = {"__typename": typename, "message": "no luck"}
    items = [json.dumps([CHAIN_ITEM, WATCH_ITEM])] if command in {"stop", "start"} else []
    with pytest.raises(probe_dagster.ProbeError, match=f"{field}.*{typename}.*no luck"):
        probe_dagster.main([command, *items])


def test_graphql_error_fails_the_probe(dagster: FakeDagster) -> None:
    dagster.errors = [{"message": "bad document"}]
    with pytest.raises(probe_dagster.ProbeError, match="bad document"):
        probe_dagster.main(["active"])


def test_unchanged_status_fails_the_probe(dagster: FakeDagster) -> None:
    """A stop that leaves the schedule running is an error."""
    dagster.answers["stopRunningSchedule"] = {
        "__typename": "ScheduleStateResult",
        "scheduleState": {"id": "id-chain", "status": "RUNNING"},
    }
    with pytest.raises(probe_dagster.ProbeError, match="chain"):
        probe_dagster.main(["stop", json.dumps([CHAIN_ITEM])])


def test_failed_start_tries_the_rest(dagster: FakeDagster) -> None:
    """A schedule that does not start is an error, and the sensor after it still starts."""
    dagster.answers["startSchedule"] = {"__typename": "PythonError", "message": "no luck"}
    with pytest.raises(probe_dagster.ProbeError, match="startSchedule"):
        probe_dagster.main(["start", json.dumps([CHAIN_ITEM, WATCH_ITEM])])
    assert dagster.status["watch"] == "RUNNING"


@pytest.mark.parametrize(
    "error",
    [OrchestrationCheckError("HTTP 502"), TimeoutError("timed out")],
    ids=["http", "network"],
)
def test_http_error_switches_the_rest(dagster: FakeDagster, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """A request that fails for the schedule is an error that names it, and the sensor after it still starts."""

    def post(url: str, query: str, variables: object = None) -> dict[str, object]:
        if "startSchedule(" in query:
            raise error
        return dagster.post(url, query, variables)

    monkeypatch.setattr(probe_dagster, "post_graphql", post)
    with pytest.raises(probe_dagster.ProbeError, match=f"chain.*{error}"):
        probe_dagster.main(["start", json.dumps([CHAIN_ITEM, WATCH_ITEM])])
    assert dagster.status["watch"] == "RUNNING"


# The two phases


@pytest.fixture
def ready(ctx: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after a full `up`, with the files that a restore needs."""
    rt_phases.up(ctx, "0.1.0-rc.8", "")
    world.fill()
    for name in ("zitadel-service-accounts-kind.secrets", "viewer.secrets"):
        rt_state.write_private(ctx.state_dir / name, "KEY=value\n")
    world.events.clear()
    world.calls.clear()
    return ctx.model_copy(update={"settings": rt_shell.load_settings(ctx.settings.config_dir)})


@pytest.fixture
def backed_up(ready: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after a backup."""
    rt_backup.backup(ready)
    world.events.clear()
    world.calls.clear()
    return ready


def set_state(ctx: "rt_cluster.Context", **changes: object) -> None:
    """Change fields of the saved state."""
    ctx.store.save(rt_state.RunState.model_validate(ctx.store.load().model_dump() | changes))


def in_order(world: World, *texts: str) -> bool:
    """Tell whether the first events with these texts are in this order."""
    positions = [world.index(text) for text in texts]
    return positions == sorted(positions) and len(set(positions)) == len(positions)


def saved_dump(ctx: "rt_cluster.Context") -> str:
    """Return the key of the dump of the backup."""
    state = ctx.store.load()
    return f"{state.backup_folder}dump/{state.dump_name}"


def saved_file(ctx: "rt_cluster.Context", name: str) -> str:
    """Return the key of a data file in the backup."""
    return f"{ctx.store.load().backup_folder}lake/{name}"


def test_film_starts_the_recorder(
    backed_up: "rt_cluster.Context", world: World, caplog: pytest.LogCaptureFixture
) -> None:
    """The film gets the project ID of the cluster, shows its result and keeps the phase."""
    world.stderr["rt_film.py"] = "Scene title is filmed.\nThe part before is filmed.\n"
    with caplog.at_level("INFO"):
        rt_recording.film(backed_up, "before")
    assert in_order(world, "get configmap srdp-oeapi", "playwright install chromium", "rt_film.py before")
    env = world.calls[-1].env
    assert env["RESTORE_TEST_PROJECT_ID"] == "project-1"
    assert env["RESTORE_TEST_DOMAIN"] == rt_state.domain(backed_up.store.load().run_id)
    assert env["RESTORE_TEST_STATE_DIR"] == str(backed_up.state_dir)
    assert str(REPO_ROOT / "e2e") in env["PYTHONPATH"].split(":")
    assert "The part before is filmed." in caplog.messages
    assert backed_up.store.load().phase == "backed_up"


def test_film_refuses_other_phase(backed_up: "rt_cluster.Context", world: World) -> None:
    """The phase check comes before every other call."""
    looked_up: list[str] = []
    effects = backed_up.effects.model_copy(update={"which": looked_up.append})
    with pytest.raises(rt_state.PhaseError, match="backed_up"):
        rt_recording.film(backed_up.model_copy(update={"effects": effects}), "after")
    assert (looked_up, world.calls) == ([], [])


def test_film_names_missing_program(backed_up: "rt_cluster.Context", world: World) -> None:
    """A missing program stops the film before every call."""
    effects = backed_up.effects.model_copy(update={"which": lambda name: None if name == "ffprobe" else name})
    with pytest.raises(rt_cluster.StepError, match="ffprobe"):
        rt_recording.film(backed_up.model_copy(update={"effects": effects}), "before")
    assert world.calls == []


def test_film_needs_project_id(backed_up: "rt_cluster.Context", world: World) -> None:
    """An empty project ID stops the film before the recorder starts."""
    world.project_id = ""
    with pytest.raises(rt_cluster.StepError, match="project-id"):
        rt_recording.film(backed_up, "before")
    assert world.count("playwright") == 0


def test_backup_order(ready: "rt_cluster.Context", world: World) -> None:
    """A backup runs its steps in the order of the plan."""
    rt_backup.backup(ready)
    order = [
        "put rt-backup probe/original",
        "python - stop",
        "sleep 30",
        "python - active",
        "probe_stand",
        "get jobs",
        "get secret srdp-zitadel",
        "python - start",
    ]
    assert in_order(world, *order)
    state = ready.store.load()
    assert (state.phase, state.lake_bucket, state.lake_objects, state.lake_bytes) == ("backed_up", "rt-lake", 2, 5)
    stored = world.stores["rt-backup"].objects
    manifest = Manifest.model_validate_json(stored[f"{state.backup_folder}manifest.json"])
    assert state.dump_name == manifest.dump_name
    assert stored[saved_dump(ready)] == DUMP_BODY
    stamps = state.stamps
    assert stamps["backup_dump"] == manifest.started_at
    assert stamps["backup_started"] <= stamps["backup_dump"] < stamps["backup_ended"]


def test_backup_waits_for_scheduled_job(ready: "rt_cluster.Context", world: World) -> None:
    """The backup makes no Job and waits for the one of the CronJob, also when an older one failed."""
    failed = ("srdp-offsite-backup-old", world.now(), "Failed")
    world.offsite_jobs = [failed]
    rt_backup.backup(ready)
    assert world.count("create job") == world.count("cronjob") == 0
    (_, created, _) = world.offsite_jobs[-1]
    t1 = rt_stand.Stand.model_validate_json((ready.state_dir / "stand-t1.json").read_text()).taken_at
    assert len(world.offsite_jobs) == 2
    assert t1 < created <= ready.store.load().stamps["backup_dump"]


def test_backup_before_t1_is_not_used(ready: "rt_cluster.Context", world: World) -> None:
    """The folder of an earlier Job does not count, and the newest one of after T1 does."""
    old = world.write_folder(world.now(), world.stores["rt-lake"])
    rt_backup.backup(ready)
    folder = ready.store.load().backup_folder
    assert folder != old
    assert folder.endswith("/")


def test_only_old_backup_stops(ready: "rt_cluster.Context", world: World) -> None:
    """A Job that ends well without a folder of after T1 stops the backup, also when an older folder is there."""
    world.write_folder(world.now(), world.stores["rt-lake"])
    world.write_folder = lambda *_args: ""
    with pytest.raises(rt_cluster.StepError, match="no complete backup"):
        rt_backup.backup(ready)
    assert ready.store.load().backup_folder == ""


def test_folder_without_manifest_is_not_used(ready: "rt_cluster.Context", world: World) -> None:
    """A folder with a dump and data files but without a manifest is no backup."""
    world.offsite_manifest = False
    with pytest.raises(rt_cluster.StepError, match="no complete backup"):
        rt_backup.backup(ready)
    assert [key for key in world.stores["rt-backup"].objects if "/lake/" in key]
    assert ready.store.load().phase == "backup_started"


def test_failed_offsite_job_stops_backup(ready: "rt_cluster.Context", world: World) -> None:
    """A Job of after T1 that fails stops the wait at once and is named."""
    world.offsite_result = "Failed"
    with pytest.raises(rt_cluster.StepError, match="srdp-offsite-backup-1 failed"):
        rt_backup.backup(ready)


@pytest.mark.parametrize("installed", [True, False])
def test_endless_offsite_job_times_out(ready: "rt_cluster.Context", world: World, *, installed: bool) -> None:
    """A Job that does not end, or no Job at all, stops the backup after the timeout."""
    world.offsite, world.offsite_result = installed, ""
    with pytest.raises(rt_cluster.StepError, match=r"srdp-offsite-backup .*1800 s"):
        rt_backup.backup(ready)


@pytest.mark.parametrize("damage", ["dump", "checksum", "both", "lake", "size"])
def test_damaged_folder_stops_backup(ready: "rt_cluster.Context", world: World, damage: str) -> None:
    """A dump or data files that differ from the manifest stop the backup."""
    objects = world.stores["rt-backup"].objects

    def change() -> None:
        dump = next(key for key in objects if key.endswith(".pgdump"))
        data = next(key for key in objects if key.endswith("gold/b.parquet"))
        if damage == "dump":
            objects[dump] += b"x"
        elif damage == "checksum":
            objects[f"{dump}.sha256"] = b"0  other\n"
        elif damage == "both":
            objects[dump] += b"x"
            name = dump.rsplit("/", 1)[1]
            objects[f"{dump}.sha256"] = f"{hashlib.sha256(objects[dump]).hexdigest()}  {name}\n".encode()
        elif damage == "lake":
            del objects[data]
        else:
            objects[data] += b"x"

    world.on_dump = change
    with pytest.raises((rt_cluster.StepError, rt_dump.DumpError), match=r"checksum|copy of the lake"):
        rt_backup.backup(ready)
    state = ready.store.load()
    assert (state.phase, state.backup_folder) == ("backup_started", "")


@pytest.mark.parametrize(
    ("copy", "message"),
    [
        (lambda lake: lake | {"gold/b.parquet": b"b"}, "1 data files differ .*first: gold/b.parquet"),
        (lambda lake: {"gold/b.parquet": lake["gold/b.parquet"]}, "1 data files differ .*first: bronze/a.parquet"),
        (lambda lake: lake | {"gold/c.parquet": b"c"}, "1 data files differ .*first: gold/c.parquet"),
        (lambda _lake: {"other/x.parquet": b"x"}, "3 data files differ .*first: bronze/a.parquet"),
    ],
    ids=["size", "missing", "extra", "other-bucket"],
)
def test_job_with_other_files_stops_backup(
    ready: "rt_cluster.Context", world: World, copy: Callable[[dict[str, bytes]], dict[str, bytes]], message: str
) -> None:
    """A Job that copies other files than the data bucket holds fails, also when its manifest fits its copy."""
    world.offsite_copy = copy
    with pytest.raises(rt_cluster.StepError, match=message):
        rt_backup.backup(ready)
    state = ready.store.load()
    assert (state.phase, state.backup_folder) == ("backup_started", "")


def test_object_outside_prefix_fails(ready: "rt_cluster.Context", world: World) -> None:
    """An object that no backup holds stops the backup."""
    world.stores["rt-lake"].objects["elsewhere/c.parquet"] = b"c"
    with pytest.raises(rt_cluster.StepError, match=r"1 objects outside restore-test/ .*first: elsewhere/c\.parquet"):
        rt_backup.backup(ready)
    assert ready.store.load().backup_folder == ""


def test_manifest_of_other_lake_stops(ready: "rt_cluster.Context", world: World) -> None:
    """A manifest with another data path than the data bucket of the run stops the backup."""

    def move() -> None:
        world.data_path = "s3://other/restore-test/"

    world.on_stand = move
    with pytest.raises(rt_cluster.StepError, match="s3://other/restore-test/"):
        rt_backup.backup(ready)
    assert ready.store.load().backup_folder == ""


def test_cut_dump_fails(ready: "rt_cluster.Context", world: World) -> None:
    """A dump without its closing line stops the backup."""
    world.dump_body = b"-- half a dump\n"
    with pytest.raises(rt_dump.DumpError, match="closing line"):
        rt_backup.backup(ready)


def test_retry_replaces_the_folder(ready: "rt_cluster.Context", world: World) -> None:
    """An attempt after a failure takes a new T1 and a new folder, and not the folder of the first attempt."""
    del world.secrets["login-client"]
    with pytest.raises(rt_secrets.SecretsError):
        rt_backup.backup(ready)
    first = ready.store.load()
    assert (first.phase, first.backup_folder != "") == ("backup_started", True)
    world.secrets["login-client"] = {"pat": base64.b64encode(b"pat-value").decode()}
    rt_backup.backup(ready)
    second = ready.store.load()
    assert (second.phase, second.backup_folder > first.backup_folder) == ("backed_up", True)
    assert second.stamps["backup_dump"] > first.stamps["backup_dump"]


def test_nightly_key_is_proven(ready: "rt_cluster.Context", world: World, caplog: pytest.LogCaptureFixture) -> None:
    """The backup tries the key of the nightly Job, logs the outcome, and leaves the first version in place."""
    with caplog.at_level("INFO"):
        rt_backup.backup(ready)
    kept = [body for key, body in world.stores["rt-backup"].versions.values() if key == "probe/original"]
    assert len(set(kept)) == 2
    assert "cannot read or delete" in caplog.text
    assert "nightly-id-1" not in caplog.text


@pytest.mark.parametrize("fault", ["delete", "delete version", "read", "overwrite"])
def test_nightly_key_cannot_delete_or_replace(ready: "rt_cluster.Context", world: World, fault: str) -> None:
    """A key with one right too many, or a bucket that changes an old version, stops before the schedules stop."""
    if fault == "overwrite":
        world.stores["rt-backup"].keeps_versions = False
    else:
        world.nightly_rights = {fault}
    with pytest.raises(rt_cluster.StepError, match="old version" if fault == "overwrite" else "nightly backup can"):
        rt_backup.backup(ready)
    assert world.count("python - stop") == 0


def test_other_refusal_is_no_proof(ready: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A key that does not work at all proves nothing about its rights, and its ID stays out of the error."""

    def unknown(_store: NightlyStore, _right: str) -> None:
        error = KeyRefusedError("InvalidAccessKeyId")
        error.args = ("The key nightly-id-1 does not exist",)
        raise error

    monkeypatch.setattr(NightlyStore, "_need", unknown)
    with pytest.raises(rt_cluster.StepError, match="InvalidAccessKeyId") as error:
        rt_backup.backup(ready)
    assert "nightly-id-1" not in str(error.value)
    assert error.value.__cause__ is None
    assert world.count("python - stop") == 0


def test_bucket_without_versions_stops(ready: "rt_cluster.Context", world: World) -> None:
    """A bucket that gives no version for a new object stops the backup."""
    world.stores["rt-backup"].write = lambda _key, _body: ""
    with pytest.raises(rt_cluster.StepError, match="keeps no versions"):
        rt_backup.backup(ready)


def test_backup_writes_private_files(ready: "rt_cluster.Context", world: World) -> None:
    """T1, the running schedules and the Secrets are in the state directory with mode 600."""
    rt_backup.backup(ready)
    names = ("stand-t1.json", "instigators.json", "secrets.json")
    assert {(ready.state_dir / name).stat().st_mode & 0o777 for name in names} == {0o600}
    stand = rt_stand.Stand.model_validate_json((ready.state_dir / "stand-t1.json").read_text())
    assert stand.services["dagster_runs"] == set(world.runs)
    assert stand.services["marquez_jobs"] == {"hr/chain", "hr/gold"}
    running = json.loads((ready.state_dir / "instigators.json").read_text())
    assert [item["name"] for item in running] == ["chain_schedule", "run_success_sensor"]


def test_backup_saves_values_of_secrets(ready: "rt_cluster.Context", world: World) -> None:
    """secrets.json gives back every Secret of the cluster that the test needs, and masks the values."""
    rt_backup.backup(ready)
    saved = rt_secrets.load_saved((ready.state_dir / "secrets.json").read_text())
    documents = list(yaml.safe_load_all(rt_secrets.manifests(saved, frozenset())))
    assert {item["metadata"]["name"]: item["data"] for item in documents} == {
        name: data for name, data in world.secrets.items() if name not in rt_secrets.S3_SECRETS
    }
    assert ready.shell.clean("x masterkey-value y") == "x *** y"


def test_later_command_masks_saved_secrets(backed_up: "rt_cluster.Context", tmp_path: Path) -> None:
    """A new process masks the values in secrets.json."""
    later = backed_up.model_copy(update={"shell": rt_shell.Shell(tmp_path / "later.log")})
    rt_cluster.hide_known(later)
    assert later.shell.clean("masterkey-value") == "***"


def test_login_files_are_masked(ctx: "rt_cluster.Context") -> None:
    """The passwords and client secrets in both login files are masked, and the names and IDs stay readable."""
    viewer = "VIEWER_LOGIN_NAME=demo-viewer\nVIEWER_PASSWORD=pa.ss-w%rd'1\n"
    accounts = "CLIENT_ID_UC3=uc3-camel\nCLIENT_SECRET_UC3=uc3-secret-1\nCLIENT_SECRET_NO_ROLE=\n"
    rt_state.write_private(ctx.state_dir / "viewer.secrets", viewer)
    rt_state.write_private(ctx.state_dir / rt_cluster.ACCOUNTS_FILE, accounts)
    rt_cluster.hide_known(ctx)
    text = "demo-viewer pa.ss-w%rd'1 uc3-camel uc3-secret-1 VIEWER_PASSWORD"
    assert ctx.shell.clean(text) == "demo-viewer *** uc3-camel *** VIEWER_PASSWORD"


def test_up_masks_new_logins(ctx: "rt_cluster.Context", world: World) -> None:
    """The login files that `up` itself makes are masked before their values are used."""
    path = ctx.state_dir / rt_cluster.ACCOUNTS_FILE
    world.on_accounts = lambda: rt_state.write_private(path, "CLIENT_SECRET_UC3=uc3-secret-1\n")
    rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert ctx.shell.clean("uc3-secret-1") == "***"


def test_create_secrets_masks_live_values(ctx: "rt_cluster.Context", world: World) -> None:
    """The values that `local_secrets.py` generates in the cluster are masked before a backup saves them."""
    value = base64.b64encode(b"cookie-value-1").decode()
    world.secrets = {
        "srdp-oauth2-proxy": {"cookie-secret": value},
        "srdp-postgres": {"replication-password": base64.b64encode(b"replication-1").decode()},
    }
    rt_phases.up(ctx, "0.1.0-rc.8", "network")
    assert ctx.shell.clean(f"srdp-oauth2-proxy cookie-value-1 {value}") == "srdp-oauth2-proxy *** ***"


def test_backup_retry_keeps_schedules(ready: "rt_cluster.Context", world: World) -> None:
    """A second attempt starts what ran before the first one, also when everything is stopped now."""
    path = ready.state_dir / "instigators.json"
    rt_state.write_private(path, json.dumps([item for item in world.instigators if item["kind"] == "schedule"]))
    before = path.read_text()
    world.instigators = [item | {"status": "STOPPED"} for item in world.instigators]
    set_state(ready, phase="backup_started")
    rt_backup.backup(ready)
    assert world.running() == ["chain_schedule"]
    assert path.read_text() == before


def test_failed_backup_starts_schedules(ready: "rt_cluster.Context", world: World) -> None:
    """A failure in between starts the schedules again, and a second attempt finishes."""
    before = world.running()
    world.offsite_result = "Failed"
    with pytest.raises(rt_cluster.StepError, match="failed"):
        rt_backup.backup(ready)
    assert world.running() == before
    assert ready.store.load().phase == "backup_started"
    world.offsite_result = "Complete"
    rt_backup.backup(ready)
    assert ready.store.load().phase == "backed_up"
    assert world.running() == before


def test_failed_stop_starts_schedules(ready: "rt_cluster.Context", world: World) -> None:
    """A schedule that stays on stops the backup before T1."""
    before = world.running()
    world.stuck = "run_success_sensor"
    with pytest.raises(rt_cluster.StepError, match="run_success_sensor"):
        rt_backup.backup(ready)
    assert world.running() == before
    assert world.count("probe_stand") == 0


def test_secrets_never_reach_bucket(backed_up: "rt_cluster.Context", world: World) -> None:
    """No object holds a value of secrets.json, and no key names the file."""
    saved = rt_secrets.load_saved((backed_up.state_dir / "secrets.json").read_text())
    encoded = [value.get_secret_value().encode() for item in saved for value in item.data.values()]
    values = [*encoded, *map(base64.b64decode, encoded)]
    objects = world.stores["rt-backup"].objects
    assert values
    assert objects
    assert not [key for key, body in objects.items() if key.startswith("secrets") or any(v in body for v in values)]


@pytest.mark.parametrize("moment", ["on_stand", "on_dump"])
def test_run_during_backup_fails(ready: "rt_cluster.Context", world: World, moment: str) -> None:
    """A run that starts during T1 or during the Job can make the dump differ from T1, so the backup does not count."""
    setattr(world, moment, lambda: world.runs.append("run-late"))
    with pytest.raises(rt_cluster.StepError, match="run-late"):
        rt_backup.backup(ready)
    assert ready.store.load().phase == "backup_started"


def test_run_after_quiet_fails(ready: "rt_cluster.Context", world: World) -> None:
    """A run that starts after the wait and ends before the last check is noticed."""

    def start_late() -> None:
        if world.count("python - active") == 2:
            world.runs.append("run-late")

    world.on_active = start_late
    with pytest.raises(rt_cluster.StepError, match="run-late"):
        rt_backup.backup(ready)


def test_other_data_path_stops_backup(ready: "rt_cluster.Context", world: World) -> None:
    """A catalog on another path stops the backup before it stops a schedule."""
    world.data_path = "s3://other/restore-test/"
    with pytest.raises(rt_dump.DumpError, match="data_path"):
        rt_backup.backup(ready)
    assert world.count("python - stop") == 0


def test_changed_source_stops_backup(ready: "rt_cluster.Context", world: World) -> None:
    """A source that already has the change of the seed stops the backup, because T1 would hold it."""
    world.tables["hr.public.contract"] = {"rows": 3, "checksum": "b"}
    with pytest.raises(rt_cluster.StepError, match="already holds the change"):
        rt_backup.backup(ready)
    assert world.count("python - stop") == world.count("probe_stand") == 0
    assert world.stores["rt-backup"].objects == {}


def test_failed_query_stops_backup(ready: "rt_cluster.Context", world: World) -> None:
    """An SQL error of psql, which exits with 0, ends the stand."""
    world.sql_errors["marquez"] = 'ERROR:  relation "jobs" does not exist'
    with pytest.raises(rt_cluster.StepError, match="marquez"):
        rt_backup.backup(ready)


def test_empty_layer_stops_backup(ready: "rt_cluster.Context", world: World) -> None:
    """A stand without rows in Gold is no T1."""
    world.tables["lake.gold.contract"]["rows"] = 0
    with pytest.raises(rt_stand.StandError, match=re.escape("lake.gold.")):
        rt_backup.backup(ready)
    assert not (ready.state_dir / "stand-t1.json").exists()


@pytest.mark.parametrize("name", ["zitadel-service-accounts-kind.secrets", "viewer.secrets"])
def test_missing_login_file_stops_backup(ready: "rt_cluster.Context", world: World, name: str) -> None:
    """Without a file that the restore needs, nothing starts."""
    (ready.state_dir / name).unlink()
    with pytest.raises(rt_cluster.StepError, match=re.escape(name)):
        rt_backup.backup(ready)
    assert world.count("python - stop") == 0


def test_missing_zitadel_secret_fails_backup(ready: "rt_cluster.Context", world: World) -> None:
    """A Secret that the restore needs stops the backup, and one that no install makes does not."""
    assert "srdp-openmetadata" not in world.secrets
    del world.secrets["login-client"]
    with pytest.raises(rt_secrets.SecretsError, match="login-client"):
        rt_backup.backup(ready)
    assert not (ready.state_dir / "secrets.json").exists()


def test_chain_waits_for_active_run(ready: "rt_cluster.Context", world: World) -> None:
    """The chain starts only after the count of active runs is 0."""
    world.active = [1, 0]
    rt_platform.run_chain(ready)
    active = [number for number, event in enumerate(world.events) if "python - active" in event]
    assert len(active) == 2
    assert active[-1] < world.index("prod-hr-chain")


def test_endless_run_stops_the_wait(ready: "rt_cluster.Context", world: World) -> None:
    """A run that never ends stops the wait with an error, and no chain starts."""
    world.active = [1] * 10_000
    with pytest.raises(rt_cluster.StepError, match="1 active"):
        rt_platform.run_chain(ready)
    assert world.count("prod-hr-chain") == 0


def test_up_waits_before_the_chain(ctx: "rt_cluster.Context", world: World) -> None:
    rt_phases.up(ctx, "0.1.0-rc.8", "")
    assert in_order(world, "python - active", "prod-hr-chain")


def test_lose_stops_schedules(backed_up: "rt_cluster.Context", world: World) -> None:
    """The first loss stops the schedules before the change, and keeps the list of the backup."""
    path = backed_up.state_dir / "instigators.json"
    before = path.read_text()
    world.instigators.append(world.instigators[0] | {"name": "later", "id": "later"})
    rt_backup.lose(backed_up)
    order = ("python - stop", "sleep 30", "seed mutate-fte", "prod-hr-chain", "probe_stand", "tofu platform destroy")
    assert in_order(world, *order)
    assert world.running() == []
    assert path.read_text() == before


def test_lose_ends_in_lost(backed_up: "rt_cluster.Context", world: World) -> None:
    """The cluster and the data bucket are gone, and T2 holds the change of after the backup."""
    rt_backup.lose(backed_up)
    state = backed_up.store.load()
    assert (state.phase, state.mutated) == ("lost", True)
    assert "platform" not in world.tofu
    assert "rt-lake" in world.emptied
    assert "rt-backup" not in world.emptied
    stamps = state.stamps
    assert stamps["backup_ended"] < stamps["lost_at"] <= stamps["cleanup_started"] <= stamps["cleanup_ended"]
    t1, t2 = (
        rt_stand.Stand.model_validate_json((backed_up.state_dir / f"stand-t{number}.json").read_text())
        for number in (1, 2)
    )
    assert [item.table for item in rt_stand.loss(t1, t2)] == ["hr.public.contract", "lake.gold.contract"]


def test_lose_mutates_once(backed_up: "rt_cluster.Context", world: World) -> None:
    """A second attempt after the change runs the chain and not the seed."""
    set_state(backed_up, phase="lose_started", mutated=True)
    rt_backup.lose(backed_up)
    assert world.count("seed mutate-fte") == 0
    assert world.count("prod-hr-chain") == 1


def test_failed_chain_keeps_the_change(backed_up: "rt_cluster.Context", world: World) -> None:
    """A failed chain destroys nothing, and the next attempt does not repeat the change."""
    chain = next(event for event in chain_events(backed_up))
    world.failures[chain] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_backup.lose(backed_up)
    state = backed_up.store.load()
    assert (state.phase, state.mutated, "lost_at" in state.stamps) == ("lose_started", True, False)
    assert world.count("tofu platform destroy") == 0
    rt_backup.lose(backed_up)
    assert world.count("seed mutate-fte") == 1
    assert backed_up.store.load().phase == "lost"


def chain_events(ctx: "rt_cluster.Context") -> list[str]:
    """Return the event of the recipe that runs the chain."""
    justfile = str(REPO_ROOT / "Justfile")
    return [shlex.join(("just", "--justfile", justfile, f"kubeconfig={rt_cluster.kubeconfig(ctx)}", "prod-hr-chain"))]


def test_lost_seed_answer_is_recovered(backed_up: "rt_cluster.Context", world: World) -> None:
    """When the change arrived but its answer did not, the next attempt skips the seed and goes on."""
    world.lost_answers = ["seed mutate-fte"]
    with pytest.raises(rt_shell.ShellError):
        rt_backup.lose(backed_up)
    assert not backed_up.store.load().mutated
    rt_backup.lose(backed_up)
    assert world.count("seed mutate-fte") == 1
    state = backed_up.store.load()
    assert (state.phase, state.mutated) == ("lost", True)


def test_change_query_follows_the_seed() -> None:
    """The query looks for the contract and the value that the seed writes."""
    assert f"contract_id = '{seed_source.MUTATION_CONTRACT_ID}'" in rt_backup.CHANGED_QUERY
    assert f"fte = {seed_source.MUTATION_FTE_AFTER}" in rt_backup.CHANGED_QUERY


def test_odd_source_stops_lose(backed_up: "rt_cluster.Context", world: World) -> None:
    """A source without the demo contract stops the loss."""
    world.sql_errors["hr"] = ""
    with pytest.raises(rt_cluster.StepError, match="contract"):
        rt_backup.lose(backed_up)
    assert world.count("seed mutate-fte") == world.count("destroy") == 0


def test_seed_is_not_repeated(backed_up: "rt_cluster.Context", world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A lost connection during the change is an error at once, because the change can have run."""
    run = backed_up.shell.run
    tries: list[str] = []

    def lost(call: "rt_shell.Call") -> str:
        if "mutate-fte" in call.argv:
            tries.append("seed")
            raise rt_shell.ShellError(rt_cluster.LOST_CONNECTION[0])
        return run(call)

    monkeypatch.setattr(backed_up.shell, "run", lost)
    with pytest.raises(rt_shell.ShellError):
        rt_backup.lose(backed_up)
    assert tries == ["seed"]
    assert not backed_up.store.load().mutated


def test_second_lose_keeps_t2(backed_up: "rt_cluster.Context", world: World) -> None:
    """A loss after a restore changes no data and no T2, and the next check compares again."""
    rt_backup.lose(backed_up)
    first = backed_up.store.load().stamps
    t2 = (backed_up.state_dir / "stand-t2.json").read_text()
    rt_cluster.build_cluster(backed_up)
    set_state(backed_up, phase="explored", compared=True)
    world.events.clear()
    world.slept += 3600
    rt_backup.lose(backed_up)
    assert [world.count(text) for text in ("mutate-fte", "prod-hr-chain", "probe_stand")] == [0, 0, 0]
    state = backed_up.store.load()
    assert (state.phase, state.compared) == ("lost", False)
    assert state.stamps["lost_at"] == first["lost_at"]
    assert state.stamps["cleanup_started"] > first["cleanup_ended"]
    assert (backed_up.state_dir / "stand-t2.json").read_text() == t2


def test_lose_waits_for_quota(backed_up: "rt_cluster.Context", world: World) -> None:
    """While GRA11 stays in use, the phase is not `lost`."""
    world.region["instance"].append({"id": "other", "name": "other", "region": "GRA11"})
    world.drop_cluster = lambda: world.clusters.pop("c1", None)
    with pytest.raises(rt_cluster.StepError, match="instance other"):
        rt_backup.lose(backed_up)
    state = backed_up.store.load()
    assert state.phase == "lose_started"
    assert "cleanup_ended" not in state.stamps


def test_lose_forgets_old_cluster(backed_up: "rt_cluster.Context", world: World) -> None:
    """The kubeconfig is gone, so the restore cannot read the old cluster."""
    assert rt_cluster.kubeconfig(backed_up).exists()
    rt_backup.lose(backed_up)
    assert not rt_cluster.kubeconfig(backed_up).exists()


@pytest.mark.parametrize("damage", ["dump", "lake", "size", "secrets.json", "stand-t1.json", "viewer.secrets"])
def test_lose_needs_the_backup(backed_up: "rt_cluster.Context", world: World, damage: str) -> None:
    """Without a usable backup, the loss changes and destroys nothing."""
    objects = world.stores["rt-backup"].objects
    if damage == "dump":
        objects[saved_dump(backed_up)] += b"x"
    elif damage == "lake":
        del objects[saved_file(backed_up, "gold/b.parquet")]
    elif damage == "size":
        objects[saved_file(backed_up, "gold/b.parquet")] += b"x"
    else:
        (backed_up.state_dir / damage).unlink()
    with pytest.raises((rt_cluster.StepError, rt_dump.DumpError)):
        rt_backup.lose(backed_up)
    assert world.count("kubectl") == world.count("destroy") == 0
    assert backed_up.store.load().phase == "backed_up"


@pytest.mark.parametrize("phase", ["up", "backup_started"])
def test_lose_refuses_without_backup(ready: "rt_cluster.Context", world: World, phase: str) -> None:
    set_state(ready, phase=phase)
    with pytest.raises(rt_state.PhaseError):
        rt_backup.lose(ready)
    assert world.events == []


@pytest.mark.parametrize("phase", ["backup_started", "backed_up", "lose_started", "lost"])
def test_down_after_backup_and_loss(backed_up: "rt_cluster.Context", world: World, phase: str) -> None:
    """`down` removes the buckets, the client and the state directory with secrets.json."""
    if phase == "lost":
        rt_backup.lose(backed_up)
    set_state(backed_up, phase=phase)
    rt_phases.down(backed_up)
    assert world.tofu == {}
    assert "rt-backup" in world.emptied
    assert not backed_up.state_dir.exists()


def test_outputs_hold_no_secret(ready: "rt_cluster.Context", world: World) -> None:
    """In a backup and a loss, no argument of a program holds a saved value, and no answer of kubectl is logged."""
    rt_backup.backup(ready)
    rt_backup.lose(ready)
    text = "\n".join(shlex.join(call.argv) for call in world.calls)
    values = rt_secrets.values_of(rt_secrets.load_saved((ready.state_dir / "secrets.json").read_text()))
    assert len(values) > len(world.secrets)
    assert not [value for value in values if value in text]
    assert [call for call in world.calls if "get secret" in " ".join(call.argv)]
    assert not [call for call in world.calls if call.show_output and call.argv[0] == "kubectl"]


# Restore and check


NEW_PATH = "s3://rt-lake-2/restore-test/"
OLD_PATH = "s3://rt-lake/restore-test/"
ZITADEL = ("iam-admin", "iam-admin-pat", "login-client")


@pytest.fixture
def lost(backed_up: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after a loss, where the dump gives back the services of T1."""
    before = {name: dict(table) for name, table in world.tables.items()}
    runs = list(world.runs)
    rt_backup.lose(backed_up)
    world.tables, world.runs = before, runs
    world.lose_everything()
    world.events.clear()
    world.calls.clear()
    return backed_up


@pytest.fixture
def restored(lost: "rt_cluster.Context", world: World) -> "rt_cluster.Context":
    """Return a context after a full restore."""
    rt_restore.restore(lost, "full")
    world.events.clear()
    world.calls.clear()
    return lost


def findings(ctx: "rt_cluster.Context", mode: str = "full") -> dict[str, "rt_report.Finding"]:
    """Return the last finding of each step."""
    return {item.step: item for item in rt_findings.load(rt_findings.findings_file(ctx, mode))}


def report(ctx: "rt_cluster.Context") -> str:
    """Return the report of the run."""
    return rt_findings.report_file(ctx).read_text(encoding="utf-8")


def test_restore_order(lost: "rt_cluster.Context", world: World) -> None:
    """A restore runs its steps in the order of the spec, and changes data_path before the layer `full`."""
    rt_restore.restore(lost, "full")
    order = [
        "tofu platform apply",
        "secret srdp-zitadel",
        "secret srdp-ducklake-s3-writer",
        "put rt-lake-2 restore-test/",
        "zitadel.enabled=false",
        "get svc srdp-traefik",
        f"PUT {ZONE}/record",
        "@ns1.example.test.",
        "values-platform.yaml",
        "prod-demo-accounts",
    ]
    assert in_order(world, *order)
    scripts = [call.stdin for call in world.calls if "psql" in call.argv]
    load = next(number for number, script in enumerate(scripts) if DUMP_BODY in script)
    assert load < scripts.index(rt_dump.UPDATE_DATA_PATH.encode())
    texts = [" ".join(call.argv) for call in world.calls]
    update = next(number for number, call in enumerate(world.calls) if (call.stdin or b"").startswith(b"UPDATE"))
    dns = max(number for number, text in enumerate(texts) if "@ns1.example.test." in text)
    first_sql = next(number for number, call in enumerate(world.calls) if "psql" in call.argv)
    full = next(number for number, text in enumerate(texts) if "values-platform.yaml" in text)
    assert dns < first_sql < update < full
    assert world.data_path == NEW_PATH
    state = lost.store.load()
    assert (state.phase, state.lake_bucket, state.cluster_ids[-1]) == ("restored", "rt-lake", "c2")
    stamps = state.stamps
    assert stamps["lost_at"] < stamps["restore_started"] < stamps["restore_dump"] <= stamps["restore_ended"]


def test_restore_forgets_an_earlier_one(lost: "rt_cluster.Context", world: World) -> None:
    """The times and the comparison of an earlier restore do not count for this one."""
    old = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    names = ("restore_started", "restore_dump", "restore_ended", "check_started", "usable_at")
    stamps = dict.fromkeys(names, old) | lost.store.load().stamps
    set_state(lost, stamps=stamps, compared=True)
    world.failures["tofu platform apply"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_restore.restore(lost, "full")
    state = lost.store.load()
    assert set(names) & state.stamps.keys() == {"restore_started"}
    assert state.stamps["restore_started"] > old
    assert "lost_at" in state.stamps
    assert not state.compared


def test_restore_uses_new_s3_keys(lost: "rt_cluster.Context", world: World) -> None:
    """The S3 Secrets hold the keys of the new bucket, also when secrets.json has an old one."""
    path = lost.state_dir / "secrets.json"
    saved = json.loads(path.read_text())
    old = {"name": "srdp-ducklake-s3-writer", "type": "Opaque", "data": {"secret": base64.b64encode(b"old").decode()}}
    rt_state.write_private(path, json.dumps([*saved, old]))
    rt_restore.restore(lost, "full")
    for role in ("writer", "reader"):
        secret = world.secrets[f"srdp-ducklake-s3-{role}"]["secret"]
        assert base64.b64decode(secret) == f"{role}-secret-2".encode()
    assert world.count("secret srdp-ducklake-s3-writer") == 1


def test_nightly_key_comes_from_tofu(ctx: "rt_cluster.Context", world: World) -> None:
    """`up` and a restore put the key of the backup bucket in the Secret of the CronJob, and no backup saves it."""
    rt_phases.up(ctx, "0.1.0-rc.8", "network")
    expected = {"key-id": b"nightly-id-1", "secret": b"backup-secret-2"}
    applied = [
        item
        for call in world.calls
        if "apply --server-side" in " ".join(call.argv) and call.stdin
        for item in yaml.safe_load_all(call.stdin)
        if item["metadata"]["name"] == "srdp-backup-s3-writer"
    ]
    assert [{key: base64.b64decode(value) for key, value in item["data"].items()} for item in applied] == [expected]
    assert "srdp-backup-s3-writer" in rt_secrets.S3_SECRETS


def test_restore_gives_back_the_nightly_key(lost: "rt_cluster.Context", world: World) -> None:
    """The Secret of the CronJob is there before the layer `full` needs it."""
    rt_restore.restore(lost, "full")
    data = world.secrets["srdp-backup-s3-writer"]
    assert {key: base64.b64decode(value) for key, value in data.items()} == {
        "key-id": b"nightly-id-1",
        "secret": b"backup-secret-2",
    }
    assert in_order(world, "secret srdp-backup-s3-writer", "values-platform.yaml")


def test_restore_gives_back_saved_secrets(lost: "rt_cluster.Context", world: World) -> None:
    """Every saved Secret is in the cluster with its old value before helm runs."""
    saved = {item["name"]: item["data"] for item in json.loads((lost.state_dir / "secrets.json").read_text())}
    rt_restore.restore(lost, "full")
    assert {name: world.secrets[name] for name in saved} == saved
    assert set(ZITADEL) <= saved.keys()
    first_helm = world.index("helm upgrade")
    assert max(world.index(f"secret {name}") for name in saved) < first_helm


def test_restore_generates_no_secret(lost: "rt_cluster.Context", world: World) -> None:
    """No step makes a new value for a Secret, an account, a login client or a test user."""
    rt_restore.restore(lost, "full")
    assert world.count("local_secrets.py") == world.count("rt_login.py ensure") == 0


def test_restored_lake_equals_backup(lost: "rt_cluster.Context", world: World) -> None:
    """The new bucket gets every object of the copy under the prefix of the platform."""
    rt_restore.restore(lost, "full")
    assert world.stores["rt-lake-2"].objects == {
        "restore-test/bronze/a.parquet": b"a1",
        "restore-test/gold/b.parquet": b"b22",
    }
    assert world.stores["rt-lake"].objects == {}


def test_restore_reads_the_backup_folder(lost: "rt_cluster.Context", world: World) -> None:
    """The dump and the data files come from the saved folder, also when a newer backup is there."""
    world.dump_body = DUMP_BODY.replace(b"--\n", b"-- newer\n", 1)
    newer = LoggedStore("newer", [])
    newer.objects = {"restore-test/gold/newer.parquet": b"newer"}
    assert world.write_folder(world.now(), newer) > lost.store.load().backup_folder
    rt_restore.restore(lost, "full")
    assert "restore-test/gold/newer.parquet" not in world.stores["rt-lake-2"].objects
    assert "restore-test/gold/b.parquet" in world.stores["rt-lake-2"].objects
    loads = [call.stdin for call in world.calls if b"restore-test-loaded" in (call.stdin or b"")]
    assert loads == [rt_dump.load_script(DUMP_BODY)]


def test_load_needs_no_offsite_cronjob(lost: "rt_cluster.Context", world: World) -> None:
    """The layer `database` has no off-site CronJob, so the load only suspends the one of the subchart."""
    seen: list[bool] = []
    load = world.load_dump
    world.load_dump = lambda script: seen.append(world.offsite) or load(script)
    rt_restore.restore(lost, "full")
    assert seen == [False]
    changed = [event for event in world.events if "cronjob" in event and "deployment," not in event]
    assert len(changed) == 3
    assert all("cronjob db-postgresql-primary-pgdumpall" in event for event in changed)


def test_load_waits_for_nightly_job(lost: "rt_cluster.Context", world: World) -> None:
    """The dump loads only when no Job of the CronJob runs, because a dump keeps the databases open."""
    world.nightly = 2
    rt_restore.restore(lost, "full")
    assert world.count("get jobs") == 3
    assert in_order(world, "patch cronjob", "get jobs")
    assert world.databases == set(DATABASES)


def test_endless_nightly_job_stops_load(lost: "rt_cluster.Context", world: World) -> None:
    """A Job of the CronJob that does not end stops the restore before the load."""
    world.nightly = 10_000
    with pytest.raises(rt_cluster.StepError, match="nightly-2"):
        rt_restore.restore(lost, "full")
    assert world.databases == set()
    assert not world.cron_suspended


@pytest.mark.parametrize("before", [False, True])
@pytest.mark.parametrize("loads", [True, False])
def test_cronjob_gets_old_value_back(lost: "rt_cluster.Context", world: World, *, loads: bool, before: bool) -> None:
    """After success and after a failure, the CronJob is suspended only when it was before."""
    world.cron_suspended = before
    world.load_reaches_end = loads
    with contextlib.nullcontext() if loads else pytest.raises(rt_dump.DumpError):
        rt_restore.restore(lost, "full")
    assert world.count("patch cronjob") == 2
    assert world.cron_suspended == before
    assert lost.store.load().cron_suspended is None


def test_retry_after_kill_resumes_cronjob(lost: "rt_cluster.Context", world: World) -> None:
    """A CronJob that a killed attempt left suspended runs again after the next one."""
    world.cron_suspended = True
    set_state(lost, cron_suspended=False)
    rt_restore.restore(lost, "full")
    assert not world.cron_suspended


@pytest.mark.parametrize("damage", ["object", "dump", "used-bucket", "stand-t1.json", "secrets.json"])
def test_unusable_backup_stops_restore(lost: "rt_cluster.Context", world: World, damage: str) -> None:
    """A backup that is not whole, or a new bucket that is not empty, stops the restore before helm."""
    objects = world.stores["rt-backup"].objects
    if damage == "object":
        del objects[saved_file(lost, "gold/b.parquet")]
    elif damage == "dump":
        objects[saved_dump(lost)] += b"x"
    elif damage == "used-bucket":
        world.stores["rt-lake-2"].objects["restore-test/old.parquet"] = b"old"
    else:
        (lost.state_dir / damage).unlink()
    with pytest.raises((rt_cluster.StepError, rt_dump.DumpError)):
        rt_restore.restore(lost, "full")
    assert world.count("helm upgrade") == 0
    # Only the new bucket needs a paid cluster before it can be judged.
    assert world.count("tofu platform apply") == (damage == "used-bucket")


def test_changed_copy_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A copy with other sizes than at the time of the backup stops the restore after the copy too."""
    real = lost.effects.open_store

    def open_store(settings: object) -> LoggedStore:
        if settings.bucket == "rt-lake-2":
            world.stores["rt-backup"].objects[saved_file(lost, "late.parquet")] = b"late"
        return real(settings)

    ctx = lost.model_copy(update={"effects": lost.effects.model_copy(update={"open_store": open_store})})
    with pytest.raises(rt_cluster.StepError, match=re.escape("(3, 9)")):
        rt_restore.restore(ctx, "full")
    assert world.count("helm upgrade") == 0


def test_unknown_dump_error_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """An unknown psql error stops before the layer `full`, and no context line with row data gets out."""
    world.load_errors += 'ERROR:  permission denied\nCONTEXT:  COPY users, line 1: "row-data"\nDETAIL:  row-data\n'
    with pytest.raises(rt_dump.DumpError, match="permission denied") as error:
        rt_restore.restore(lost, "full")
    assert "row-data" not in str(error.value)
    assert "restore-test-lose" in " ".join(error.value.__notes__)
    assert lost.store.load().phase == "restore_started"
    assert world.count("values-platform.yaml") == 0
    assert world.data_path == OLD_PATH
    written = rt_findings.findings_file(lost, "full").read_text()
    assert "permission denied" in written
    assert "row-data" not in written
    world.load_errors = ALLOWED_LOAD_ERRORS
    rt_backup.lose(lost)
    assert lost.store.load().phase == "lost"


def test_many_dump_errors_are_counted(lost: "rt_cluster.Context", world: World) -> None:
    """The error gives the number of unexpected lines and names the first ones, masked."""
    world.load_errors = "".join(f"ERROR:  bad {number} masterkey-value\n" for number in range(50))
    with pytest.raises(rt_dump.DumpError, match="50 unexpected errors") as error:
        rt_restore.restore(lost, "full")
    assert "bad 0 ***" in str(error.value)
    assert "bad 49" not in str(error.value)


def test_cut_load_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A stream that ends early gives no psql error, so the last line of the script has to come back."""
    world.load_reaches_end = False
    with pytest.raises(rt_dump.DumpError, match="end of the dump"):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0


@pytest.mark.parametrize("name", DATABASES)
def test_missing_database_stops_restore(lost: "rt_cluster.Context", world: World, name: str) -> None:
    """Every database of the platform must exist after the load."""
    world.loaded_databases.remove(name)
    with pytest.raises(rt_dump.DumpError, match=name):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0


SEEDED = "hr.public.contract"
COMPARED = "hr en ods uit de dump"


def test_empty_source_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """An `hr` that comes back empty stops the restore before hr-source-seed can fill it with the rows of T1."""
    world.tables[SEEDED] = {"rows": 0, "checksum": "0"}
    with pytest.raises(rt_cluster.StepError, match="1 differences"):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0
    assert world.tables[SEEDED]["rows"] == 0
    found = findings(lost)
    assert not found[COMPARED].ok
    assert found["verschil met T1"].detail == f"{SEEDED}: 0 rows instead of 3"
    assert lost.store.load().phase == "restore_started"


@pytest.mark.parametrize("name", [SEEDED, "ods.public.contract"])
@pytest.mark.parametrize("change", ["rows", "checksum", "missing", "extra"])
def test_changed_dump_table_stops_restore(lost: "rt_cluster.Context", world: World, name: str, change: str) -> None:
    """Each difference in the tables of `hr` and `ods` stops the restore, and the finding names the table."""
    if change == "missing":
        del world.tables[name]
    elif change == "extra":
        name = name.replace("contract", "extra")
        world.tables[name] = {"rows": 1, "checksum": "a"}
    else:
        world.tables[name] = {"rows": 3, "checksum": "a"} | {change: 2 if change == "rows" else "z"}
    with pytest.raises(rt_cluster.StepError, match="1 differences"):
        rt_restore.restore(lost, "full")
    assert findings(lost)["verschil met T1"].detail.startswith(f"{name}: ")
    assert world.count("values-platform.yaml") == 0


def test_compare_runs_before_the_seed(lost: "rt_cluster.Context", world: World) -> None:
    """The comparison of `hr` and `ods` comes after the load and before the layer `full`, and the report names it."""
    rt_restore.restore(lost, "full")
    assert in_order(world, "read tables hr", "read tables ods", "values-platform.yaml")
    assert world.databases == set(DATABASES)
    stamps = lost.store.load().stamps
    assert stamps["restore_dump"] <= stamps["restore_tables"] <= stamps["restore_data_path"]
    assert findings(lost)[COMPARED].ok
    assert "2 tabellen met 6 rijen" in findings(lost)[COMPARED].detail
    rt_check.check(lost)
    assert f"- {COMPARED}: gelukt" in report(lost)


def test_explore_records_empty_source(lost: "rt_cluster.Context", world: World) -> None:
    """The exploring mode records the difference and goes on."""
    world.tables[SEEDED] = {"rows": 0, "checksum": "0"}
    rt_restore.restore(lost, "omit-zitadel-secrets")
    found = findings(lost, "omit-zitadel-secrets")
    assert not found[COMPARED].ok
    assert SEEDED in found["verschil met T1"].detail
    assert world.count("values-platform.yaml") == 1
    assert lost.store.load().phase == "explored"


def test_failed_table_read_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A table that psql cannot read is no equal table."""
    world.sql_errors["ods"] = "ERROR:  could not read block 0"
    with pytest.raises(rt_cluster.StepError, match="could not read block"):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0


ODD_TABLES = (
    "CREATE TABLE contract (id text, fte numeric(5,4), start date, changed timestamptz, naam text, ratio float8)",
    "INSERT INTO contract VALUES ('1', 0.6, '2026-01-02', '2026-07-01 12:00+02', E'a|b\\n\"c\"', 0.1)",
    "INSERT INTO contract VALUES ('2', NULL, NULL, now(), '', 1e-9)",
    'CREATE SCHEMA "Odd schema"',
    """CREATE TABLE "Odd schema"."it's %s|a.b" AS SELECT 1 AS t""",
    "CREATE TABLE leeg (id int)",
)
PSQL_IN_CONTAINER = 'printf "%s" "$1" | PGPASSWORD=pw psql -X -q -A -t -h 127.0.0.1 -U postgres -d "$2"'


def test_psql_reads_tables_like_the_probe(database: psycopg2.extensions.connection, postgres: "Postgres") -> None:
    """The script for psql gives the tables, row counts and checksums of `probe_stand.py`, also for odd names."""
    with database.cursor() as cur:
        for statement in ODD_TABLES:
            cur.execute(statement)
    database.commit()
    name = database.info.dbname
    result = docker("exec", postgres.name, "sh", "-c", PSQL_IN_CONTAINER, "sh", rt_compare.TABLES_SCRIPT, name)
    assert result.stderr == b""
    read = rt_compare.parse_tables("hr", result.stdout.decode().splitlines())
    assert len(read) == 3
    assert {key: table.model_dump() for key, table in read.items()} == probe_stand.read_postgres(database, "hr")


def test_table_sql_follows_the_probe() -> None:
    """The SQL for the list of tables and for the checksum is the SQL of `probe_stand.py`."""
    tree = ast.parse((REPO_ROOT / "spikes/restore-test/probe_stand.py").read_text(encoding="utf-8"))
    texts = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    assert rt_compare.CHECKSUM in texts
    assert rt_compare.TABLES == probe_stand.POSTGRES_TABLES
    assert rt_compare.EMPTY_CHECKSUM == probe_stand.EMPTY_CHECKSUM


def test_second_restore_starts_new_findings(lost: "rt_cluster.Context", world: World) -> None:
    """The report holds only the findings of the last restore, and those of the earlier attempts stay in a file."""

    def lose_again() -> None:
        rt_backup.lose(lost)
        world.secrets, world.databases, world.data_path = {}, set(), OLD_PATH
        world.stores["rt-lake-2"].objects.clear()

    world.load_errors = "ERROR:  first attempt"
    with pytest.raises(rt_dump.DumpError):
        rt_restore.restore(lost, "full")
    path = rt_findings.findings_file(lost, "full")
    first = path.read_text()
    lose_again()
    world.load_errors, world.chain_writes = ALLOWED_LOAD_ERRORS, False
    rt_restore.restore(lost, "full")
    with pytest.raises(rt_cluster.StepError, match="objects"):
        rt_check.check(lost)
    second, old_report = path.read_text(), report(lost)
    lose_again()
    world.chain_writes = True
    rt_restore.restore(lost, "full")
    assert not rt_findings.report_file(lost).exists()
    rt_check.check(lost)
    text = report(lost)
    assert "first attempt" in first
    assert "first attempt" not in text
    assert "mislukt" not in text
    assert text.count("nieuwe run: ") == 1
    folder = path.parent
    assert (folder / "findings-attempt-1.json").read_text() == first
    assert (folder / "findings-attempt-2.json").read_text() == second
    assert (folder / "report-attempt-2.md").read_text() == old_report


def test_second_exploration_starts_new_findings(lost: "rt_cluster.Context", world: World) -> None:
    """The findings of an earlier exploration move aside, and a full restore leaves the last ones in place."""
    rt_restore.restore(lost, "omit-zitadel-secrets")
    path = rt_findings.findings_file(lost, "omit-zitadel-secrets")
    first = path.read_text()
    for mode in ("omit-zitadel-secrets", "full"):
        rt_backup.lose(lost)
        world.secrets, world.databases, world.data_path = {}, set(), OLD_PATH
        rt_restore.restore(lost, mode)
    steps = [item.step for item in rt_findings.load(path)]
    assert len(steps) == len(set(steps))
    assert [item.name for item in sorted(path.parent.iterdir())] == ["findings-attempt-1.json", "findings.json"]
    assert (path.parent / "findings-attempt-1.json").read_text() == first


def test_exploration_keeps_the_report(lost: "rt_cluster.Context") -> None:
    """An exploring restore leaves the report of a full restore in place."""
    path = rt_findings.report_file(lost)
    rt_state.write_private(path, "old")
    rt_restore.restore(lost, "omit-zitadel-secrets")
    assert path.read_text() == "old"


def test_restore_saves_late_volumes(lost: "rt_cluster.Context", world: World) -> None:
    """A volume that the layer `full` adds is in the state for the cleanup."""
    world.on_accounts = lambda: world.pvs.append("v-late")
    rt_restore.restore(lost, "full")
    assert "v-late" in lost.store.load().volume_ids


def test_refused_restore_keeps_findings(restored: "rt_cluster.Context") -> None:
    """A restore that the phase does not allow leaves the findings in place."""
    before = rt_findings.findings_file(restored, "full").read_text()
    with pytest.raises(rt_state.PhaseError):
        rt_restore.restore(restored, "full")
    assert rt_findings.findings_file(restored, "full").read_text() == before


@pytest.mark.parametrize("moment", ["dump", "helm"])
def test_failure_is_recorded_once(lost: "rt_cluster.Context", world: World, moment: str) -> None:
    """A failed restore gives one failed finding, with a long message cut."""
    run = lost.shell.run_split
    script = "values-platform.yaml" if moment == "helm" else "tofu"

    def fail(call: "rt_shell.Call") -> tuple[str, str]:
        if any(script in arg for arg in call.argv):
            raise rt_shell.ShellError("\n".join(f"{number} {'x' * 5000}" for number in range(100)))
        return run(call)

    lost.shell.run_split = fail
    with pytest.raises(rt_shell.ShellError) as error:
        rt_restore.restore(lost, "full")
    failed = [item for item in rt_findings.load(rt_findings.findings_file(lost, "full")) if not item.ok]
    assert [item.step for item in failed] == ["laag full" if moment == "helm" else "herstel tot en met de dump"]
    assert len(failed[0].detail.splitlines()) == 25
    assert "restore-test-lose" in " ".join(error.value.__notes__)


def test_unchanged_data_path_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """The path is read back after the UPDATE, because psql gives no error when no row changes."""
    world.update_works = False
    with pytest.raises(rt_dump.DumpError, match="rt-lake-2"):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0


def test_other_data_path_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A dump of another catalog stops the restore before the UPDATE."""
    world.data_path = "s3://other/restore-test/"
    with pytest.raises(rt_dump.DumpError, match="other"):
        rt_restore.restore(lost, "full")
    assert not [call for call in world.calls if (call.stdin or b"").startswith(b"UPDATE")]


def test_failed_update_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """An SQL error of the UPDATE, which psql exits with 0, is in the message."""
    run = lost.shell.run_split

    def refuse(call: "rt_shell.Call") -> tuple[str, str]:
        answer, error = run(call)
        return answer, "ERROR:  read-only" if (call.stdin or b"").startswith(b"UPDATE") else error

    lost.shell.run_split = refuse
    with pytest.raises(rt_cluster.StepError, match="read-only"):
        rt_restore.restore(lost, "full")
    assert world.count("values-platform.yaml") == 0


@pytest.mark.parametrize("name", ["srdp-zitadel-1", "srdp-setup-1", "srdp-dagster-daemon-1", "marquez-1"])
@pytest.mark.parametrize(("phase", "refused"), [("Running", True), ("Pending", True), ("Succeeded", False)])
def test_other_pod_stops_the_load(
    lost: "rt_cluster.Context", world: World, name: str, phase: str, *, refused: bool
) -> None:
    """No pod that can use a database runs while the dump loads."""
    world.pods.append(pod_item(name, phase=phase))
    if not refused:
        rt_restore.restore(lost, "full")
        return
    with pytest.raises(rt_cluster.StepError, match=name):
        rt_restore.restore(lost, "full")
    assert world.databases == set()


def test_load_waits_for_the_database(lost: "rt_cluster.Context", world: World) -> None:
    """The dump loads after the primary is rolled out and accepts a connection."""
    run = lost.shell.run_split
    refusals = [1, 1]

    def starting(call: "rt_shell.Call") -> tuple[str, str]:
        if call.stdin == b"SELECT 1;" and refusals:
            refusals.pop()
            msg = "psql: error: FATAL:  the database system is starting up"
            raise rt_shell.ShellError(msg)
        return run(call)

    lost.shell.run_split = starting
    rt_restore.restore(lost, "full")
    assert refusals == []
    assert in_order(world, "rollout status statefulset/db-postgresql-primary", '"suspend": true', '"suspend": false')
    assert lost.store.load().cron_suspended is None


def test_dev_vlan_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A network of the new cluster on a VLAN of dev goes at once, and no dump loads."""
    world.vlan = 10
    with pytest.raises(rt_ovh.OvhError, match="VLAN 10"):
        rt_restore.restore(lost, "full")
    assert world.count("delete svc srdp-traefik") == 1
    assert world.databases == set()
    assert lost.store.load().phase == "restore_started"


def test_new_dev_vlan_stops_restore(lost: "rt_cluster.Context", world: World) -> None:
    """A network that dev made between `up` and the restore counts for the VLAN check of the restore."""
    world.dev_networks.append({"id": "pn-e", "name": "dev-new", "vlanId": world.vlan})
    with pytest.raises(rt_ovh.OvhError, match=f"VLAN {world.vlan}"):
        rt_restore.restore(lost, "full")
    assert world.databases == set()


def test_new_account_secret_fails_restore(lost: "rt_cluster.Context", world: World) -> None:
    """New service accounts prove that the old ones are not back, and the saved file stays."""
    path = lost.state_dir / rt_cluster.ACCOUNTS_FILE
    before = path.read_text()
    world.on_accounts = lambda: path.write_text("KEY=new\n")
    with pytest.raises(rt_cluster.StepError, match="service account"):
        rt_restore.restore(lost, "full")
    assert path.read_text() == before


def test_failed_accounts_keep_saved_file(lost: "rt_cluster.Context", world: World) -> None:
    """The saved service accounts stay for the next restore, also when the recipe fails after a change."""
    path = lost.state_dir / rt_cluster.ACCOUNTS_FILE
    before = path.read_text()

    def change() -> None:
        path.write_text("KEY=new\n")
        msg = "the API does not restart"
        raise rt_shell.ShellError(msg)

    world.on_accounts = change
    with pytest.raises(rt_shell.ShellError, match="restart"):
        rt_restore.restore(lost, "full")
    assert path.read_text() == before


@pytest.mark.parametrize("script", [b"SELECT 1;", b"UPDATE", b"--"], ids=["query", "update", "load"])
def test_restore_survives_lost_psql(lost: "rt_cluster.Context", script: bytes) -> None:
    """A psql call that loses the API server runs again."""
    run = lost.shell.run_split
    lost_calls: list[bytes] = []

    def drop(call: "rt_shell.Call") -> tuple[str, str]:
        if "psql" in call.argv and call.stdin.startswith(script) and not lost_calls:
            lost_calls.append(call.stdin)
            msg = "Unable to connect to the server: dial tcp: i/o timeout"
            raise rt_shell.ShellError(msg)
        return run(call)

    lost.shell.run_split = drop
    rt_restore.restore(lost, "full")
    assert len(lost_calls) == 1
    assert lost.store.load().phase == "restored"


def test_restore_starts_no_schedule(restored: "rt_cluster.Context", world: World) -> None:
    """The schedules stay off until the check has compared the stand."""
    assert world.running() == []
    assert restored.store.load().phase == "restored"


def test_omit_mode_records_failures(lost: "rt_cluster.Context", world: World) -> None:
    """Without the Zitadel Secrets the failures become findings, and each Secret is present or absent."""
    login = pod_item("srdp-zitadel-login-1", ready=False, volumes=[{"secret": {"secretName": "login-client"}}])
    login["status"]["containerStatuses"] = [
        {"name": "zitadel-login", "ready": False, "state": {"waiting": {"reason": "ContainerCreating"}}}
    ]
    template = {"spec": {"volumes": [{"secret": {"secretName": "login-client"}}]}}
    script = "kubectl create secret generic iam-admin-pat --from-file=pat"
    writer = {"spec": {"containers": [{"name": "w", "command": ["sh", "-c", script]}]}}
    world.workloads = [
        {"kind": "Deployment", "metadata": {"name": "srdp-zitadel-login"}, "spec": {"template": template}},
        {"kind": "Job", "metadata": {"name": "srdp-zitadel-setup"}, "spec": {"template": writer}},
    ]
    apply = lost.shell.run_split

    def install(call: "rt_shell.Call") -> tuple[str, str]:
        if any("values-platform.yaml" in arg for arg in call.argv):
            world.pods.append(login)
        return apply(call)

    lost.shell.run_split = install
    rt_restore.restore(lost, "omit-zitadel-secrets")
    assert lost.store.load().phase == "explored"
    found = findings(lost, "omit-zitadel-secrets")
    assert not found["prod-demo-accounts"].ok
    assert "iam-admin-pat not found" in found["prod-demo-accounts"].detail
    assert [found[f"Secret {name}"].ok for name in ZITADEL] == [False] * 3
    assert [found[f"Secret {name}"].result for name in ZITADEL] == ["afwezig"] * 3
    assert "Deployment/srdp-zitadel-login" in found["Gebruik van Secret login-client"].detail
    assert "ContainerCreating" in found["Gebruik van Secret login-client"].detail
    assert "Job/srdp-zitadel-setup" in found["Gebruik van Secret iam-admin-pat"].detail
    assert "Job/" not in found["Gebruik van Secret iam-admin"].detail
    pod = found["Pod srdp-zitadel-login-1"]
    assert not pod.ok
    assert "ContainerCreating" in pod.detail
    assert "FailedMount" in pod.detail
    assert not set(ZITADEL) & world.secrets.keys()
    assert not rt_findings.findings_file(lost, "full").exists()


def test_omit_mode_limits_helm(lost: "rt_cluster.Context", world: World) -> None:
    """The layer `full` gets 15 minutes in total, and a failed helm does not stop the exploration."""
    run = lost.shell.run_split

    def fail(call: "rt_shell.Call") -> tuple[str, str]:
        answer = run(call)
        if any("values-platform.yaml" in arg for arg in call.argv):
            msg = "helm timed out"
            raise rt_shell.ShellError(msg)
        return answer

    lost.shell.run_split = fail
    rt_restore.restore(lost, "omit-zitadel-secrets")
    (full,) = [call for call in world.calls if any("values-platform.yaml" in arg for arg in call.argv)]
    assert full.timeout == 900
    found = findings(lost, "omit-zitadel-secrets")
    assert "helm timed out" in found["laag full"].detail
    assert world.count("prod-demo-accounts") == 1
    assert lost.store.load().phase == "explored"


def test_omit_mode_stops_before_the_dump(lost: "rt_cluster.Context", world: World) -> None:
    """A failure up to and including the load of the dump also stops the exploring restore."""
    world.load_reaches_end = False
    with pytest.raises(rt_dump.DumpError):
        rt_restore.restore(lost, "omit-zitadel-secrets")
    assert lost.store.load().phase == "restore_started"


def test_explore_present_secret(lost: "rt_cluster.Context", world: World) -> None:
    """A Secret that the setup Job makes anyway is reported as present."""
    world.on_accounts = lambda: None
    run = lost.shell.run_split

    def create(call: "rt_shell.Call") -> tuple[str, str]:
        if any("values-platform.yaml" in arg for arg in call.argv):
            world.secrets["iam-admin"] = {"key": "eA=="}
        return run(call)

    lost.shell.run_split = create
    rt_restore.restore(lost, "omit-zitadel-secrets")
    found = findings(lost, "omit-zitadel-secrets")
    assert found["Secret iam-admin"].ok
    assert found["Secret iam-admin"].result == "aanwezig"
    assert not found["Secret login-client"].ok


def crashed_pod(**state: object) -> dict[str, object]:
    """Return a pod with one container that restarts."""
    pod = pod_item("api-1", ready=False)
    pod["status"]["containerStatuses"] = [{"name": "api", "ready": False, **state}]
    return pod


def test_pod_problem_names_reason_and_log(lost: "rt_cluster.Context", world: World) -> None:
    """A crashing container gives its exit code and at most 20 masked log lines of the run that failed."""
    ended = {"terminated": {"exitCode": 3, "reason": "Error"}}
    waiting = {"waiting": {"reason": "CrashLoopBackOff", "message": "back-off"}}
    world.pods = [crashed_pod(state=waiting, lastState=ended), pod_item("ok-1"), pod_item("done-1", phase="Succeeded")]
    world.logs = "".join(f"line {number} masterkey-value 203.0.113.9 {'x' * 5000}\n" for number in range(40))
    (found,) = rt_diagnose.pod_problems(lost, ())
    assert found.step == "Pod api-1"
    for text in ("CrashLoopBackOff", "Error", "3"):
        assert text in found.detail
    lines = [line for line in found.detail.splitlines() if line.startswith("line ")]
    assert len(lines) == 20
    assert lines[-1].startswith("line 39 *** *** ")
    assert max(map(len, lines)) <= 400
    call = next(call for call in world.calls if "logs" in call.argv)
    assert {"--previous", "--tail=20"} <= set(call.argv)


def test_running_pod_log_is_the_current_one(lost: "rt_cluster.Context", world: World) -> None:
    """A container that runs without being ready has no earlier run to read."""
    world.pods = [crashed_pod(state={"running": {"startedAt": "2026-12-24T10:00:00Z"}})]
    (found,) = rt_diagnose.pod_problems(lost, ())
    assert "log line" in found.detail
    call = next(call for call in world.calls if "logs" in call.argv)
    assert "--previous" not in call.argv


def failed_pod(name: str, job: str) -> dict[str, object]:
    """Return a pod of a Job that ended with an error."""
    pod = pod_item(name, ready=False, phase="Failed")
    pod["metadata"]["ownerReferences"] = [{"kind": "Job", "name": job}]
    return pod


def job(name: str, result: str, status: str = "True") -> dict[str, object]:
    """Return a Job with one condition."""
    return {"kind": "Job", "metadata": {"name": name}, "status": {"conditions": [{"type": result, "status": status}]}}


def test_retried_job_pod_is_no_problem(lost: "rt_cluster.Context", world: World) -> None:
    """A failed pod counts only while its Job is not complete, and the wait for the pods does not wait for it."""
    world.workloads = [job("done", "Complete"), job("bad", "Failed"), job("busy", "Complete", "False")]
    world.pods = [failed_pod("done-1", "done"), failed_pod("bad-1", "bad"), failed_pod("busy-1", "busy")]
    found = rt_diagnose.pod_problems(lost, rt_diagnose.read_workloads(lost))
    assert [item.step for item in found] == ["Pod bad-1", "Pod busy-1"]
    world.pods = [pod_item("db-postgresql-primary-0"), pod_item("api-1", ready=False)]
    world.pods[1]["metadata"]["ownerReferences"] = [{"kind": "Job", "name": "done"}]
    assert [item.step for item in rt_diagnose.pod_problems(lost, rt_diagnose.read_workloads(lost))] == ["Pod api-1"]


def test_explore_ignores_retried_job_pod(lost: "rt_cluster.Context", world: World) -> None:
    """The exploring mode counts the pods as ready when only a complete Job has a failed pod."""
    world.workloads = [job("done", "Complete")]
    world.pods.append(failed_pod("done-1", "done"))
    rt_restore.restore(lost, "omit-zitadel-secrets")
    found = findings(lost, "omit-zitadel-secrets")
    assert found["pods"].ok
    assert "Pod done-1" not in found


def test_secrets_are_recorded_first(lost: "rt_cluster.Context", world: World) -> None:
    """The presence of the three Secrets is recorded, also when the rest of the diagnosis fails."""
    run = lost.shell.run_split

    def fail(call: "rt_shell.Call") -> tuple[str, str]:
        if "deployment,statefulset,job,cronjob" in call.argv:
            msg = "forbidden"
            raise rt_shell.ShellError(msg)
        return run(call)

    lost.shell.run_split = fail
    rt_restore.restore(lost, "omit-zitadel-secrets")
    found = findings(lost, "omit-zitadel-secrets")
    assert [found[f"Secret {name}"].result for name in ZITADEL] == ["afwezig"] * 3
    assert found["geheimen van Zitadel"].ok
    assert not found["diagnose"].ok
    steps = list(found)
    assert steps.index("Secret iam-admin") < steps.index("diagnose")
    assert world.count("get secret iam-admin iam-admin-pat login-client") == 1


def test_failed_job_is_a_problem(lost: "rt_cluster.Context", world: World) -> None:
    """A Job that ran out of time is reported, because its pods can be gone."""
    condition = {"type": "Failed", "status": "True", "reason": "DeadlineExceeded", "message": "too long"}
    world.workloads = [
        {"kind": "Job", "metadata": {"name": "srdp-zitadel-setup"}, "status": {"conditions": [condition]}},
        {
            "kind": "Job",
            "metadata": {"name": "srdp-setup"},
            "status": {"conditions": [{"type": "Failed", "status": "False"}]},
        },
    ]
    (found,) = rt_diagnose.job_problems(rt_diagnose.read_workloads(lost))
    assert found.step == "Job srdp-zitadel-setup"
    assert "DeadlineExceeded" in found.detail


def test_check_passes(restored: "rt_cluster.Context", world: World) -> None:
    """After the comparison the schedules start, the chain runs, and the platform counts as usable."""
    rt_check.check(restored)
    order = (
        "rollout status",
        "probe_stand",
        "python - start",
        "python - run run-1",
        "prod-hr-chain",
        "prod-oeapi-check",
        "rt_login.py login",
    )
    assert in_order(world, *order)
    state = restored.store.load()
    assert (state.phase, state.compared) == ("checked", True)
    assert state.stamps["restore_ended"] <= state.stamps["usable_at"]
    assert world.running() == ["chain_schedule", "run_success_sensor"]
    assert all(item.ok for item in findings(restored).values())
    assert world.count("rt_login.py ensure") == world.count("local_secrets.py") == 0
    assert rt_findings.report_file(restored).stat().st_mode & 0o777 == 0o600
    assert "Het herstel is geslaagd" in report(restored)


def test_check_compares_before_new_run(restored: "rt_cluster.Context", world: World) -> None:
    """With a difference no schedule starts and no chain runs, and the report names the difference."""
    world.tables["lake.gold.contract"] = {"rows": 2, "checksum": "a"}
    world.tables["ods.public.contract"] = {"rows": 3, "checksum": "z"}
    with pytest.raises(rt_cluster.StepError, match="2 differences"):
        rt_check.check(restored)
    assert world.count("python - start") == world.count("prod-hr-chain") == 0
    state = restored.store.load()
    assert (state.phase, state.compared) == ("check_started", False)
    assert "usable_at" not in state.stamps
    written = rt_findings.findings_file(restored, "full").read_text()
    for text in ("lake.gold.contract: 2 rows instead of 3", "ods.public.contract: checksum differs"):
        assert text in written
        assert text in report(restored)
    assert "niet geslaagd" in report(restored)


def test_report_shows_no_old_stand(restored: "rt_cluster.Context", world: World) -> None:
    """A check that stops before the comparison does not show the stand of an earlier restore."""
    rt_state.write_private(restored.state_dir / rt_check.NOW_FILE, (restored.state_dir / "stand-t1.json").read_text())
    world.failures["kubectl rollout status deployment.apps/api -n srdp --timeout=900s"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_check.check(restored)
    assert "De stand na het herstel is niet gelezen" in report(restored)


def test_long_error_is_cut(restored: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch) -> None:
    """A finding keeps the first and the last lines of an error, without the end of a long line."""

    def refuse(_ctx: object) -> None:
        raise rt_shell.ShellError("\n".join(f"{number} {'x' * 5000}" for number in range(100)))

    monkeypatch.setattr(rt_check, "check_login", refuse)
    with pytest.raises(rt_shell.ShellError):
        rt_check.check(restored)
    lines = findings(restored)["inloggen"].detail.splitlines()
    assert (len(lines), max(map(len, lines))) == (25, 400)
    assert lines[-1].startswith("99 ")


@pytest.mark.parametrize("service", ["runs", "layer"])
def test_lost_service_or_layer_fails_check(restored: "rt_cluster.Context", world: World, service: str) -> None:
    """A run of T1 that is gone, or a layer without rows, fails the check without an ID in the findings."""
    if service == "runs":
        world.runs = ["run-other"]
    else:
        world.tables["lake.platinum.contract"] = {"rows": 0, "checksum": "a"}
    with pytest.raises((rt_cluster.StepError, rt_stand.StandError)):
        rt_check.check(restored)
    assert world.count("python - start") == 0
    text = rt_findings.findings_file(restored, "full").read_text()
    assert "run-1" not in text
    assert "dagster_runs: 2 of 2 IDs are missing" in text or "lake.platinum." in text


def test_check_resume_skips_compare(restored: "rt_cluster.Context", world: World) -> None:
    """A check that already compared goes on without a comparison against data that a run changed."""
    chain = shlex.join(
        ("just", "--justfile", str(REPO_ROOT / "Justfile"), f"kubeconfig={rt_cluster.kubeconfig(restored)}")
    )
    world.failures[f"{chain} prod-hr-chain"] = 1
    with pytest.raises(rt_shell.ShellError):
        rt_check.check(restored)
    state = restored.store.load()
    assert (state.phase, state.compared, "usable_at" in state.stamps) == ("check_started", True, False)
    world.tables["lake.gold.contract"] = {"rows": 9, "checksum": "new"}
    world.events.clear()
    rt_check.check(restored)
    assert world.count("probe_stand") == 0
    assert restored.store.load().phase == "checked"
    text = report(restored)
    assert "| lake.gold | 1 | 3 | 1 | 3 |" in text
    assert "nieuwe run: mislukt" in text
    assert "nieuwe run: gelukt" in text


@pytest.mark.parametrize("other", ["extra", "missing"])
def test_other_schedules_fail_check(restored: "rt_cluster.Context", world: World, other: str) -> None:
    """Exactly the saved schedules and sensors must run, not one more and not one less."""
    if other == "extra":
        world.instigators[2]["status"] = "RUNNING"
    else:
        world.instigators.pop(0)
    with pytest.raises(rt_cluster.StepError, match="optional_sensor" if other == "extra" else "chain_schedule"):
        rt_check.check(restored)
    assert world.count("prod-hr-chain") == 0


def test_unreadable_old_run_fails_check(restored: "rt_cluster.Context", world: World) -> None:
    world.old_runs = {}
    with pytest.raises(rt_shell.ShellError, match="RunNotFoundError"):
        rt_check.check(restored)
    assert not findings(restored)["oude run"].ok


def test_chain_without_new_objects_fails(restored: "rt_cluster.Context", world: World) -> None:
    """A chain that leaves the new bucket as it was did not write to it."""
    world.chain_writes = False
    with pytest.raises(rt_cluster.StepError, match="objects"):
        rt_check.check(restored)
    assert "usable_at" not in restored.store.load().stamps


def test_earlier_objects_do_not_count(restored: "rt_cluster.Context", world: World) -> None:
    """The count before the chain is new, so objects that an earlier attempt added do not count."""
    world.stores["rt-lake-2"].objects["restore-test/gold/earlier.parquet"] = b"x"
    world.chain_writes = False
    with pytest.raises(rt_cluster.StepError, match="3 objects before and 3 after"):
        rt_check.check(restored)


def test_late_run_is_not_the_chain(restored: "rt_cluster.Context", world: World) -> None:
    """The count before the chain waits for a run that a schedule started."""
    world.active, world.chain_writes = [1, 0], False
    objects = world.stores["rt-lake-2"].objects
    world.on_active = lambda: objects.setdefault("restore-test/gold/scheduled.parquet", b"x")
    with pytest.raises(rt_cluster.StepError, match="3 objects before and 3 after"):
        rt_check.check(restored)


def test_failed_second_check_is_not_usable(restored: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch) -> None:
    """A second check drops the `usable_at` of the first one, so its failure cannot show a successful restore."""
    write, written = rt_check.write_private, []

    def refuse(path: Path, content: str) -> None:
        if path.name == "report.md" and not written:
            written.append(path)
            msg = "disk full"
            raise OSError(msg)
        write(path, content)

    monkeypatch.setattr(rt_check, "write_private", refuse)
    with pytest.raises(OSError, match="disk full"):
        rt_check.check(restored)
    assert "usable_at" in restored.store.load().stamps

    def no_login(_ctx: object) -> None:
        msg = "login failed"
        raise rt_shell.ShellError(msg)

    monkeypatch.setattr(rt_check, "check_login", no_login)
    with pytest.raises(rt_shell.ShellError):
        rt_check.check(restored)
    assert "usable_at" not in restored.store.load().stamps
    assert "Het herstel is niet geslaagd" in report(restored)


def test_report_counts_check_attempts(restored: "rt_cluster.Context", world: World) -> None:
    """The report shows how many times the check ran, and the time runs from the first one."""
    world.chain_writes = False
    with pytest.raises(rt_cluster.StepError):
        rt_check.check(restored)
    first = restored.store.load().stamps["check_started"]
    assert "- Aantal pogingen van de controle: 1\n" in report(restored)
    world.chain_writes = True
    world.slept += 600
    rt_check.check(restored)
    assert "- Aantal pogingen van de controle: 2\n" in report(restored)
    stamps = restored.store.load().stamps
    assert stamps["check_started"] == first
    assert (stamps["check_2_started"] - first).total_seconds() >= 600


def test_failed_login_is_not_usable(restored: "rt_cluster.Context", monkeypatch: pytest.MonkeyPatch) -> None:
    """The platform is usable only after the login, and the report still comes."""

    def refuse(_ctx: object) -> None:
        msg = "login failed at 203.0.113.9"
        raise rt_shell.ShellError(msg)

    monkeypatch.setattr(rt_check, "check_login", refuse)
    with pytest.raises(rt_shell.ShellError):
        rt_check.check(restored)
    assert "usable_at" not in restored.store.load().stamps
    assert "login failed at ***" in report(restored)


def test_unreadable_version_keeps_the_report(restored: "rt_cluster.Context", world: World) -> None:
    """A version that cannot be read is unknown and does not fail the check."""
    world.sql_errors["postgres"] = "ERROR:  no"
    rt_check.check(restored)
    text = report(restored)
    assert "| PostgreSQL | onbekend |" in text
    for version in ("0.1.0-rc.8", "v1.35.1", "1.13.20", "v4.11.1", "2.0.0"):
        assert version in text


@pytest.mark.parametrize("phase", ["restore_started", "restored", "explored", "check_started", "checked"])
def test_down_after_restore(lost: "rt_cluster.Context", world: World, phase: str) -> None:
    """`down` removes the new cluster and bucket from every phase of the restore, and the findings stay."""
    mode = "omit-zitadel-secrets" if phase == "explored" else "full"
    if phase == "restore_started":
        world.load_reaches_end = False
        with pytest.raises(rt_dump.DumpError):
            rt_restore.restore(lost, mode)
    else:
        rt_restore.restore(lost, mode)
    if phase in ("check_started", "checked"):
        world.chain_writes = phase == "checked"
        with pytest.raises(rt_cluster.StepError) if phase == "check_started" else contextlib.nullcontext():
            rt_check.check(lost)
    assert lost.store.load().phase == phase
    kept = rt_findings.findings_file(lost, mode)
    before = kept.read_text()
    rt_phases.down(lost)
    assert world.tofu == {}
    assert "rt-lake-2" in world.emptied
    assert not lost.state_dir.exists()
    assert kept.read_text() == before


def test_whole_run_after_exploring(lost: "rt_cluster.Context", world: World) -> None:
    """The measured restore after an exploring one passes, and its report also holds the exploration."""
    rt_restore.restore(lost, "omit-zitadel-secrets")
    first = lost.store.load().stamps["restore_started"]
    rt_backup.lose(lost)
    world.secrets, world.databases, world.data_path = {}, set(), OLD_PATH
    world.slept += 600
    rt_restore.restore(lost, "full")
    rt_check.check(lost)
    state = lost.store.load()
    assert state.phase == "checked"
    assert state.stamps["restore_started"] > first
    text = report(lost)
    assert "geslaagd" in text
    assert "Secret iam-admin-pat: afwezig" in text
    assert "Secret iam-admin-pat: mislukt" not in text


def test_report_holds_no_secret(restored: "rt_cluster.Context") -> None:
    """No saved value, S3 key, project ID or address is in the report, and the names of the Secrets are."""
    saved = rt_secrets.load_saved((restored.state_dir / "secrets.json").read_text())
    path = rt_findings.findings_file(restored, "full")
    restored.shell.hide("v1.35.1")
    leak = "masterkey-value demo-project-1 203.0.113.9 writer-secret-2"
    rt_findings.record(restored, path, rt_report.Finding(step="lek", ok=False, detail=leak))
    rt_check.check(restored)
    for text in (report(restored), path.read_text()):
        assert not [value for value in rt_secrets.values_of(saved) if value in text]
        assert not [value for value in leak.split() if value in text]
        assert "*** *** *** ***" in text
    assert all(item.name in report(restored) for item in saved)
    assert "| Kubernetes | *** |" in report(restored)


def at(hour: int, minute: int, second: int = 0) -> datetime:
    """Return a moment on the day of the run."""
    return datetime(2026, 12, 24, hour, minute, second, tzinfo=UTC)


def made_report(t1: "rt_stand.Stand", **stamps: datetime) -> "rt_report.Report":
    """Return a report where the loss took one changed table and one new table."""
    t2 = with_table(with_table(t1, CONTRACT, rows=5, checksum="b"), "hr.public.contract", checksum="b")
    state = rt_state.RunState(run_id=RUN_ID, version="0.1.0-rc.8", compared=True, stamps=stamps)
    return rt_report.Report(state=state, t1=t1, t2=t2, now=t1, findings=(), versions={})


def test_report_names_times_and_loss(t1: "rt_stand.Stand") -> None:
    """The report gives the recovery times, the lost time and the lost rows per table."""
    text = rt_report.render(
        made_report(
            t1,
            backup_dump=at(10, 0),
            lost_at=at(10, 30),
            cleanup_started=at(10, 31),
            cleanup_ended=at(10, 35, 5),
            restore_started=at(12, 0),
            restore_ended=at(12, 40),
            usable_at=at(12, 50),
        )
    )
    assert "eind van het herstel: 40 min\n" in text
    assert "bruikbaar platform: 50 min\n" in text
    assert "Verloren tijd, van de dump tot het verlies: 30 min\n" in text
    assert "4 min 5 s" in text
    assert f"| {CONTRACT} | 3 | 5 | 2 | ja |" in text
    assert "| hr.public.contract | 3 | 3 | 0 | ja |" in text
    assert "| lake.gold | 1 | 3 | 1 | 3 |" in text
    assert "| dagster_runs | 1 | 1 | 0 |" in text
    assert "Het herstel is geslaagd" in text


def test_report_without_usable_platform(t1: "rt_stand.Stand") -> None:
    """Without `usable_at` the report does not claim success, and a time that is missing is not measured."""
    text = rt_report.render(made_report(t1, restore_started=at(12, 0)))
    assert "niet geslaagd" in text
    assert "Het herstel is geslaagd" not in text
    assert "bruikbaar platform: niet gemeten" in text


def test_report_shows_lines_of_a_finding(t1: "rt_stand.Stand") -> None:
    """The lines of a detail stay in a code block, also with backticks or a pipe in them."""
    found = rt_report.Finding(step="Pod api-1", ok=False, detail="a | b\n```\n# c")
    text = rt_report.render(made_report(t1).model_copy(update={"findings": (found,), "explored": (found,)}))
    assert text.count("- Pod api-1: mislukt\n\n  ````text\n  a | b\n  ```\n  # c\n  ````\n") == 2


def test_failed_psql_hides_row_data(tmp_path: Path) -> None:
    """A failed command with `stderr_lines` shows and logs only the lines that match."""
    shell = rt_shell.Shell(tmp_path / "x.log")
    script = "printf 'ERROR:  bad\\nDETAIL:  row-data\\n' >&2; exit 3"
    call = rt_shell.Call(argv=("bash", "-c", script, "row"), stderr_lines=rt_platform.PSQL_STDERR)
    with pytest.raises(rt_shell.ShellError) as error:
        shell.run(call)
    for text in (str(error.value).split("--- stderr")[1], (tmp_path / "x.log").read_text().split("--- stderr")[1]):
        assert "ERROR:  bad" in text
        assert "row-data" not in text


def test_psql_hides_row_data(built: "rt_cluster.Context", world: World) -> None:
    """Psql only shows error lines, and a lost connection is still recognised."""
    rt_platform.psql(built, "zitadel", b"SELECT 1;")
    pattern = world.calls[-1].stderr_lines
    shown = ("ERROR:  x", "psql: error: x", "error: unable to upgrade connection", *rt_cluster.LOST_CONNECTION[:1])
    assert all(pattern.search(line) for line in shown)
    assert pattern.search("The connection to the server x was refused - did you specify the right host or port?")
    assert not any(pattern.search(line) for line in ("CONTEXT:  COPY a", "DETAIL:  x", "LINE 1: INSERT", "HINT:  x"))


def test_probe_reads_one_run(dagster: FakeDagster, capsys: pytest.CaptureFixture[str]) -> None:
    probe_dagster.main(["run", "run-1"])
    assert capsys.readouterr().out == "SUCCESS\n"
    with pytest.raises(probe_dagster.ProbeError, match="RunNotFoundError"):
        probe_dagster.main(["run", "run-2"])


def just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run just in the repo root."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    command = ["just", *args]
    return subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env)  # noqa: S603


def test_recipes_call_run_py() -> None:
    """Every recipe exists, and a version with shell syntax stays one argument."""
    for name in ("up", "backup", "lose", "restore", "check", "down", "film"):
        recipe = f"restore-test-{name}"
        shown = just("--show", recipe)
        assert shown.returncode == 0, shown.stderr
        assert "spikes/restore-test/run.py" in shown.stdout
    dry = just("--dry-run", "restore-test-up", "0.1.0-rc.8; id")
    assert dry.returncode == 0, dry.stderr
    assert shlex.split(dry.stderr)[-3:] == ["up", "0.1.0-rc.8; id", ""]
    for args, mode in (((), "full"), (("omit-zitadel-secrets",), "omit-zitadel-secrets")):
        dry = just("--dry-run", "restore-test-restore", *args)
        assert shlex.split(dry.stderr)[-2:] == ["restore", mode]


def test_film_recipe() -> None:
    """The part of the video reaches run.py as one argument."""
    dry = just("--dry-run", "restore-test-film", "before; id")
    assert dry.returncode == 0, dry.stderr
    assert shlex.split(dry.stderr)[-2:] == ["film", "before; id"]
    assert "spikes/restore-test/run.py" in just("--show", "restore-test-film").stdout


@pytest.mark.parametrize("recipe", ["_restore-test-bg", "_restore-test-wait"])
def test_background_refuses_other_recipes(tmp_path: Path, recipe: str) -> None:
    """The background recipes only take the recipes of the recovery test."""
    done = just(recipe, "prod-destroy", env={**os.environ, "HOME": str(tmp_path)})
    assert done.returncode == 1
    assert "prod-destroy" in done.stderr


def test_background_run_keeps_its_result(tmp_path: Path) -> None:
    """A run in a unit passes its arguments on, and the wait recipe returns its exit code."""
    stubs = {
        "systemctl": "exit 3",
        "systemd-run": 'while [ "$1" != bash ]; do shift; done; exec "$@"',
        "just": "printf '<%s>' \"$@\"; exit 4",
    }
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in stubs.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    real = shutil.which("just")
    if real is None:
        pytest.skip("needs just")
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([real, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env)  # noqa: S603

    started = run("_restore-test-bg", "restore-test-up", "0.1.0; id", "network")
    assert started.returncode == 0, started.stderr
    done = run("_restore-test-wait", "restore-test-up", "5")
    assert done.returncode == 4
    assert "<restore-test-up><0.1.0; id><network>" in done.stdout
    assert run("_restore-test-bg", "restore-test-film", "before").returncode == 0
    done = run("_restore-test-wait", "restore-test-film", "5")
    assert done.returncode == 4
    assert "<restore-test-film><before>" in done.stdout


def test_wait_reports_a_dead_unit(tmp_path: Path) -> None:
    """A unit that ended without an exit code is an error and not a run that goes on."""
    logs = tmp_path / ".config/platform/restore-test-logs"
    logs.mkdir(parents=True)
    (logs / "restore-test-up.current").write_text("restore-test-up-10")
    systemctl = tmp_path / "systemctl"
    systemctl.write_text('#!/bin/sh\necho "$*" >> "$0.log"\nexit 3\n')
    systemctl.chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    done = just("_restore-test-wait", "restore-test-up", "5", env=env)
    assert done.returncode == 1
    assert "without an exit code" in done.stderr
    assert (tmp_path / "systemctl.log").read_text() == "--user --quiet is-active restore-test-up-10.service\n"


def test_wait_reports_the_exit_code(tmp_path: Path) -> None:
    """The wait recipe returns the exit code of a finished run and shows the end of its log."""
    logs = tmp_path / ".config/platform/restore-test-logs"
    logs.mkdir(parents=True)
    (logs / "restore-test-up.current").write_text("restore-test-up-10")
    for suffix, text in (("end", "25"), ("rc", "3"), ("log", "last line")):
        (logs / f"restore-test-up-10.{suffix}").write_text(text)
    done = just("_restore-test-wait", "restore-test-up", "1", env={**os.environ, "HOME": str(tmp_path)})
    assert done.returncode == 3
    assert "last line" in done.stdout
    assert "duration: 15 s" in done.stdout


QUIET = "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL"


@pytest.fixture
def root_logger_restored() -> Iterator[None]:
    """Remove the handlers that ``run.py`` adds to the root logger, because their stream closes with the test."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in [handler for handler in root.handlers if handler not in handlers]:
        root.removeHandler(handler)
    root.setLevel(level)


@pytest.mark.usefixtures("root_logger_restored")
def test_cli_masks_unexpected_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An error with a project ID reaches the terminal masked, with exit code 1."""
    config = tmp_path / ".config/platform"
    config.mkdir(parents=True)
    write_settings(config)
    monkeypatch.setenv("HOME", str(tmp_path))

    def broken(_ctx: object) -> None:
        msg = "boom demo-project-1 at 203.0.113.8:443"
        raise ValueError(msg)

    monkeypatch.setattr(run_cli.rt_phases, "down", broken)
    assert run_cli.main(["down"]) == 1
    shown = capsys.readouterr().err
    assert "boom *** at ***:443" in shown
    assert "demo-project-1" not in shown


@pytest.mark.usefixtures("root_logger_restored")
def test_cli_runs_the_film(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The subcommand film hands the part to the recorder, not to another command."""
    config = tmp_path / ".config/platform"
    config.mkdir(parents=True)
    write_settings(config)
    monkeypatch.setenv("HOME", str(tmp_path))
    parts: list[str] = []
    monkeypatch.setattr(run_cli.rt_recording, "film", lambda _ctx, part: parts.append(part))
    monkeypatch.setattr(run_cli.rt_phases, "down", lambda _ctx: parts.append("down"))
    assert run_cli.main(["film", "after"]) == 0
    assert parts == ["after"]


@pytest.mark.usefixtures("root_logger_restored")
@pytest.mark.parametrize("held", [True, False])
def test_lock_lives_as_long_as_the_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, held: bool) -> None:
    """A tofu that outlives its command still refuses the next one, and another program does not."""
    config = tmp_path / ".config/platform"
    config.mkdir(parents=True)
    write_settings(config)
    monkeypatch.setenv("HOME", str(tmp_path))
    pid = tmp_path / "pid"
    child = f"subprocess.Popen(['sleep', '600'], close_fds=False, {QUIET})"
    leave = f"import pathlib, subprocess; pathlib.Path({str(pid)!r}).write_text(str({child}.pid))"
    call = rt_shell.Call(argv=(sys.executable, "-c", leave), hold_lock=held)
    monkeypatch.setattr(run_cli.rt_phases, "down", lambda ctx: ctx.shell.run(call))
    try:
        assert run_cli.main(["down"]) == 0
        refused = pytest.raises(rt_cluster.StepError, match="active") if held else contextlib.nullcontext()
        with refused, run_cli.exclusive(config / "restore-test-logs"):
            pass
    finally:
        os.kill(int(pid.read_text()), signal.SIGKILL)


def test_cli_runs_one_command_at_a_time(tmp_path: Path) -> None:
    """A second command is refused while the first one holds the lock."""
    with run_cli.exclusive(tmp_path), pytest.raises(rt_cluster.StepError, match="active"), run_cli.exclusive(tmp_path):
        pass


@pytest.mark.usefixtures("root_logger_restored")
@pytest.mark.parametrize(
    ("args", "module", "extra"),
    [
        (("backup",), "rt_backup", ()),
        (("lose",), "rt_backup", ()),
        (("restore",), "rt_restore", ("full",)),
        (("restore", "omit-zitadel-secrets"), "rt_restore", ("omit-zitadel-secrets",)),
        (("check",), "rt_check", ()),
    ],
)
def test_cli_runs_the_new_phases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...], module: str, extra: tuple[str, ...]
) -> None:
    """`run.py` passes the context of the run, and the mode of a restore, to the phase."""
    config = tmp_path / ".config/platform"
    config.mkdir(parents=True)
    write_settings(config)
    monkeypatch.setenv("HOME", str(tmp_path))
    seen: list[tuple[object, ...]] = []
    monkeypatch.setattr(getattr(run_cli, module), args[0], lambda ctx, *rest: seen.append((ctx.state_dir, *rest)))
    assert run_cli.main(args) == 0
    assert seen == [(config / "restore-test", *extra)]
