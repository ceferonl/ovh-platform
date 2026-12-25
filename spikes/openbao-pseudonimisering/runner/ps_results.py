# SPDX-License-Identifier: MPL-2.0
"""Log the outcomes of the spike as RESULT lines."""

import json
import logging
from collections.abc import Callable
from typing import Literal

import duckdb
import httpx
import polars as pl
import psycopg2
from ps_treatment import HmacError

logger = logging.getLogger(__name__)

type Outcome = Literal["ok", "fails", "measured"]

_LIBRARY_ERRORS = (duckdb.Error, psycopg2.Error, httpx.HTTPError, pl.exceptions.PolarsError)
_CHECK_ERRORS = (OSError, ValueError, LookupError, HmacError, *_LIBRARY_ERRORS)


def record(phase: str, name: str, outcome: Outcome, detail: object) -> bool:
    """Log one outcome as the word RESULT and a JSON object.

    Args:
        phase: Phase of the spike that found the outcome.
        name: Name of the check or the measurement.
        outcome: ``ok`` or ``fails`` for a check, ``measured`` for a measurement.
        detail: Numbers or text that explain the outcome, without a secret or a source value.

    Returns:
        False if the outcome is ``fails``, else True.
    """
    line = {"phase": phase, "name": name, "outcome": outcome, "detail": detail}
    logger.info("RESULT %s", json.dumps(line, default=str))
    return outcome != "fails"


def record_check(phase: str, name: str, judge: Callable[[], tuple[bool, object]], passed_as: Outcome = "ok") -> bool:
    """Run one check and log its outcome. A check that stops with an error fails.

    Args:
        phase: Phase of the spike that runs the check.
        name: Name of the check.
        judge: Returns whether the check passes, and a detail without a secret or a source value.
        passed_as: The outcome of a check that passes.

    Returns:
        False if the check fails.
    """
    try:
        passed, detail = judge()
    except _CHECK_ERRORS as err:
        # The message can hold a source value or a password.
        passed, detail = False, {"error": type(err).__name__}
    return record(phase, name, passed_as if passed else "fails", detail)
