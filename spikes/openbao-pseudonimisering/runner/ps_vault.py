# SPDX-License-Identifier: MPL-2.0
"""Set up and unseal the two OpenBao servers of the spike."""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http import HTTPStatus

import httpx
from ps_bao import KEY_NAME
from pydantic import BaseModel, ConfigDict, Field

SEAL_KEY = "ontsluit"
_POLL_SECONDS = 0.2
_TIMEOUT_SECONDS = 30


def _policy(*paths: str) -> str:
    return "\n".join(f'path "{path}" {{\n  capabilities = ["update"]\n}}' for path in paths)


PIPELINE_POLICY = _policy(f"transit/hmac/{KEY_NAME}")
SEAL_POLICY = _policy(f"transit/encrypt/{SEAL_KEY}", f"transit/decrypt/{SEAL_KEY}")


class VaultError(RuntimeError):
    """OpenBao refused a call or did not open. The message holds no reply text."""


@dataclass(frozen=True)
class Reply:
    """The answer to one call. The body can hold a secret, so ``repr`` leaves it out."""

    status: int
    body: bytes = field(repr=False)


class _SecretReply(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)


class _ShamirInit(_SecretReply):
    root_token: str
    keys_base64: list[str] = Field(min_length=1)


class _AutoUnsealInit(_SecretReply):
    root_token: str
    recovery_keys_base64: list[str] = Field(min_length=1)


class _Auth(_SecretReply):
    client_token: str
    accessor: str


class _CreatedToken(_SecretReply):
    auth: _Auth


class _TokenData(_SecretReply):
    policies: list[str]


class _TokenLookup(_SecretReply):
    data: _TokenData


def vault_client(host: str) -> httpx.Client:
    """Return a client for the API of the OpenBao server ``host``."""
    return httpx.Client(base_url=f"http://{host}:8200/v1/", timeout=_TIMEOUT_SECONDS)


def call(
    http: httpx.Client, method: str, path: str, token: str | None, payload: Mapping[str, object] | None = None
) -> Reply:
    """Send one request to OpenBao.

    Args:
        http: Client with the ``/v1/`` URL of OpenBao as ``base_url``.
        method: HTTP method.
        path: Path below ``/v1/``.
        token: OpenBao token, or None for a path that needs none.
        payload: JSON body, or None for a request without a body.

    Returns:
        The reply, with any status.

    Raises:
        httpx.TransportError: If no reply arrives.
    """
    headers = {} if token is None else {"X-Vault-Token": token}
    response = http.request(method, path, headers=headers, json=payload)
    return Reply(response.status_code, response.content)


def wait_until_listening(http: httpx.Client, seconds: float = 60) -> bool:
    """Wait until OpenBao answers with any status, also when it is sealed. Return False after ``seconds``."""
    return _wait(http, seconds, lambda _status: True)


def wait_until_open(http: httpx.Client, seconds: float = 30) -> bool:
    """Wait until OpenBao is unsealed and active. Return False after ``seconds``."""
    return _wait(http, seconds, lambda status: status == HTTPStatus.OK)


def init_klant(http: httpx.Client) -> dict[str, str]:
    """Initialise the vault of the customer, with the key that unseals the other vault.

    Args:
        http: Client of an empty ``klantkluis``.

    Returns:
        ``KLANT_TOKEN``, ``KLANT_UNSEAL_KEY``, ``SEAL_TOKEN`` and ``SEAL_ACCESSOR``.

    Raises:
        VaultError: If the vault refuses a call or does not open.
        pydantic.ValidationError: If a reply misses a field.
    """
    _require_listening(http)
    reply = _write(http, "sys/init", None, {"secret_shares": 1, "secret_threshold": 1})
    init = _ShamirInit.model_validate_json(reply.body)
    (unseal_key,) = init.keys_base64
    unseal_klant(http, unseal_key)
    _create_transit_key(http, init.root_token, SEAL_KEY, {})
    seal = _create_token(http, init.root_token, SEAL_POLICY, {"display_name": "seal", "period": "24h"})
    return {
        "KLANT_TOKEN": init.root_token,
        "KLANT_UNSEAL_KEY": unseal_key,
        "SEAL_TOKEN": seal.client_token,
        "SEAL_ACCESSOR": seal.accessor,
    }


