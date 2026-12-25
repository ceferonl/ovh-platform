# SPDX-License-Identifier: MPL-2.0
"""Run one command of the recovery test."""

import argparse
import fcntl
import logging
import sys
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import rt_backup
import rt_check
import rt_phases
import rt_recording
import rt_restore
from rt_cluster import Context, StepError, hide_known
from rt_findings import LOG_DIR
from rt_shell import Shell, load_settings
from rt_state import StateStore

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(".config") / "platform"
STATE_DIR = "restore-test"


class MaskingFormatter(logging.Formatter):
    """Format a log line, also its traceback, without the hidden values of the shell."""

    def __init__(self, clean: Callable[[str], str]) -> None:
        """Keep the function that masks a text."""
        super().__init__("%(asctime)s %(levelname)s %(message)s")
        self._clean = clean

    def format(self, record: logging.LogRecord) -> str:
        """Return the masked line."""
        return self._clean(super().format(record))


@contextmanager
def exclusive(log_dir: Path) -> Generator[int]:
    """Hold the lock that lets only one command run at a time.

    Yields:
        The file descriptor of the lock. The lock lasts until every process that has it is gone.

    Raises:
        StepError: Another command holds the lock.
    """
    log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (log_dir / "lock").open("w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            msg = "another command of the recovery test is active, or a tofu or helm that it left behind"
            raise StepError(msg) from None
        yield file.fileno()


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    """Return the parsed command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="build the platform on a new cluster")
    up.add_argument("version", help="version of the published chart, as X.Y.Z or X.Y.Z-rc.N")
    up.add_argument("stop_after", nargs="?", default="", choices=("", "network"))
    commands.add_parser("backup", help="record the stand and wait for the next backup of the nightly CronJob")
    commands.add_parser("lose", help="change data after the backup and destroy the cluster and the data bucket")
    restore = commands.add_parser("restore", help="restore the platform on a new cluster from the backup")
    restore.add_argument("mode", nargs="?", default="full", choices=("full", "omit-zitadel-secrets"))
    commands.add_parser("check", help="compare the restored platform with the backup, use it and write the report")
    film = commands.add_parser("film", help="film one part of the video of the test")
    film.add_argument("part", choices=("before", "after"))
    commands.add_parser("down", help="remove everything of the run")
    return parser.parse_args(argv)


def _open_context(shell: Shell, config_dir: Path) -> Context:
    """Return the context of the run, with every known secret masked."""
    state_dir = config_dir / STATE_DIR
    ctx = Context(
        settings=load_settings(config_dir),
        shell=shell,
        store=StateStore(state_dir / "state.json"),
        state_dir=state_dir,
        repo_root=REPO_ROOT,
    )
    hide_known(ctx)
    return ctx


def main(argv: Sequence[str]) -> int:
    """Run one command and return the exit code."""
    args = _parse(argv)
    config_dir = Path.home() / CONFIG_DIR
    log_dir = config_dir / LOG_DIR
    shell = Shell(log_dir / f"{args.command}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.log")
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(MaskingFormatter(shell.clean))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    try:
        with exclusive(log_dir) as lock:
            shell.hold(lock)
            ctx = _open_context(shell, config_dir)
            match args.command:
                case "up":
                    rt_phases.up(ctx, args.version, args.stop_after)
                case "backup":
                    rt_backup.backup(ctx)
                case "lose":
                    rt_backup.lose(ctx)
                case "restore":
                    rt_restore.restore(ctx, args.mode)
                case "check":
                    rt_check.check(ctx)
                case "film":
                    rt_recording.film(ctx, args.part)
                case _:
                    rt_phases.down(ctx)
    except Exception:
        logger.exception("restore-test-%s failed.", args.command)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
