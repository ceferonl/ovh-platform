# SPDX-License-Identifier: MPL-2.0
"""Log the outcomes of the spike as RESULT lines."""

import json
import logging
from typing import Literal

logger = logging.getLogger(__name__)

type Outcome = Literal["ok", "fails", "measured"]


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