def unseal_klant(http: httpx.Client, key: str) -> None:
    """Unseal the vault of the customer.

    Args:
        http: Client of ``klantkluis``.
        key: The unseal key.

    Raises:
        VaultError: If the vault refuses the key or does not open.
    """
    _require_listening(http)
    _write(http, "sys/unseal", None, {"key": key})
    _require_open(http)


def init_kluis(http: httpx.Client) -> dict[str, str]:
    """Initialise the vault with the HMAC key. The vault of the customer unseals it.

    Args:
        http: Client of an empty ``kluis``.

    Returns:
        ``KLUIS_TOKEN``, ``KLUIS_RECOVERY_KEY`` and ``PIPELINE_TOKEN``.

    Raises:
        VaultError: If the vault refuses a call or does not open.
        pydantic.ValidationError: If a reply misses a field.
    """
    _require_listening(http)
    reply = _write(http, "sys/init", None, {"recovery_shares": 1, "recovery_threshold": 1})
    init = _AutoUnsealInit.model_validate_json(reply.body)
    (recovery_key,) = init.recovery_keys_base64
    _require_open(http)
    _create_transit_key(http, init.root_token, KEY_NAME, {"type": "hmac", "key_size": 32})
    pipeline = _create_token(
        http, init.root_token, PIPELINE_POLICY, {"display_name": "pipeline", "no_default_policy": True}
    )
    return {
        "KLUIS_TOKEN": init.root_token,
        "KLUIS_RECOVERY_KEY": recovery_key,
        "PIPELINE_TOKEN": pipeline.client_token,
    }


def token_policies(http: httpx.Client, token: str, accessor: str) -> list[str]:
    """Return the names of the policies of another token.

    Args:
        http: Client of the vault that made the token.
        token: Token that may look up accessors.
        accessor: Accessor of the token to look up.

    Raises:
        VaultError: If the vault refuses the call.
        pydantic.ValidationError: If the reply has no policies.
    """
    reply = _write(http, "auth/token/lookup-accessor", token, {"accessor": accessor})
    return _TokenLookup.model_validate_json(reply.body).data.policies


def _wait(http: httpx.Client, seconds: float, accept: Callable[[int], bool]) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        try:
            if accept(call(http, "GET", "sys/health", None).status):
                return True
        except httpx.TransportError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_SECONDS)


def _require_listening(http: httpx.Client) -> None:
    if not wait_until_listening(http):
        msg = f"{http.base_url.host} does not answer"
        raise VaultError(msg)


def _require_open(http: httpx.Client) -> None:
    if not wait_until_open(http):
        msg = f"{http.base_url.host} is not open"
        raise VaultError(msg)


def _write(http: httpx.Client, path: str, token: str | None, payload: Mapping[str, object]) -> Reply:
    """Send a write that must succeed."""
    reply = call(http, "POST", path, token, payload)
    if reply.status not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
        msg = f"{path}: HTTP {reply.status}"
        raise VaultError(msg)
    return reply


def _create_transit_key(http: httpx.Client, token: str, name: str, options: Mapping[str, object]) -> None:
    _write(http, "sys/mounts/transit", token, {"type": "transit"})
    _write(http, f"transit/keys/{name}", token, options)


def _create_token(http: httpx.Client, token: str, policy: str, options: Mapping[str, object]) -> _Auth:
    """Create a token without a parent, with ``policy`` under the name ``display_name`` of the options."""
    name = str(options["display_name"])
    _write(http, f"sys/policies/acl/{name}", token, {"policy": policy})
    reply = _write(http, "auth/token/create-orphan", token, {**options, "policies": [name]})
    return _CreatedToken.model_validate_json(reply.body).auth
