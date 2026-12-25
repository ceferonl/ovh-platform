"""CLI entry point: ``python -m srdp.setup`` runs the setup steps and exits.

First the database bootstrap, then the catalog step (see ``srdp.setup.catalog``), then the optional Garage step when
``[setup.garage]`` has ``enabled = true`` (see ``srdp.setup.garage``). The
whole config is validated first, so a bad Garage or Lakekeeper config stops
setup before it changes any database. ``srdp.setup.lakekeeper`` prepares
Lakekeeper later, when that server is up.
"""

import logging
import sys

from srdp.io.lake import LakeSettings
from srdp.setup.bootstrap import SetupSettings, bootstrap_databases
from srdp.setup.catalog import check_catalogs, setup_catalogs
from srdp.setup.config import log_config_error
from srdp.setup.garage import setup_garage
from srdp.setup.lake_locations import LakeLocations, check_lake_locations
from srdp.setup.lakekeeper import (
    check_authz_backend,
    check_garage_step,
    check_lake_format,
    check_lakekeeper_keys,
)
from srdp.setup.volume import VolumeNotWritableError, check_data_dir

logger = logging.getLogger(__name__)


def main() -> None:
    """Validate the setup config, then run the database bootstrap, the catalog step and the Garage step if enabled."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = SetupSettings()
        lake = LakeSettings()
        check_lake_format(lake, settings.lakekeeper, settings.compose_profiles)
        check_garage_step(settings.garage, settings.compose_profiles)
        check_lakekeeper_keys(
            settings.lakekeeper,
            settings.compose_profiles,
            {
                "LAKEKEEPER_ENCRYPTION_KEY": settings.lakekeeper_encryption_key_set,
                "OPENFGA_PRESHARED_KEY": settings.openfga_preshared_key_set,
            },
        )
        check_authz_backend(settings.lakekeeper, settings.lakekeeper_authz_backend)
        check_lake_locations(LakeLocations())
        check_catalogs(settings, lake.format)
    except ValueError as exc:
        log_config_error(logger, exc)
        sys.exit(1)

    try:
        check_data_dir(settings.data_dir)
    except VolumeNotWritableError as error:
        logger.error("%s", error)  # noqa: TRY400 -- the message is the whole diagnosis
        sys.exit(1)

    bootstrap_databases(settings)
    logger.info("Database bootstrap complete.")
    setup_catalogs(settings, lake.format)
    if settings.garage.enabled:
        setup_garage(settings.garage, iceberg=settings.lakekeeper.enabled)
    else:
        logger.info("Skipping the Garage step, [setup.garage] is not enabled.")
    logger.info("Setup complete.")


if __name__ == "__main__":
    main()
