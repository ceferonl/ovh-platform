"""Check the recovery test (#383) offline, without credentials."""

import importlib
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.deploy.test_kafka_profile_spike import run_tofu

REPO_ROOT = Path(__file__).resolve().parents[2]
RESTORE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "restore-test"

# The rt_* modules import each other by plain name, so the tests use the same names.
sys.path.insert(0, str(REPO_ROOT / "spikes" / "restore-test"))
rt_state = importlib.import_module("rt_state")
rt_stand = importlib.import_module("rt_stand")
rt_dump = importlib.import_module("rt_dump")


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
