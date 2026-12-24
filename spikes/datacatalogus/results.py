# SPDX-License-Identifier: MPL-2.0
"""RESULT logging of the catalog spike, with redaction of tokens and secrets."""

import json
import logging
import re
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)

Status = Literal["werkt", "werkt met omweg", "faalt", "info"]

DETAIL_LENGTH = 400
BEARER = re.compile(r"(?i)\bBearer\s+[\w.~+/=-]+")
SECRET_PAIR = re.compile(r"(?i)\b(client_secret|password|token|secret)(\"?\s*[=:]\s*\"?)[^\s\"&,;}]+")


class Result(BaseModel):
    """One outcome of the spike."""

    catalog: str
    question: int
    operation: str
    status: Status
    detail: str


def redact(text: str) -> str:
    """Remove bearer tokens and secret values from the text.

    Args:
        text: Text that may hold a token or a client secret.

    Returns:
        The text with each secret value replaced by ``***``.
    """
    return SECRET_PAIR.sub(r"\1\2***", BEARER.sub("Bearer ***", text))


def short(text: str) -> str:
    """Return the text on one line, cut to the detail length."""
    return " ".join(str(text).split())[:DETAIL_LENGTH]


class Recorder:
    """Log the results of one catalog run."""

    def __init__(self, catalog: str) -> None:
        """Store the catalog name that every result carries."""
        self.catalog = catalog

    def __call__(self, question: int, operation: str, status: Status, detail: str = "") -> None:
        """Log one result as a ``RESULT <json>`` line."""
        result = Result(
            catalog=self.catalog,
            question=question,
            operation=operation,
            status=status,
            detail=short(redact(detail)),
        )
        logger.info("RESULT %s", json.dumps(result.model_dump(), ensure_ascii=False))
