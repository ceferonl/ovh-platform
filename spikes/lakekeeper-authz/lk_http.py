# SPDX-License-Identifier: MPL-2.0
"""JSON calls over HTTP to the servers of the Lakekeeper authorization spike (#389).

Uses the standard library only.
"""

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import lk_results

TIMEOUT = 60
HTTP_OK = 200
HTTP_MULTIPLE = 300


@dataclass(frozen=True)
class Reply:
    """Status and body of one HTTP answer.

    Attributes:
        status: The HTTP status code.
        text: The body. It can hold a token or a secret, so ``repr`` leaves it out.
    """

    status: int
    text: str = field(repr=False)

    @property
    def ok(self) -> bool:
        """Whether the status is 2xx."""
        return HTTP_OK <= self.status < HTTP_MULTIPLE


def send(request: urllib.request.Request) -> Reply:
    """Send a request and return the answer, also for an HTTP error status.

    Args:
        request: The request.

    Returns:
        The answer.

    Raises:
        urllib.error.URLError: The server cannot be reached.
    """
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - fixed URLs of the spike network
            return Reply(response.status, response.read().decode())
    except urllib.error.HTTPError as err:
        return Reply(err.code, err.read().decode())


def call(method: str, url: str, token: str = "", body: dict[str, object] | None = None) -> Reply:
    """Call an API with a JSON body.

    Args:
        method: The HTTP method.
        url: The full URL.
        token: A bearer token, or empty for a call without login.
        body: The JSON body, or None for a call without body.

    Returns:
        The answer.
    """
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    return send(urllib.request.Request(url, data=data, headers=headers, method=method))  # noqa: S310


def checked(reply: Reply, action: str) -> dict[str, object]:
    """Return the JSON object of a successful answer.

    Args:
        reply: The answer.
        action: What the call did, for the error message.

    Returns:
        The body, or an empty object for an empty body.

    Raises:
        RuntimeError: The status is not 2xx, or the body is not a JSON object.
    """
    if not reply.ok:
        msg = f"{action}: HTTP {reply.status} {lk_results.short(reply.text)}"
        raise RuntimeError(msg)
    body = json.loads(reply.text) if reply.text else {}
    if not isinstance(body, dict):
        msg = f"{action}: the body is a {type(body).__name__}, not a JSON object"
        raise RuntimeError(msg)  # noqa: TRY004 - bad server data, not a caller type error
    return body


def objects(value: object) -> list[dict[str, object]]:
    """Return the JSON objects of a JSON array, or an empty list when the value is no array."""
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []
