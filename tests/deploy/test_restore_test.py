"""Check the recovery test (#383) offline, without credentials."""

import base64
import importlib
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
import uuid
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
import psycopg2
import psycopg2.extensions
import pytest
import yaml
from pydantic import SecretStr
from tests.deploy.test_kafka_profile_spike import run_tofu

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


# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
@pytest.mark.xdist_group("tofu")
@pytest.mark.parametrize(("root", "runs"), [(RESTORE_DIR / "access", 1), (RESTORE_DIR, 3)], ids=["access", "bucket"])
def test_tofu_roots_pass(root: Path, runs: int) -> None:
    """Tofu test passes for both restore test roots with mock providers."""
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
    assert result == ["dagster_runs: lost IDs 1"]


def test_lost_service_fails(t1: "rt_stand.Stand") -> None:
    """A service that is gone as a whole gives one difference."""
    now = t1.model_copy(update={"services": {k: v for k, v in t1.services.items() if k != "marquez_jobs"}})
    assert rt_stand.differences(t1, now) == ["marquez_jobs: lost IDs 1"]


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


def test_nightly_dump_is_not_picked() -> None:
    """Only a dump written after the start of the job is picked."""
    start = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    files = {
        "pg_dumpall-2026-12-24-02-00.pgdump": start - timedelta(hours=10),
        "pg_dumpall-2026-12-24-12-01.pgdump": start + timedelta(minutes=1),
    }
    assert rt_dump.pick_dump(files, start) == "pg_dumpall-2026-12-24-12-01.pgdump"
    with pytest.raises(rt_dump.DumpError):
        rt_dump.pick_dump({"pg_dumpall-2026-12-24-02-00.pgdump": start - timedelta(hours=10)}, start)


def test_newest_dump_of_job_is_picked() -> None:
    """With two dumps after the start of the job, the newest one is picked."""
    start = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    files = {"b.pgdump": start + timedelta(minutes=1), "a.pgdump": start + timedelta(minutes=2)}
    assert rt_dump.pick_dump(files, start) == "a.pgdump"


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
    "version": "0.1.0-rc.7",
    "bucket": "rt-bucket",
    "s3_host": "s3.gra.example.test",
    "s3_region": "gra",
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
    assert values["setup"]["image"]["tag"] == "0.1.0-rc.7"
    assert values["zitadel-db"]["backup"]["enabled"] is True
    assert "--certificatesresolvers.le.acme.tlschallenge=true" in values["traefik"]["additionalArguments"]
    for unwanted in ("LOAD_BALANCER_IP", "john@doe.com", "acme.email"):
        assert unwanted not in text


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
