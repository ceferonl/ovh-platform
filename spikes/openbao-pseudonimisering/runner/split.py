# SPDX-License-Identifier: MPL-2.0
"""Entry point of the split Gold (#421), in the container of the runner and in that of the analyst.

Usage: ``split.py <phase> [route]``. The phase ``analist`` needs only the password of the analyst.
All logging goes to stderr.
"""

import argparse
import logging
import re
import sys
import traceback
from collections.abc import Callable
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import NamedTuple

import psycopg2
from polars.exceptions import PanicException
from ps_bao import BaoHmac
from ps_checks import check_audit
from ps_places import AUDIT_LOG, LOG_DIR
from ps_results import record_check
from ps_settings import SpikeSettings
from ps_source import apply_changes, load_source, secret_values
from ps_split import SplitError
from ps_split_analyst import judge_reachable, run_analyst
from ps_split_cdc import split_sources
from ps_split_checks import check_split, scan_split_logs
from ps_split_load import SplitLoader, measure_builds, rotate
from ps_split_storage import ROUTES, AnalystSettings, SplitSettings, prepare_storage
from ps_vault import vault_client

logger = logging.getLogger(__name__)

_VAULT_LOG = "openbao.log"
_REQUIRED_LOGS = ("split.log", "analist.log", _VAULT_LOG)
# A line of the core of OpenBao. Compose writes its own warnings to the same file.
_VAULT_LINE = re.compile(r"^\S+ \[(?:INFO|WARN|ERROR)\] +core: ", re.MULTILINE)


class Phase(NamedTuple):
    """One phase: a function that returns False if a check fails, and the targets it accepts."""

    run: Callable[[str], bool]
    targets: tuple[str, ...] = ("",)


def _with_secrets(run: Callable[[SpikeSettings, SplitSettings, str], bool]) -> Callable[[str], bool]:
    """Return ``run`` with the settings of the runner, which it reads at the start of the phase."""
    return lambda target: run(SpikeSettings(), SplitSettings(), target)


def _prepare(spike: SpikeSettings, settings: SplitSettings, _target: str) -> bool:
    prepare_storage(spike, settings)
    return True


def _source(spike: SpikeSettings, _settings: SplitSettings, _target: str) -> bool:
    with closing(psycopg2.connect(spike.source_dsn())) as conn:
        load_source(conn, split_sources()[0])
    return True


def _change(spike: SpikeSettings, _settings: SplitSettings, _target: str) -> bool:
    with closing(psycopg2.connect(spike.source_dsn())) as conn:
        apply_changes(conn, split_sources()[1])
    return True


def _bronze(spike: SpikeSettings, settings: SplitSettings, route: str) -> bool:
    loader = SplitLoader(spike, settings)
    if route == "cdc":
        loader.load_cdc()
    else:
        loader.load_batch()
    return True


def _silver(spike: SpikeSettings, settings: SplitSettings, route: str) -> bool:
    SplitLoader(spike, settings).build_silver(route)
    return True


def _build(spike: SpikeSettings, settings: SplitSettings, route: str) -> bool:
    hmac = BaoHmac(vault_client("kluis"), spike.required("pipeline_token"))
    return measure_builds(SplitLoader(spike, settings), route, hmac)


def _check(spike: SpikeSettings, settings: SplitSettings, _target: str) -> bool:
    # The control of `analyst-network`: a service that is down would also look closed to the analyst.
    reachable = record_check("check", "closed-hosts-reachable", judge_reachable)
    return check_split(spike, SplitLoader(spike, settings)) and reachable


def _rotate(spike: SpikeSettings, settings: SplitSettings, _target: str) -> bool:
    return rotate(SplitLoader(spike, settings), spike)


def _scan_logs(_spike: SpikeSettings, _settings: SplitSettings, _target: str) -> bool:
    outcomes = [
        record_check("scan-logs", "required-logs", partial(_judge_required, LOG_DIR)),
        scan_split_logs(LOG_DIR, AUDIT_LOG, secret_values(*split_sources())),
        check_audit(AUDIT_LOG),
    ]
    return all(outcomes)


def _judge_required(log_dir: Path) -> tuple[bool, dict[str, int]]:
    """Judge whether every required log has content, and whether OpenBao itself wrote a line in the log of the vaults.

    Returns:
        Whether the logs pass, and the bytes per log, 0 if it is missing, with the number of lines of OpenBao.
    """
    logs = {name: log_dir / name for name in _REQUIRED_LOGS}
    sizes = {name: path.stat().st_size if path.exists() else 0 for name, path in logs.items()}
    vault = logs[_VAULT_LOG].read_text(errors="replace") if sizes[_VAULT_LOG] else ""
    found = sizes | {"openbao_lines": len(_VAULT_LINE.findall(vault))}
    return all(found.values()), found


def _analyst(_target: str) -> bool:
    return run_analyst(AnalystSettings())


PHASES = {
    "prepare": Phase(_with_secrets(_prepare)),
    "source": Phase(_with_secrets(_source)),
    "change": Phase(_with_secrets(_change)),
    "bronze": Phase(_with_secrets(_bronze), ROUTES),
    "silver": Phase(_with_secrets(_silver), ROUTES),
    "build": Phase(_with_secrets(_build), ROUTES),
    "check": Phase(_with_secrets(_check)),
    "analist": Phase(_analyst),
    "rotate": Phase(_with_secrets(_rotate)),
    "scan-logs": Phase(_with_secrets(_scan_logs)),
}


def main(argv: list[str]) -> int:
    """Run one phase of the split Gold.

    Args:
        argv: The command line arguments, without the program name.

    Returns:
        The exit code: 1 if a check of the phase fails or the phase stops with an error, else 0.
    """
    parser = argparse.ArgumentParser(description="Split Gold of the pseudonymisation spike")
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("route", nargs="?", default="")
    arguments = parser.parse_args(argv)
    phase = PHASES[arguments.phase]
    if arguments.route not in phase.targets:
        parser.error(f"phase {arguments.phase} takes as route: {', '.join(phase.targets) or 'none'}")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs a line for every request.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        return 0 if phase.run(arguments.route) else 1
    except SplitError as err:
        # Its message holds only a table, a column and a count.
        failure = f"{type(err).__name__} at {_place(err)}: {err}"
    # Every other error stops here, because the traceback of any library can hold a row value or a password.
    # `PanicException` of Polars is no `Exception`.
    except (Exception, PanicException) as err:  # noqa: BLE001
        failure = f"{type(err).__name__} at {_place(err)}"
    # In an `except` block, a log handler that fails would print the traceback of the error.
    logger.error("Phase %s: %s", arguments.phase, failure)
    return 1


def _place(err: BaseException) -> str:
    """Return the file and the line of the spike where ``err`` left the code of the spike."""
    here = Path(__file__).parent
    frames = [frame for frame in traceback.extract_tb(err.__traceback__) if Path(frame.filename).parent == here]
    return f"{Path(frames[-1].filename).name}:{frames[-1].lineno}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
