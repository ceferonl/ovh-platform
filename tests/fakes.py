# SPDX-License-Identifier: MPL-2.0
"""Fake Kafka consumer, shared by the tests of the CDC reader and the CDC assets."""

from collections.abc import Mapping, Sequence

import confluent_kafka as ck
from confluent_kafka.admin import ClusterMetadata, PartitionMetadata, TopicMetadata


class FakeConsumer:
    """A Kafka consumer over fixed messages per topic, each topic with one partition."""

    def __init__(self, topics: Mapping[str, Sequence[tuple[bytes | None, bytes]]], *, deliver: bool = True) -> None:
        """Store the messages per topic; with ``deliver`` false, poll never returns a message."""
        self.topics = topics
        self.deliver = deliver
        self.assigned: list[ck.TopicPartition] = []
        self.closed = False
        self._queue: list[ck.Message] = []

    def list_topics(self, topic: str, timeout: float, /) -> ClusterMetadata:
        """Return metadata with one partition for a known topic, and no topic otherwise."""
        del timeout
        metadata = ClusterMetadata()
        if topic in self.topics:
            found = TopicMetadata()
            found.partitions = {0: PartitionMetadata()}
            metadata.topics = {topic: found}
        return metadata

    def get_watermark_offsets(
        self, partition: ck.TopicPartition, timeout: float, /, *, cached: bool
    ) -> tuple[int, int]:
        """Return 0 and the number of messages of the topic."""
        del timeout, cached
        return 0, len(self.topics[partition.topic])

    def assign(self, partitions: list[ck.TopicPartition], /) -> None:
        """Queue the messages of the partitions from their offsets."""
        self.assigned = partitions
        self._queue = [
            ck.Message(topic=tp.topic, partition=0, offset=offset, key=key, value=value, error=None)
            for tp in partitions
            for offset, (key, value) in enumerate(self.topics[tp.topic])
            if offset >= tp.offset
        ]

    def poll(self, timeout: float, /) -> ck.Message | None:
        """Return the next queued message, or None."""
        del timeout
        if not self.deliver or not self._queue:
            return None
        return self._queue.pop(0)

    def close(self) -> None:
        """Remember that the consumer was closed."""
        self.closed = True
