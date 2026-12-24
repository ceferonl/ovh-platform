# SPDX-License-Identifier: MPL-2.0
"""Pure logic of the Lakekeeper authorization spike (#389): masking, verdicts, claims and RESULT lines.

Uses the standard library only.
"""

import base64
import json
import logging
import re
from dataclasses import dataclass
from typing import Literal

logger = logging.getLogger(__name__)

ERROR_LENGTH = 600
PROBE_TEXT_LENGTH = 200
REFUSAL_STATUSES = (403, 404)
HTTP_OK = 200
HTTP_MULTIPLE = 300

# Values that must never reach a log line: bearer and basic credentials, JWTs, S3 signatures and the values of secret keys.
SECRET_PATTERNS = (
    (re.compile(r"((?:Bearer|Basic)\s+)[^\s\"',;\\]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"(X-Amz-Signature[\"']?\s*[=:]\s*[\"']?)[^&\s\"',;]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]*"), "***"),
    # A secret key, then "=" or a quoted value, also with backslash-escaped quotes.
    (
        re.compile(
            r"((?:secret(?:[-_]access[-_]key)?|token|credential)(?:\\*[\"'])?(?:\s*=\s*|(?:\s*:\s*|\s+)\\*[\"']))"
            r"(?:\\*[\"'][^\"'\\]+\\*[\"']|(?<=[\"'])[^\"'\\]+|[^&\s\"',;\\]+)",
            re.IGNORECASE,
        ),
        r"\1***",
    ),
)

Outcome = Literal["works", "works-with-workaround", "fails", "not-reached"]


@dataclass(frozen=True)
class Refusal:
    """What is known about one action that must be refused.

    Attributes:
        engine_refused: Whether the engine failed to do the action.
        engine_text: The rows or the error text of the engine.
        probe: Status and text of the same request by the reader, sent straight to Lakekeeper.
        control: Status of the same request by the writer.
    """

    engine_refused: bool
    engine_text: str
    probe: tuple[int, str]
    control: int


def short(text: str) -> str:
    """Mask secrets in a text and cut it to the maximum length of a detail."""
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text[:ERROR_LENGTH]


def judge_refusal(refusal: Refusal) -> tuple[Outcome, str]:
    """Decide whether a refusal counts as a refusal by Lakekeeper.

    Args:
        refusal: The engine result, the probe and the control.

    Returns:
        The outcome and a detail with the probe, the control status and the engine text.
    """
    status, probe_text = refusal.probe
    refused = refusal.engine_refused and status in REFUSAL_STATUSES and HTTP_OK <= refusal.control < HTTP_MULTIPLE
    facts = f"probe {status}: {short(probe_text)[:PROBE_TEXT_LENGTH]}; control {refusal.control}; engine: "
    detail = facts + short(refusal.engine_text)[: ERROR_LENGTH - len(facts)]
    return ("works" if refused else "fails"), detail


def jwt_claims(token: str) -> dict[str, object]:
    """Read the claims of a JWT without a check of its signature.

    Args:
        token: A JWT in compact form.

    Returns:
        The claims of the payload.

    Raises:
        IndexError: The token has no payload part.
        ValueError: The payload is not a Base64 encoded JSON object.
    """
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    if not isinstance(claims, dict):
        msg = f"JWT payload is a {type(claims).__name__}, not an object"
        raise ValueError(msg)  # noqa: TRY004 - bad token data, not a caller type error
    return claims


def missing_grants(assignments: list[dict[str, str]], expected: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Find the expected grants that the assignments do not hold.

    Args:
        assignments: Assignments of the management API, each with a type and a role or user.
        expected: Pairs of grant type and role or user id.

    Returns:
        The pairs that are missing.
    """
    found = {(entry["type"], entry.get("role") or entry.get("user", "")) for entry in assignments}
    return expected - found


def claim_shape(value: object) -> str:
    """Describe the JSON type and the role names of a role claim."""
    if value is None:
        return "absent"
    if isinstance(value, dict):
        return f"object with keys {sorted(value)}"
    kind = "array" if isinstance(value, list) else "string" if isinstance(value, str) else type(value).__name__
    return f"{kind} {value!r}"


def steps_after(steps: tuple[str, ...], step: str) -> tuple[str, ...]:
    """Return the steps that come after a step."""
    return steps[steps.index(step) + 1 :]


def record(phase: str, step: str, outcome: Outcome, detail: str) -> None:
    """Log one result as a RESULT line with a masked detail."""
    line = {"phase": phase, "step": step, "outcome": outcome, "detail": short(detail)}
    logger.info("RESULT %s", json.dumps(line, ensure_ascii=False))
