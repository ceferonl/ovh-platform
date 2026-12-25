# SPDX-License-Identifier: MPL-2.0
"""Compute HMACs in batches with the transit engine of OpenBao."""

import base64
from collections.abc import Sequence
from http import HTTPStatus

import httpx
from ps_treatment import HmacError
from pydantic import BaseModel, ValidationError

KEY_NAME = "hr-pseudoniem"
KEY_VERSION = 1
DEFAULT_BATCH = 400
_PATH = f"transit/hmac/{KEY_NAME}"
_DIGEST_BYTES = 32


class _Result(BaseModel):
    hmac: str = ""
    error: str | None = None


class _Data(BaseModel):
    batch_results: list[_Result]


class _Reply(BaseModel):
    data: _Data


class BaoHmac:
    """HMAC with one version of the key ``KEY_NAME``."""

    def __init__(
        self, http: httpx.Client, token: str, batch_size: int = DEFAULT_BATCH, key_version: int = KEY_VERSION
    ) -> None:
        """Store the client, the token and the settings of a request.

        Args:
            http: Client with the ``/v1/`` URL of OpenBao as ``base_url``.
            token: OpenBao token that may use the key.
            batch_size: Maximum number of values in one request.
            key_version: Version of the key, for the request and the reply.
        """
        self._http = http
        self._token = token
        self._batch_size = batch_size
        self._key_version = key_version

    def __call__(self, values: Sequence[str]) -> list[bytes]:
        """Return one digest for each value, in order.

        Args:
            values: The HMAC inputs.

        Returns:
            The digests.

        Raises:
            HmacError: If a request or a value fails. The reason holds no input, token or reply text.
        """
        digests: list[bytes] = []
        for start in range(0, len(values), self._batch_size):
            batch = values[start : start + self._batch_size]
            results = self._post(batch, total=len(values))
            failed = tuple(start + index for index, result in enumerate(results) if result.error is not None)
            if failed:
                reason = "item error"
                raise HmacError(reason, failed)
            prefix = f"vault:v{self._key_version}:"
            digests += [_digest(result.hmac, prefix, total=len(values)) for result in results]
        return digests

    def _post(self, batch: Sequence[str], total: int) -> list[_Result]:
        """Send one batch. A reply with item errors is returned, also with status 400."""
        body = {
            "key_version": self._key_version,
            "batch_input": [{"input": base64.b64encode(value.encode()).decode()} for value in batch],
        }
        try:
            response = self._http.post(_PATH, json=body, headers={"X-Vault-Token": self._token})
        except httpx.HTTPError as err:
            # The message of httpx can hold the token header or reply bytes.
            raise _call_error(type(err).__name__, total) from None
        status = response.status_code
        if status not in (HTTPStatus.OK, HTTPStatus.BAD_REQUEST):
            reason = f"HTTP {status}"
            raise _call_error(reason, total)
        try:
            results = _Reply.model_validate_json(response.content).data.batch_results
        except ValidationError:
            # The validation error holds the reply.
            reason = "invalid reply" if status == HTTPStatus.OK else f"HTTP {status}"
            raise _call_error(reason, total) from None
        if len(results) != len(batch):
            reason = f"expected {len(batch)} results, got {len(results)}"
            raise _call_error(reason, total)
        if status != HTTPStatus.OK and all(result.error is None for result in results):
            reason = f"HTTP {status}"
            raise _call_error(reason, total)
        return results


def _call_error(reason: str, total: int) -> HmacError:
    """Return the error of a failed call, which fails all offered values."""
    return HmacError(reason, tuple(range(total)))


def _digest(signed: str, prefix: str, total: int) -> bytes:
    """Decode ``vault:v<version>:<base64>``."""
    if signed.startswith("vault:v") and not signed.startswith(prefix):
        reason = "unexpected key version"
        raise _call_error(reason, total)
    try:
        digest = base64.b64decode(signed.removeprefix(prefix), validate=True)
    except ValueError:
        digest = b""
    if not signed.startswith(prefix) or len(digest) != _DIGEST_BYTES:
        reason = "invalid reply"
        raise _call_error(reason, total)
    return digest
