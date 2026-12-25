# SPDX-License-Identifier: MPL-2.0
"""Phase order and private state file of the recovery test."""

import os
import tempfile
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict


class Phase(StrEnum):
    """Point the recovery test has reached."""

    NEW = "new"
    UP_STARTED = "up_started"
    UP = "up"
    BACKUP_STARTED = "backup_started"
    BACKED_UP = "backed_up"
    LOSE_STARTED = "lose_started"
    LOST = "lost"
    RESTORE_STARTED = "restore_started"
    RESTORED = "restored"
    EXPLORED = "explored"
    CHECK_STARTED = "check_started"
    CHECKED = "checked"
    DOWN_STARTED = "down_started"


class Command(StrEnum):
    """Step of the recovery test that the operator runs."""

    UP = "up"
    BACKUP = "backup"
    LOSE = "lose"
    RESTORE = "restore"
    CHECK = "check"
    FILM_BEFORE = "film-before"
    FILM_AFTER = "film-after"
    DOWN = "down"


ALLOWED_PHASES: dict[Command, tuple[Phase, ...]] = {
    Command.UP: (Phase.NEW, Phase.UP_STARTED),
    Command.BACKUP: (Phase.UP, Phase.BACKUP_STARTED),
    Command.LOSE: (
        Phase.BACKED_UP,
        Phase.LOSE_STARTED,
        Phase.RESTORE_STARTED,
        Phase.RESTORED,
        Phase.EXPLORED,
        Phase.CHECK_STARTED,
        Phase.CHECKED,
    ),
    Command.RESTORE: (Phase.LOST,),
    Command.CHECK: (Phase.RESTORED, Phase.CHECK_STARTED),
    Command.FILM_BEFORE: (Phase.BACKED_UP,),
    Command.FILM_AFTER: (Phase.CHECKED,),
    Command.DOWN: tuple(Phase),
}


class RunState(BaseModel):
    """State of one recovery test run.

    While `creating` is True, a cluster of the run can exist that the tofu state does not hold.
    `created_id` is the ID of that cluster, when the provider named it.
    `refused_ids` are new clusters that can be of somebody else.
    `cron_suspended` is the suspend value of the dump CronJob from before a restore changed it, until it is back.
    `lake_bucket` is the data bucket of the backup, also after a restore made a new one.
    `backup_folder` is the folder of the backup in the backup bucket, with a closing slash.
    `dump_name`, `lake_objects` and `lake_bytes` come from the manifest in that folder.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    phase: Phase = Phase.NEW
    run_id: str = ""
    version: str = ""
    stamps: dict[str, AwareDatetime] = {}
    creating: bool = False
    created_id: str = ""
    refused_ids: tuple[str, ...] = ()
    cluster_ids: tuple[str, ...] = ()
    volume_ids: tuple[str, ...] = ()
    lb_ips: tuple[str, ...] = ()
    lake_bucket: str = ""
    backup_folder: str = ""
    lake_objects: int = 0
    lake_bytes: int = 0
    dump_name: str = ""
    cron_suspended: bool | None = None
    mutated: bool = False
    compared: bool = False


class PhaseError(RuntimeError):
    """A command does not fit the current phase."""


def require(command: Command, state: RunState) -> None:
    """Check that a command may run in the current phase.

    Args:
        command: The step to run.
        state: The current run state.

    Raises:
        PhaseError: The phase of the state does not allow the command.
    """
    allowed = ALLOWED_PHASES[command]
    if state.phase not in allowed:
        names = ", ".join(allowed)
        msg = f"'{command}' cannot run in phase '{state.phase}'; allowed phases: {names}"
        raise PhaseError(msg)


def is_first_loss(state: RunState) -> bool:
    """Return True while the state has no `lost_at` stamp."""
    return "lost_at" not in state.stamps


def new_run_id(now: datetime) -> str:
    """Return the run ID for a moment, as month, day, hour and minute."""
    return now.strftime("%m%d%H%M")


def domain(run_id: str) -> str:
    """Return the domain name of a run."""
    return f"rt-{run_id}.stage.hhs.demo-platform.eu"


def write_private(path: Path, content: str) -> None:
    """Replace a file in one step, with mode 600 in a directory with mode 700.

    Args:
        path: The file to write.
        content: The new content.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    # mkstemp creates the file with mode 600.
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    temp = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class StateStore:
    """Read and write the run state in a file that only its owner can read."""

    def __init__(self, path: Path) -> None:
        """Keep the path of the state file."""
        self._path = path

    def load(self) -> RunState:
        """Return the saved state, or a new state when the file does not exist.

        Raises:
            pydantic.ValidationError: The file does not hold a valid state.
        """
        try:
            content = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return RunState()
        return RunState.model_validate_json(content)

    def save(self, state: RunState) -> None:
        """Replace the state file in one step, with mode 600 in a directory with mode 700.

        Args:
            state: The state to save.
        """
        write_private(self._path, state.model_dump_json(indent=2))
