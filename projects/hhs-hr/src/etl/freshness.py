# SPDX-License-Identifier: MPL-2.0
"""Freshness checks on the gold and platinum tables, and the sensor that runs them."""

import warnings
from collections.abc import Sequence
from datetime import timedelta

import dagster as dg

from etl.gold import GOLD_ASSET_KEYS
from etl.platinum import PLATINUM_ASSETS

FRESHNESS_LOWER_BOUND = timedelta(minutes=30)
FRESHNESS_SENSOR_NAME = "hhs_hr_freshness_sensor"

# The factories are superseded by FreshnessPolicy, and pytest turns every warning into an error.
with warnings.catch_warnings():
    warnings.simplefilter("ignore", category=dg.SupersessionWarning)
    FRESHNESS_CHECKS: Sequence[dg.AssetChecksDefinition] = dg.build_last_update_freshness_checks(
        assets=[*GOLD_ASSET_KEYS, *PLATINUM_ASSETS],
        lower_bound_delta=FRESHNESS_LOWER_BOUND,
        severity=dg.AssetCheckSeverity.ERROR,
    )
    hhs_hr_freshness_sensor: dg.SensorDefinition = dg.build_sensor_for_freshness_checks(
        freshness_checks=FRESHNESS_CHECKS,
        name=FRESHNESS_SENSOR_NAME,
        default_status=dg.DefaultSensorStatus.RUNNING,
    )
