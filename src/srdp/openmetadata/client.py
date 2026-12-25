# SPDX-License-Identifier: MPL-2.0
"""Settings and REST client of the opt-in OpenMetadata lineage.

``OpenMetadataSettings`` reads the ``OPENMETADATA_*`` variables.
"""

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Self

from pydantic import JsonValue, Secret, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ADMIN_EMAIL = "admin@open-metadata.org"
ADMIN_USERNAME = "admin"
LOGIN_PATH = "/api/v1/users/login"
CHANGE_PASSWORD_PATH = "/api/v1/users/changePassword"  # noqa: S105
REQUEST_TIMEOUT_SECONDS = 30
ERROR_PREVIEW_CHARS = 200


class OpenMetadataError(Exception):
    """An OpenMetadata call or batch result that failed.

    Attributes:
        status: The HTTP status code, or None when the failure has no HTTP response.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        """Store the message and the HTTP status."""
        super().__init__(message)
        self.status = status


class OpenMetadataSettings(BaseSettings):
    """Whether OpenMetadata is on and where it is, read from ``OPENMETADATA_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="OPENMETADATA_", extra="ignore", hide_input_in_errors=True)

    enabled: bool = False
    url: str | None = None
    admin_password: Secret[str] | None = None
    sensor_autostart: bool = True

    @field_validator("url", "admin_password", mode="before")
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        """Treat an empty string as not set."""
        return None if value == "" else value

    @model_validator(mode="after")
    def _enabled_needs_credentials(self) -> Self:
        """Fail when OpenMetadata is on and the URL or the admin password is missing."""
        if self.enabled and self.url is None:
            message = "OPENMETADATA_URL is required when OPENMETADATA_ENABLED is true"
            raise ValueError(message)
        if self.enabled and self.admin_password is None:
            message = "OPENMETADATA_ADMIN_PASSWORD is required when OPENMETADATA_ENABLED is true"
            raise ValueError(message)
        return self


def credentials(settings: OpenMetadataSettings) -> tuple[str, str]:
    """Return the OpenMetadata URL and admin password.

    Args:
        settings: The OpenMetadata settings.

    Returns:
        The base URL and the admin password.

    Raises:
        OpenMetadataError: If ``OPENMETADATA_URL`` or ``OPENMETADATA_ADMIN_PASSWORD`` is not set.
    """
    if settings.url is None:
        message = "OPENMETADATA_URL is not set"
        raise OpenMetadataError(message)
    if settings.admin_password is None:
        message = "OPENMETADATA_ADMIN_PASSWORD is not set"
        raise OpenMetadataError(message)
    return settings.url, settings.admin_password.get_secret_value()


def _send(url: str, method: str, token: str | None, body: JsonValue) -> bytes:
    """Send one JSON request and return the raw response body.

    Raises:
        OpenMetadataError: On an HTTP error status.
    """
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            payload = response.read()
    except urllib.error.HTTPError as err:
        preview = err.read().decode(errors="replace")[:ERROR_PREVIEW_CHARS]
        message = f"HTTP {err.code} from {method} {urllib.parse.urlsplit(url).path}: {preview}"
        raise OpenMetadataError(message, status=err.code) from err
    return payload


def _request(url: str, method: str, token: str | None, body: JsonValue) -> JsonValue:
    """Send one JSON request and return the decoded JSON response.

    Raises:
        OpenMetadataError: On an HTTP error status.
    """
    payload = _send(url, method, token, body)
    return json.loads(payload) if payload else None


def _url(base_url: str, path: str) -> str:
    """Join the base URL and a path that starts with a slash."""
    return base_url.rstrip("/") + path


def login(base_url: str, email: str, password: str) -> str:
    """Log in with a base64 encoded password and return the access token.

    Args:
        base_url: The OpenMetadata URL.
        email: The user email.
        password: The plain password.

    Returns:
        The ``accessToken`` of the response.

    Raises:
        OpenMetadataError: If the call fails or the response holds no access token.
    """
    encoded = base64.b64encode(password.encode()).decode()
    response = _request(_url(base_url, LOGIN_PATH), "POST", None, {"email": email, "password": encoded})
    token = response.get("accessToken") if isinstance(response, dict) else None
    if not isinstance(token, str):
        message = f"Response of POST {LOGIN_PATH} holds no accessToken"
        raise OpenMetadataError(message)
    return token


def change_password(base_url: str, token: str, old: str, new: str) -> None:
    """Change the password of the admin user.

    Args:
        base_url: The OpenMetadata URL.
        token: The access token of the admin user.
        old: The current password.
        new: The new password.

    Raises:
        OpenMetadataError: If the call fails.
    """
    body: JsonValue = {
        "username": ADMIN_USERNAME,
        "oldPassword": old,
        "newPassword": new,
        "confirmPassword": new,
        "requestType": "SELF",
    }
    _send(_url(base_url, CHANGE_PASSWORD_PATH), "PUT", token, body)


class OpenMetadataClient:
    """JSON client for the OpenMetadata REST API."""

    def __init__(self, base_url: str, token: str) -> None:
        """Store the base URL and the access token."""
        self._base_url = base_url
        self._token = token

    def call(self, method: str, path: str, body: JsonValue = None) -> JsonValue:
        """Send one request.

        Args:
            method: The HTTP method.
            path: The path, starting with a slash.
            body: The JSON body, or None for no body.

        Returns:
            The decoded JSON response, or None for an empty response.

        Raises:
            OpenMetadataError: On an HTTP error status.
        """
        return _request(_url(self._base_url, path), method, self._token, body)
