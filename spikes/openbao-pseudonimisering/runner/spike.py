# SPDX-License-Identifier: MPL-2.0
"""Entry point of the OpenBao pseudonymisation spike (#380), in the runner container.

Usage: ``spike.py <phase> [target]``. The phases ``init-klant`` and ``init-kluis`` print secrets on stdout.
All logging goes to stderr.
"""

import argparse
import logging
import sys
from collections.abc import Callable, Mapping
from contextlib import closing
from typing import NamedTuple

import psycopg2
from ps_byok import CASES, run_case
from ps_checks import check_runs, scan_logs
from ps_ingest import postgres_pages
from ps_load import RunLoader, load_changes, measure_loads, treatment_of
from ps_measure import measure
from ps_places import AUDIT_LOG, LOG_DIR
from ps_settings import ENV_PREFIX, SpikeSettings
from ps_source import apply_changes, build_changes, build_source, load_source, secret_values
from ps_vault import init_klant, init_kluis, unseal_klant, vault_client


class Phase(NamedTuple):
    """One phase: a function that returns False if a check fails, and the targets it accepts."""

    run: Callable[[SpikeSettings, str], bool]
    targets: tuple[str, ...] = ("",)


def print_secrets(secrets: Mapping[str, str]) -> None:
    """Write one line ``OPENBAO_SPIKE_<name>=<value>`` per secret to stdout."""
    sys.stdout.writelines(f"{ENV_PREFIX}{name}={value}\n" for name, value in secrets.items())


def _init_klant(_settings: SpikeSettings, _target: str) -> bool:
    print_secrets(init_klant(vault_client("klantkluis")))
    return True


def _unseal_klant(settings: SpikeSettings, _target: str) -> bool:
    unseal_klant(vault_client("klantkluis"), settings.required("klant_unseal_key"))
    return True


def _init_kluis(_settings: SpikeSettings, _target: str) -> bool:
    print_secrets(init_kluis(vault_client("kluis")))
    return True


def _source(settings: SpikeSettings, _target: str) -> bool:
    with closing(psycopg2.connect(settings.source_dsn())) as conn:
        load_source(conn, build_source())
    return True


def _change(settings: SpikeSettings, _target: str) -> bool:
    with closing(psycopg2.connect(settings.source_dsn())) as conn:
        apply_changes(conn, build_changes())
    return True


def _load(settings: SpikeSettings, run: str) -> bool:
    return measure_loads(RunLoader(settings), run, postgres_pages(settings.source_dsn()), treatment_of(run, settings))


def _load_again(settings: SpikeSettings, run: str) -> bool:
    return load_changes(RunLoader(settings), run, postgres_pages(settings.source_dsn()), treatment_of(run, settings))


def _check(settings: SpikeSettings, _target: str) -> bool:
    return check_runs(settings)


def _scan_logs(_settings: SpikeSettings, _target: str) -> bool:
    return scan_logs(LOG_DIR, AUDIT_LOG, secret_values(build_source(), build_changes()))


def _measure(settings: SpikeSettings, _target: str) -> bool:
    return measure(settings)


_LOADED_RUNS = ("bron", "pseudo")
PHASES = {
    "init-klant": Phase(_init_klant),
    "unseal-klant": Phase(_unseal_klant),
    "init-kluis": Phase(_init_kluis),
    "source": Phase(_source),
    "load": Phase(_load, _LOADED_RUNS),
    "change": Phase(_change),
    "load-again": Phase(_load_again, _LOADED_RUNS),
    "check": Phase(_check),
    "measure": Phase(_measure),
    "byok": Phase(run_case, tuple(CASES)),
    "scan-logs": Phase(_scan_logs),
}


def main(argv: list[str]) -> int:
    """Run one phase of the spike.

    Args:
        argv: The command line arguments, without the program name.

    Returns:
        The exit code: 1 if a check of the phase fails, else 0.
    """
    parser = argparse.ArgumentParser(description="OpenBao pseudonymisation spike")
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("target", nargs="?", default="")
    arguments = parser.parse_args(argv)
    phase = PHASES[arguments.phase]
    if arguments.target not in phase.targets:
        parser.error(f"phase {arguments.phase} takes as target: {', '.join(phase.targets) or 'none'}")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    # httpx logs a line for every request.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return 0 if phase.run(SpikeSettings(), arguments.target) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
