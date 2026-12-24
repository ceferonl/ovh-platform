# SPDX-License-Identifier: MPL-2.0
"""Command line of the seed generator: ``python -m seed <command>``."""

import argparse
import logging
import sys
from contextlib import closing

import psycopg2
from psycopg2.extensions import connection

from seed import lakehouse, source
from seed.generate import generate
from seed.settings import SourceSettings
from srdp.io.ducklake import DuckLakeSettings

logger = logging.getLogger(__name__)

COMMANDS = (
    "reset",
    "init",
    "init-if-empty",
    "mutate-fte",
    "inject-bad",
    "fix-bad",
    "cdc-demo",
    "cdc-update",
    "cdc-delete",
    "cdc-reset",
)


def main(argv: list[str] | None = None) -> int:
    """Run one seed command against the HR source, or ``cdc-reset`` against DuckLake only.

    Args:
        argv: The arguments without the program name. Read from ``sys.argv`` if not given.

    Returns:
        0 on success, 1 when the source is not in the state the command needs.
    """
    parser = argparse.ArgumentParser(prog="seed", description="Fill the HR source Postgres of the platform.")
    parser.add_argument("command", choices=COMMANDS)
    command = parser.parse_args(argv).command
    if command == "cdc-reset":
        lakehouse.drop_cdc_generation(DuckLakeSettings())
        return 0
    settings = SourceSettings()
    if command == "reset":
        ducklake_settings = DuckLakeSettings()
        lakehouse.drop_pipeline_state()
        lakehouse.drop_schemas(ducklake_settings)
    with closing(psycopg2.connect(settings.dsn.get_secret_value())) as conn:
        try:
            _run(command, conn)
        except source.SourceStateError:
            logger.exception("seed %s failed", command)
            return 1
    return 0


def _run(command: str, conn: connection) -> None:
    """Run the source part of ``command`` on ``conn``."""
    match command:
        case "reset":
            source.drop_tables(conn)
        case "init":
            source.load(conn, generate())
        case "init-if-empty":
            source.load_if_empty(conn, generate())
        case "mutate-fte":
            source.mutate_fte(conn)
        case "inject-bad":
            source.inject_bad(conn)
        case "fix-bad":
            source.fix_bad(conn)
        case "cdc-demo":
            source.cdc_demo(conn)
        case "cdc-update":
            source.cdc_update(conn)
        case "cdc-delete":
            source.cdc_delete(conn)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(main())
