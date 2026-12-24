"""Check the recovery test (#383) offline, without credentials."""

import importlib
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.deploy.test_kafka_profile_spike import run_tofu

REPO_ROOT = Path(__file__).resolve().parents[2]
RESTORE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "restore-test"

# The rt_* modules import each other by plain name, so the tests use the same names.
sys.path.insert(0, str(REPO_ROOT / "spikes" / "restore-test"))
rt_state = importlib.import_module("rt_state")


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
