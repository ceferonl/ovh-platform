# SPDX-License-Identifier: MPL-2.0
"""Command line of the hr code location: the checks, the OpenMetadata setup and control of the chain."""

import importlib
import logging
import sys
from collections.abc import Sequence

from etl.catalog import hr_catalog, hr_expectation
from etl.cdc import cdc_enabled
from etl.location import CODE_LOCATION_NAME
from seed.settings import SourceSettings
from srdp.delivery.check import check_delivery_path, delivery_node_id, print_delivery_count
from srdp.io.lake import LakeSettings, get_lake_catalog, lineage_namespace
from srdp.lineage.check import LineageCheckError, check_lineage
from srdp.lineage.sensor import LineageSettings
from srdp.openmetadata.check import check_openmetadata
from srdp.openmetadata.client import OpenMetadataSettings
from srdp.openmetadata.setup import setup_openmetadata
from srdp.orchestration.check import CheckSettings, OrchestrationCheckError, check_orchestration
from srdp.orchestration.control import CONTROL_COMMANDS, run_command

logger = logging.getLogger(__name__)

EXIT_USAGE = 2
DELIVERIES_ARGS = 3
USAGE = (
    "usage: etl.cli check-orchestration | check-lineage | openmetadata-setup | check-openmetadata"
    " | schedule on|off | chain | check-uc3 [deliveries <ce_id>]\n"
)


def _check_uc3_path() -> None:
    """Follow the lineage from the SFTP dataset of UC3 back to the gold employee dataset."""
    uc3 = importlib.import_module("etl.uc3")
    target = uc3.gold_node(lineage_namespace(LakeSettings().format))
    start = delivery_node_id(uc3.uc3_lineage_settings(), uc3.UC3_ROUTE)
    try:
        check_delivery_path(LineageSettings(), start, target)
    except (OSError, LineageCheckError) as err:
        logger.exception("UC3 lineage check failed")
        raise SystemExit(1) from err


def _count_uc3_deliveries(ce_id: str) -> None:
    """Count the UC3 deliveries of one ``ce_id``."""
    route = importlib.import_module("etl.uc3").UC3_ROUTE
    try:
        print_delivery_count(CheckSettings(), route, ce_id)
    except (OSError, OrchestrationCheckError) as err:
        logger.exception("UC3 delivery count failed")
        raise SystemExit(1) from err


def main(argv: Sequence[str]) -> None:
    """Run one command of the hr code location.

    Args:
        argv: ``check-orchestration``, ``check-lineage``, ``openmetadata-setup``, ``check-openmetadata``,
            ``schedule on``, ``schedule off``, ``chain``, ``check-uc3`` or ``check-uc3 deliveries <ce_id>``.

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
        setup_openmetadata(OpenMetadataSettings(), catalog, hr_catalog(cdc=cdc_enabled()), SourceSettings().dsn)
    elif command == ("check-openmetadata",):
        settings = OpenMetadataSettings()
        defs = importlib.import_module("etl.definitions").defs
        check_openmetadata(settings, get_lake_catalog(LakeSettings()), defs, hr_expectation(cdc=cdc_enabled()))
    elif command == ("check-uc3",):
        _check_uc3_path()
    elif len(command) == DELIVERIES_ARGS and command[:2] == ("check-uc3", "deliveries"):
        _count_uc3_deliveries(command[2])
    elif command in CONTROL_COMMANDS:
        run_command(command, CheckSettings(), CODE_LOCATION_NAME)
    else:
        sys.stderr.write(USAGE)
        raise SystemExit(EXIT_USAGE)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
