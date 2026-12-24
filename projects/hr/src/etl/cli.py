# SPDX-License-Identifier: MPL-2.0
"""Command line of the hr code location: the checks, the OpenMetadata setup and control of the chain."""

import importlib
import logging
import sys
from collections.abc import Sequence

from etl.catalog import HR_CATALOG, HR_EXPECTATION
from etl.location import CODE_LOCATION_NAME
from seed.settings import SourceSettings
from srdp.io.lake import LakeSettings, get_lake_catalog, lineage_namespace
from srdp.lineage.check import check_lineage
from srdp.lineage.sensor import LineageSettings
from srdp.openmetadata.check import check_openmetadata
from srdp.openmetadata.client import OpenMetadataSettings
from srdp.openmetadata.setup import setup_openmetadata
from srdp.orchestration.check import CheckSettings, check_orchestration
from srdp.orchestration.control import CONTROL_COMMANDS, run_command

EXIT_USAGE = 2
USAGE = (
    "usage: etl.cli check-orchestration | check-lineage | openmetadata-setup | check-openmetadata"
    " | schedule on|off | chain\n"
)


def main(argv: Sequence[str]) -> None:
    """Run one command of the hr code location.

    Args:
        argv: ``check-orchestration``, ``check-lineage``, ``openmetadata-setup``, ``check-openmetadata``,
            ``schedule on``, ``schedule off`` or ``chain``.

    Raises:
        SystemExit: Code 1 when the command fails, code 2 on a wrong argument.
    """
    command = tuple(argv)
    if command == ("check-orchestration",):
        check_orchestration(CheckSettings(), CODE_LOCATION_NAME)
    elif command == ("check-lineage",):
        defs = importlib.import_module("etl.definitions").defs
        check_lineage(LineageSettings(), defs, lineage_namespace(LakeSettings().format))
    elif command == ("openmetadata-setup",):
        catalog = get_lake_catalog(LakeSettings())
        setup_openmetadata(OpenMetadataSettings(), catalog, HR_CATALOG, SourceSettings().dsn)
    elif command == ("check-openmetadata",):
        settings = OpenMetadataSettings()
        defs = importlib.import_module("etl.definitions").defs
        check_openmetadata(settings, get_lake_catalog(LakeSettings()), defs, HR_EXPECTATION)
    elif command in CONTROL_COMMANDS:
        run_command(command, CheckSettings(), CODE_LOCATION_NAME)
    else:
        sys.stderr.write(USAGE)
        raise SystemExit(EXIT_USAGE)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
