# SPDX-License-Identifier: MPL-2.0
"""Pure functions of the storage access spike (#164): redaction, the prefix cases and their outcome.

Uses the standard library only, so the tests can load this file without boto3 or PyIceberg.
"""

import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

Outcome = Literal["werkt", "werkt met omweg", "faalt"]
Operation = Literal["get", "put", "list"]

KEY_PLACEHOLDER = "<key>"
# An OVHcloud access key id is 32 characters of lowercase hex.
OVH_KEY_ID = re.compile(r"[0-9a-f]{32}")
DENIED_CODES = frozenset({"AccessDenied"})
OPERATIONS: tuple[Operation, ...] = ("get", "put", "list")
S3_FORBIDDEN = re.compile(r"\b403\b|AccessDenied|Forbidden")


@dataclass(frozen=True)
class PrefixCase:
    """One S3 call with the key of one layer on the prefix of a layer.

    An empty ``target_layer`` means the whole bucket, without a prefix.
    """

    key_layer: str
    target_layer: str
    operation: Operation
    allowed: bool


@dataclass(frozen=True)
class Result:
    """Outcome of one case in one part of the spike."""

    part: str
    case: str
    outcome: Outcome
    detail: str


def redact(text: str, key_ids: set[str]) -> str:
    """Replace every known key id and every 32-character lowercase hex string by ``<key>``.

    Args:
        text: The text to log.
        key_ids: Access key ids, or other values, that the text must not show.

    Returns:
        The text without the values.
    """
    for key_id in sorted((key for key in key_ids if key), key=len, reverse=True):
        text = text.replace(key_id, KEY_PLACEHOLDER)
    return OVH_KEY_ID.sub(KEY_PLACEHOLDER, text)


def clip(text: str, key_ids: set[str], limit: int) -> str:
    """Redact the text, put it on one line and cut it to the limit, in that order.

    Redacting first means a key that straddles the limit cannot leave a fragment behind.

    Args:
        text: The text to log.
        key_ids: Access key ids, or other values, that the text must not show.
        limit: The maximum length of the result.

    Returns:
        The redacted text on one line, at most ``limit`` characters long.
    """
    return " ".join(redact(text, key_ids).split())[:limit]


def revoke_clock(revoked_at: str | None, script_start: float) -> tuple[float, bool]:
    """Return the start of the revocation clock in epoch seconds.

    Args:
        revoked_at: The revocation time in epoch seconds, as the rotate recipe exports it.
        script_start: The start of the script in epoch seconds.

    Returns:
        The revocation time and True, or the script start and False when the time is missing or invalid.
    """
    try:
        return float(revoked_at or ""), True
    except ValueError:
        return script_start, False


def layer_policy_expectations(layers: list[str]) -> list[PrefixCase]:
    """Return a case per key layer, target layer and operation.

    Args:
        layers: The layers of the bucket, each with its own key.

    Returns:
        The cases. Only a key on its own layer is allowed.
    """
    return [
        PrefixCase(key_layer=key, target_layer=target, operation=operation, allowed=key == target)
        for key in layers
        for target in layers
        for operation in OPERATIONS
    ]


def case_name(case: PrefixCase) -> str:
    """Return the name of a case, such as ``bronze get silver``."""
    return f"{case.key_layer} {case.operation} {case.target_layer or '<bucket>'}"


def classify(case: PrefixCase, error_code: str | None) -> Result:
    """Compare the outcome of a prefix case with its expectation.

    Args:
        case: The case that ran.
        error_code: The S3 error code, or None when the call succeeded.

    Returns:
        ``werkt`` when the call did what the case expects, else ``faalt``.
    """
    expected = "toegestaan" if case.allowed else "geweigerd"
    if error_code is None:
        outcome: Outcome = "werkt" if case.allowed else "faalt"
        detail = f"toegestaan, verwacht {expected}"
    else:
        outcome = "werkt" if not case.allowed and error_code in DENIED_CODES else "faalt"
        detail = f"geweigerd met {error_code}, verwacht {expected}"
    return Result(part="prefix", case=case_name(case), outcome=outcome, detail=detail)


def classify_isolation(error: str | None) -> Result:
    """Judge the DuckLake read of the silver data with only the bronze key.

    Args:
        error: The error text of the read, or None when the read succeeded.

    Returns:
        ``werkt`` for an S3 403, ``faalt`` for a successful read, and ``faalt`` with
        ``ongeldige meting`` for any other error.
    """
    case = "bronze leest silver (DuckLake)"
    if error is None:
        return Result(part="ducklake", case=case, outcome="faalt", detail="de bronze-sleutel leest de silver-data")
    if S3_FORBIDDEN.search(error):
        return Result(part="ducklake", case=case, outcome="werkt", detail=f"geweigerd: {error}")
    return Result(part="ducklake", case=case, outcome="faalt", detail=f"ongeldige meting: {error}")


def result_line(result: Result) -> str:
    """Return the log line of a result: ``RESULT`` and the result as JSON."""
    return f"RESULT {json.dumps(asdict(result), ensure_ascii=False)}"
