# SPDX-License-Identifier: MPL-2.0
"""Rows and WARN check of a quarantine table with the rejected latest versions."""

import dagster as dg
import polars as pl

SUPERSEDED_COLUMN = "superseded"
REJECTED_COUNT_KEY = "rejected"
RUN_ID_COLUMN = "run_id"
CHECK_NAME = "no_rejected_rows"


def quarantine_rows(rejected: pl.DataFrame, run_id: str) -> pl.DataFrame:
    """Keep the rejected rows that are not superseded and add the run id.

    Args:
        rejected: Rejected versions with their rejection rule and `SUPERSEDED_COLUMN`.
        run_id: Id of the run that writes the quarantine table.

    Returns:
        The rows with `SUPERSEDED_COLUMN` false, without that column, with a constant
        `RUN_ID_COLUMN` column of type String.
    """
    current = rejected.filter(~pl.col(SUPERSEDED_COLUMN)).drop(SUPERSEDED_COLUMN)
    return current.with_columns(pl.lit(run_id, dtype=pl.Utf8).alias(RUN_ID_COLUMN))


def rejected_check(quarantined: pl.DataFrame) -> dg.AssetCheckResult:
    """Build the WARN check result of a quarantine table.

    Args:
        quarantined: The quarantined rows.

    Returns:
        A result that passes when there are no rows and otherwise warns without blocking.
    """
    return dg.AssetCheckResult(
        check_name=CHECK_NAME,
        passed=quarantined.height == 0,
        severity=dg.AssetCheckSeverity.WARN,
        metadata={REJECTED_COUNT_KEY: quarantined.height},
    )
