# SPDX-License-Identifier: MPL-2.0
"""A made-up delivery route, its messages and a fake consumer for the tests of the delivery chain."""

from dataclasses import dataclass, field

import confluent_kafka as ck
import dagster as dg
from confluent_kafka import TopicPartition
from confluent_kafka.admin import ClusterMetadata

from srdp.delivery.model import DeliveryRoute
from srdp.events.model import EVENT_TYPE

ROUTE = DeliveryRoute(
    topic="demo.edu.delivered",
    subject="edu/roster_delivery",
    consumer_group="edu-delivery-group",
    metadata_prefix="edu",
    upstream_asset_key=dg.AssetKey("roster_store"),
    api_asset_key=dg.AssetKey(["roster_api", "students"]),
    delivery_asset_key=dg.AssetKey(["edu", "roster_delivery"]),
    api_dataset_name="/students",
    delivery_dataset_name="/upload/edu",
    delivery_sensor_name="edu_delivery_sensor",
    lineage_sensor_name="edu_lineage_sensor",
)

VALUE = b"""{
  "asset_key": ["edu", "roster_delivery"],
  "source_ce_id": "3417c8a5-1430-48af-badb-9518dc7ccccb:gold/roster",
  "run_id": "3417c8a5-1430-48af-badb-9518dc7ccccb",
  "file_name": "roster-3417c8a5-1430-48af-badb-9518dc7ccccb.csv",
  "changed_since": null,
  "max_modified_at": "2026-12-22T08:09:41.123456Z",
  "replay": false,
  "row_count": 1
}"""


@dataclass
class FakeMessage:
    """A Kafka message with the accessors of ``confluent_kafka.Message`` that the sensor reads."""

    message_offset: int
    message_headers: list[tuple[str, bytes]]
    message_value: bytes | None
    message_error: ck.KafkaError | None = None

    def offset(self) -> int:
        """Return the offset."""
        return self.message_offset

    def headers(self) -> list[tuple[str, bytes]]:
        """Return the headers."""
        return self.message_headers

    def value(self) -> bytes | None:
        """Return the value."""
        return self.message_value

    def error(self) -> ck.KafkaError | None:
        """Return the error."""
        return self.message_error


@dataclass
class FakeConsumer:
    """A consumer of one cluster that gives its messages in order and then ``None``."""

    messages: list[FakeMessage] = field(default_factory=list)
    cluster_id: str | None = "cluster-1"
    metadata_error: ck.KafkaException | None = None
    metadata_timeouts: list[float] = field(default_factory=list)
    assigned: list[TopicPartition] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)
    closed: int = 0

    def list_topics(self, *, timeout: float) -> ClusterMetadata:
        """Return metadata with the cluster ID, or raise the error."""
        self.metadata_timeouts.append(timeout)
        if self.metadata_error is not None:
            raise self.metadata_error
        metadata = ClusterMetadata()
        metadata.cluster_id = self.cluster_id
        return metadata

    def assign(self, partitions: list[TopicPartition], /) -> None:
        """Record the partitions."""
        self.assigned = partitions

    def poll(self, timeout: float, /) -> FakeMessage | None:
        """Return the next message or ``None``."""
        self.timeouts.append(timeout)
        return self.messages.pop(0) if self.messages else None

    def close(self) -> None:
        """Count the close."""
        self.closed += 1


def delivery(
    offset: int,
    subject: str = ROUTE.subject,
    event_type: str = EVENT_TYPE,
    value: bytes = VALUE,
    error: ck.KafkaError | None = None,
) -> FakeMessage:
    """Make a delivery message with the CloudEvents headers."""
    headers = [("ce_type", event_type.encode()), ("ce_subject", subject.encode())]
    return FakeMessage(offset, headers, value, error)
