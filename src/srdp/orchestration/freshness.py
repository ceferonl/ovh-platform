# SPDX-License-Identifier: MPL-2.0
"""Freshness checks on the given assets, and the sensor that runs them."""

import warnings
from collections.abc import Sequence
from datetime import timedelta

import dagster as dg

FRESHNESS_LOWER_BOUND = timedelta(minutes=30)
FRESHNESS_SENSOR_NAME = "hr_freshness_sensor"


def make_freshness_checks(assets: Sequence[dg.AssetKey | dg.AssetsDefinition]) -> Sequence[dg.AssetChecksDefinition]:
    """Build the last-update freshness checks of the assets, with severity ERROR.

    Args:
        assets: The assets that must have been updated recently.

    Returns:
        The freshness checks.
    """
    # The factories are superseded by FreshnessPolicy, and pytest turns every warning into an error.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=dg.SupersessionWarning)
        return dg.build_last_update_freshness_checks(
            assets=assets,
            lower_bound_delta=FRESHNESS_LOWER_BOUND,
            severity=dg.AssetCheckSeverity.ERROR,
        )


def make_freshness_sensor(checks: Sequence[dg.AssetChecksDefinition]) -> dg.SensorDefinition:
    """Build the running sensor that evaluates the freshness checks.

    Args:
        checks: The freshness checks.

    Returns:
        The sensor.
    """
    # The factories are superseded by FreshnessPolicy, and pytest turns every warning into an error.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=dg.SupersessionWarning)
        return dg.build_sensor_for_freshness_checks(
            freshness_checks=checks,
            name=FRESHNESS_SENSOR_NAME,
            default_status=dg.DefaultSensorStatus.RUNNING,
        )
