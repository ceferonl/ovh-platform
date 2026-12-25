# SPDX-License-Identifier: MPL-2.0
"""Opt-in OpenMetadata lineage of the hr location, with its settings and REST client.

The sensor ``hr_openmetadata_sensor`` (see ``make_openmetadata_sensor``) posts the OpenLineage events of each
successful run to the OpenMetadata batch endpoint.
``OpenMetadataSettings`` reads the ``OPENMETADATA_*`` variables.
"""

import base64
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Self

import attrs
import dagster as dg
from openlineage.client.event_v2 import RunEvent
from openlineage.client.serde import Serde
from pydantic import BaseModel, ConfigDict, Field, JsonValue, Secret, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.lake import LakeSettings, lineage_namespace
from srdp.lineage.openlineage_bridge import build_run_events

OPENMETADATA_SENSOR_NAME = "hr_openmetadata_sensor"
ADMIN_EMAIL = "admin@open-metadata.org"
ADMIN_USERNAME = "admin"
BATCH_PATH = "/api/v1/openlineage/lineage/batch"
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


class BatchSummary(BaseModel):
    """The top-level fields of ``OpenLineageResponse`` (openLineageResponse.json) that the check uses."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    failed_events: list[JsonValue] = Field(default_factory=list, alias="failedEvents")
    unresolved_datasets: list[JsonValue] = Field(default_factory=list, alias="unresolvedDatasets")
    unresolved_jobs: list[JsonValue] = Field(default_factory=list, alias="unresolvedJobs")


def _describe_entity(entity: JsonValue) -> str:
    """Name an unresolved entity of the batch response as ``namespace:name (reason)``."""
    if isinstance(entity, dict) and "name" in entity:
        return f"{entity.get('namespace')}:{entity['name']} ({entity.get('reason')})"
    return str(entity)


def check_batch_summary(summary: BatchSummary) -> None:
    """Fail on failed events or unresolved datasets.

    Unresolved jobs pass.

    Args:
        summary: The summary of one batch.

    Raises:
        OpenMetadataError: If an event failed or a dataset has no table in OpenMetadata.
    """
    if not summary.failed_events and not summary.unresolved_datasets:
        return
    datasets = ", ".join(_describe_entity(dataset) for dataset in summary.unresolved_datasets) or "none"
    message = f"OpenMetadata batch: {len(summary.failed_events)} failed events, unresolved datasets: {datasets}"
    raise OpenMetadataError(message)


def batch_body(events: Sequence[RunEvent]) -> JsonValue:
    """Build the body of the batch endpoint.

    Args:
        events: The OpenLineage events.

    Returns:
        The object ``{"events": [...]}``.
    """
    return {"events": [Serde.to_dict(event) for event in events]}


def ducklake_datasets_only(events: Sequence[RunEvent], namespace: str) -> list[RunEvent]:
    """Drop the datasets that OpenMetadata cannot resolve from each event.

    Args:
        events: The OpenLineage events.
        namespace: The lineage namespace of the lake tables.

    Returns:
        A copy of each event with only the inputs and outputs in `namespace`.
    """
    return [
        attrs.evolve(
            event,
            inputs=[d for d in event.inputs or [] if d.namespace == namespace],
            outputs=[d for d in event.outputs or [] if d.namespace == namespace],
        )
        for event in events
    ]


def push_run_events(settings: OpenMetadataSettings, events: Sequence[RunEvent], log: logging.Logger) -> None:
    """Post the events of one run to OpenMetadata.

    Args:
        settings: The OpenMetadata settings.
        events: The events of the run. An empty sequence sends nothing.
        log: The logger of the caller.

    Raises:
        OpenMetadataError: If a call fails or the batch reports failed events or unresolved datasets.
    """
    if not events:
        log.info("Run has no materializations, so nothing goes to OpenMetadata")
        return
    base_url, password = credentials(settings)
    token = login(base_url, ADMIN_EMAIL, password)
    response = OpenMetadataClient(base_url, token).call("POST", BATCH_PATH, batch_body(events))
    summary = BatchSummary.model_validate(response)
    log.info(
        "OpenMetadata batch of %s events: %s failed, %s unresolved datasets, %s unresolved jobs",
        len(events),
        len(summary.failed_events),
        len(summary.unresolved_datasets),
        len(summary.unresolved_jobs),
    )
    check_batch_summary(summary)


def make_openmetadata_sensor(settings: OpenMetadataSettings) -> dg.SensorDefinition:
    """Build the sensor that posts OpenLineage events to OpenMetadata for every successful run.

    Args:
        settings: The OpenMetadata settings.

    Returns:
        A run-status sensor on SUCCESS that is running by default, or stopped when ``sensor_autostart`` is false.
    """
    default_status = dg.DefaultSensorStatus.RUNNING if settings.sensor_autostart else dg.DefaultSensorStatus.STOPPED

    @dg.run_status_sensor(
        name=OPENMETADATA_SENSOR_NAME,
        run_status=dg.DagsterRunStatus.SUCCESS,
        default_status=default_status,
    )
    def hr_openmetadata_sensor(context: dg.RunStatusSensorContext) -> None:
        namespace = lineage_namespace(LakeSettings().format)
        events = build_run_events(context.dagster_run, context.instance, context.repository_def, namespace=namespace)
        push_run_events(settings, ducklake_datasets_only(events, namespace), context.log)

    return hr_openmetadata_sensor
