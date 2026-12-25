# SPDX-License-Identifier: MPL-2.0
"""Save and restore the Kubernetes Secrets of the recovery test."""

import base64
import json
import tomllib
from collections.abc import Sequence

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter

SECRETS_FILE = "secrets.json"
ZITADEL_SECRETS = ("iam-admin", "iam-admin-pat", "login-client")
S3_SECRETS = ("srdp-ducklake-s3-writer", "srdp-ducklake-s3-reader", "srdp-backup-s3-writer")
REQUIRED_KEYS = (
    ("srdp-zitadel", "masterkey"),
    ("srdp-postgres", "replication-password"),
    ("srdp-oauth2-proxy", "client-id"),
)
PLACEHOLDER_PREFIX = b"CHANGE_ME_"


class SavedSecret(BaseModel):
    """One Kubernetes Secret, with its data in base64 as `kubectl get -o json` returns it."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: str = Field(min_length=1)
    type: str = Field(min_length=1)
    data: dict[str, SecretStr]


class _Entry(BaseModel):
    secret: str
    scope: str = ""


class _SecretsFile(BaseModel):
    secret: tuple[_Entry, ...] = Field(min_length=1)


class SecretsError(RuntimeError):
    """A set of saved Secrets is not complete."""


def names_to_save(secrets_toml: str) -> tuple[str, ...]:
    """Return the names of the Secrets to save.

    Args:
        secrets_toml: The content of `deploy/secrets.toml`.

    Returns:
        The names of the rows without a scope and without the S3 Secrets, followed by the Zitadel Secrets.
    """
    entries = _SecretsFile.model_validate(tomllib.loads(secrets_toml)).secret
    listed = dict.fromkeys(item.secret for item in entries if not item.scope and item.secret not in S3_SECRETS)
    return (*listed, *ZITADEL_SECRETS)


def require_complete(saved: Sequence[SavedSecret]) -> None:
    """Check that the saved Secrets hold what a restore needs.

    Args:
        saved: The saved Secrets.

    Raises:
        SecretsError: A required Secret or key is absent or empty, or the client-id is still a placeholder.
    """
    by_name = {item.name: item for item in saved}
    missing = [
        f"{name}/{key}"
        for name, key in REQUIRED_KEYS
        if name not in by_name or key not in by_name[name].data or not by_name[name].data[key].get_secret_value()
    ]
    client = by_name.get("srdp-oauth2-proxy")
    client_id = client.data.get("client-id") if client else None
    if client_id and base64.b64decode(client_id.get_secret_value()).startswith(PLACEHOLDER_PREFIX):
        missing.append("srdp-oauth2-proxy/client-id")
    missing += [name for name in ZITADEL_SECRETS if name not in by_name or not by_name[name].data]
    if missing:
        msg = f"saved Secrets lack: {', '.join(missing)}"
        raise SecretsError(msg)


def manifests(saved: Sequence[SavedSecret], omit: frozenset[str]) -> str:
    """Return the manifests of the saved Secrets for `kubectl apply -f -`.

    Args:
        saved: The saved Secrets.
        omit: Names of Secrets to leave out.

    Returns:
        One YAML document per Secret, without a namespace.
    """
    return yaml.safe_dump_all(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": item.name},
            "type": item.type,
            "data": {key: value.get_secret_value() for key, value in item.data.items()},
        }
        for item in saved
        if item.name not in omit
    )


def dump_saved(saved: Sequence[SavedSecret]) -> str:
    """Return the saved Secrets as JSON, with their values."""
    return json.dumps(
        [
            {
                "name": item.name,
                "type": item.type,
                "data": {key: value.get_secret_value() for key, value in item.data.items()},
            }
            for item in saved
        ],
        indent=2,
    )


def load_saved(text: str) -> list[SavedSecret]:
    """Return the Secrets in the JSON of `dump_saved`.

    Raises:
        pydantic.ValidationError: The text has another shape. The error holds no value.
    """
    return TypeAdapter(list[SavedSecret]).validate_json(text)


def values_of(saved: Sequence[SavedSecret]) -> set[str]:
    """Return every value of the saved Secrets, as base64 and as text."""
    encoded = {value.get_secret_value() for item in saved for value in item.data.values()}
    texts = {base64.b64decode(value).decode(errors="replace") for value in encoded}
    return encoded | texts | {text.strip() for text in texts}
