# SPDX-License-Identifier: MPL-2.0
"""Event model of the gold layer: the CloudEvents headers, the JSON value and the Kafka client settings.

The publisher builds ``GoldMaterializedEvent`` and sends it with ``event_headers`` and ``encode_value``.
The listener reads a message back with ``parse_message`` and prints ``format_event_line``.
This module does not import Dagster.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    Secret,
    ValidationError,
    field_serializer,
    field_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

TOPIC = "srdp.gold.materialized"
EVENT_TYPE = "srdp.asset.materialized"
SPEC_VERSION = "1.0"
CONTENT_TYPE = "application/json"
MAX_MODIFIED_AT_KEY = "max_modified_at"
LISTENER_GROUP = "gold-event-listener"

_MICROS_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"
_SECONDS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class InvalidEventError(ValueError):
    """A Kafka message is not a gold materialization event."""


class GoldEventSettings(BaseSettings):
    """Where Kafka is and who signs in, read from ``GOLD_EVENTS_*`` variables."""

    model_config = SettingsConfigDict(
        env_prefix="GOLD_EVENTS_",
        extra="ignore",
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password
    )

    bootstrap_servers: str
    username: str
    password: Secret[str]


def format_utc_micros(value: datetime) -> str:
    """Format a datetime as UTC with microseconds and a ``Z`` suffix.

    Args:
        value: A timezone-aware datetime.

    Returns:
        The text ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.
    """
    return value.astimezone(UTC).strftime(_MICROS_FORMAT)


class GoldMaterializedEvent(BaseModel):
    """The value of a message: one gold table was materialized."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_key: list[str] = Field(min_length=1)
    table: str
    run_id: str
    job_name: str
    row_count: int = Field(ge=0)
    max_modified_at: datetime | None

    @field_validator("max_modified_at")
    @classmethod
    def _require_timezone(cls, value: datetime | None) -> datetime | None:
        """Refuse a naive datetime, because the watermark is a UTC instant."""
        if value is not None and value.tzinfo is None:
            msg = "max_modified_at needs a timezone"
            raise ValueError(msg)
        return value

    @field_serializer("max_modified_at")
    def _serialize_max_modified_at(self, value: datetime | None) -> str | None:
        """Write the watermark with microseconds and a ``Z`` suffix."""
        return None if value is None else format_utc_micros(value)


class ReceivedEvent(BaseModel):
    """A message read back from Kafka."""

    event_id: str
    time: datetime
    subject: str
    data: GoldMaterializedEvent


def subject(event: GoldMaterializedEvent) -> str:
    """Return the asset key of an event as a path, such as ``gold/<table>``."""
    return "/".join(event.asset_key)


def event_headers(event: GoldMaterializedEvent, materialized_at: datetime, source: str) -> list[tuple[str, bytes]]:
    """Build the seven CloudEvents headers of a message.

    Args:
        event: The event to send.
        materialized_at: When the asset was materialized.
        source: The ``ce_source`` of the message.

    Returns:
        The headers in spec order, UTF-8 encoded.
    """
    path = subject(event)
    headers = {
        "ce_specversion": SPEC_VERSION,
        "ce_id": f"{event.run_id}:{path}",
        "ce_source": source,
        "ce_type": EVENT_TYPE,
        "ce_time": materialized_at.astimezone(UTC).strftime(_SECONDS_FORMAT),
        "ce_subject": path,
        "content-type": CONTENT_TYPE,
    }
    return [(name, text.encode("utf-8")) for name, text in headers.items()]


def encode_value(event: GoldMaterializedEvent) -> bytes:
    """Encode the six fields of an event as JSON."""
    return event.model_dump_json().encode("utf-8")


def parse_message(headers: Sequence[tuple[str, bytes]] | None, value: bytes | None) -> ReceivedEvent:
    """Read a Kafka message into a ``ReceivedEvent``.

    Args:
        headers: The message headers.
        value: The message value.

    Returns:
        The parsed event.

    Raises:
        InvalidEventError: A header is missing or wrong, or the value is not a valid event.
    """
    found = {name: (raw or b"").decode("utf-8", errors="replace") for name, raw in headers or []}
    expected = {"ce_specversion": SPEC_VERSION, "ce_type": EVENT_TYPE}
    for name, wanted in expected.items():
        if found.get(name) != wanted:
            msg = f"header {name} is {found.get(name)!r}, expected {wanted!r}"
            raise InvalidEventError(msg)
    missing = [name for name in ("ce_id", "ce_time", "ce_subject") if not found.get(name)]
    if missing:
        msg = f"missing headers: {', '.join(missing)}"
        raise InvalidEventError(msg)
    try:
        data = GoldMaterializedEvent.model_validate(json.loads(value or b""))
        return ReceivedEvent(
            event_id=found["ce_id"],
            time=datetime.fromisoformat(found["ce_time"]),
            subject=found["ce_subject"],
            data=data,
        )
    except (ValueError, ValidationError) as err:
        msg = "message is not a gold materialization event"
        raise InvalidEventError(msg) from err


def format_event_line(received: ReceivedEvent) -> str:
    """Format a received event as the one log line of the listener."""
    data = received.data
    watermark = "null" if data.max_modified_at is None else format_utc_micros(data.max_modified_at)
    return (
        f"{received.time.astimezone(UTC).strftime(_SECONDS_FORMAT)} {received.subject} "
        f"rows={data.row_count} max_modified_at={watermark} run={data.run_id}"
    )


def kafka_client_config(settings: GoldEventSettings, client_id: str) -> dict[str, str]:
    """Build the confluent-kafka client config for SASL PLAIN sign-in.

    Args:
        settings: The Kafka settings.
        client_id: The ``client.id`` of the client.

    Returns:
        The config dict, with the password in plain text.
    """
    return {
        "bootstrap.servers": settings.bootstrap_servers,
        "security.protocol": "SASL_PLAINTEXT",
        "sasl.mechanisms": "PLAIN",
        "sasl.username": settings.username,
        "sasl.password": settings.password.get_secret_value(),
        "client.id": client_id,
    }
