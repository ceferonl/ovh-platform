# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: INP001  # standalone script, not a package
"""Kafka client of the managed Kafka spike.

Runs in a container with ``KAFKA_SPIKE_BOOTSTRAP`` and ``KAFKA_SPIKE_RUN_ID`` set and the
PEM files of the Kafka users in ``/secrets``. Each subcommand prints its result on stdout and
logs on stderr.
"""

import argparse
import contextlib
import json
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType

from confluent_kafka import Consumer, KafkaError, Message, Producer
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

EVENT_TOPIC = "spike.gold.events"
PROBE_TOPIC = "spike.probe"
EVENT_USER = "spike-dagster"
CONNECT_USER = "spike-connect"
PROBE_USER = "spike-probe"
EVENT_TIMEOUT_S = 60
FLUSH_TIMEOUT_S = 30
PRODUCE_INTERVAL_S = 0.1
POLL_TIMEOUT_S = 1.0
EVENT_SPEC_VERSION = "1.0"
EVENT_SOURCE = "/srdp/kafka-spike"
EVENT_TYPE = "nl.hhs.kafka-spike.check"
CONTENT_TYPE = "application/json"
SUMMARY_LINES = 2


class SpikeSettings(BaseSettings):
    """Settings of the spike client, read from ``KAFKA_SPIKE_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="KAFKA_SPIKE_")

    bootstrap: str
    run_id: str = Field(pattern=r"^[0-9]{14}$")
    secrets_dir: Path = Path("/secrets")
    ssl_endpoint_algorithm: str = "https"


class ProbeMessage(BaseModel):
    """One probe message of a run."""

    run_id: str
    seq: int = Field(ge=1)


class CdcAfter(BaseModel):
    """The after image of a row in a Debezium envelope."""

    probe_run: str | None = None
    probe_seq: int | None = None
    unit: str | None = None


class CdcPayload(BaseModel):
    """The payload of a Debezium envelope."""

    after: CdcAfter | None = None


class CdcEnvelope(BaseModel):
    """A Debezium envelope with schema."""

    payload: CdcPayload


class SentLine(BaseModel):
    """The output line of ``produce``."""

    sent: int
    failed: list[int]


class ReceivedLine(BaseModel):
    """The output line of ``consume`` and ``cdc-count``."""

    received: list[int]


class CollectSpec(BaseModel):
    """What ``run_collect`` reads and how it parses a value."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    user: str
    group: str
    topic: str
    parse: Callable[[bytes, str], int | None]


class ProbeSummary(BaseModel):
    """The counts of one probe run."""

    sent: int
    received: int
    unique: int
    duplicates: int
    lost: int
    failed: int


def ssl_config(settings: SpikeSettings, user: str) -> dict[str, str]:
    """Build the librdkafka SSL settings of a Kafka user.

    Args:
        settings: The spike settings.
        user: The Kafka user whose certificate and key to use.

    Returns:
        The librdkafka configuration.
    """
    return {
        "bootstrap.servers": settings.bootstrap,
        "security.protocol": "SSL",
        "ssl.ca.location": str(settings.secrets_dir / "ca.pem"),
        "ssl.certificate.location": str(settings.secrets_dir / f"{user}.cert"),
        "ssl.key.location": str(settings.secrets_dir / f"{user}.key"),
        "ssl.endpoint.identification.algorithm": settings.ssl_endpoint_algorithm or "none",
    }


def event_headers(run_id: str) -> list[tuple[str, bytes]]:
    """Build the CloudEvent headers of the check event in binary mode.

    Args:
        run_id: The run ID, used as event ID.

    Returns:
        The headers, UTF-8 encoded.
    """
    headers = {
        "ce_specversion": EVENT_SPEC_VERSION,
        "ce_id": run_id,
        "ce_source": EVENT_SOURCE,
        "ce_type": EVENT_TYPE,
        "content-type": CONTENT_TYPE,
    }
    return [(name, text.encode("utf-8")) for name, text in headers.items()]


def probe_seq(value: bytes, run_id: str) -> int | None:
    """Read the sequence number of a probe message of this run.

    Args:
        value: The message value.
        run_id: The run ID to accept.

    Returns:
        The sequence number, or None for another run or a value that is no probe message.
    """
    try:
        message = ProbeMessage.model_validate_json(value)
    except ValidationError:
        return None
    return message.seq if message.run_id == run_id else None


def _cdc_after(value: bytes) -> CdcAfter | None:
    """Parse the after image of a Debezium envelope with or without schema, None when absent or invalid."""
    with contextlib.suppress(ValidationError):
        return CdcEnvelope.model_validate_json(value).payload.after
    try:
        return CdcPayload.model_validate_json(value).after
    except ValidationError:
        return None


def cdc_seq(value: bytes, run_id: str) -> int | None:
    """Read ``probe_seq`` from the after image of a Debezium envelope of this run.

    Args:
        value: The message value.
        run_id: The run ID to accept.

    Returns:
        The sequence number, or None for another run, a delete or an invalid value.
    """
    after = _cdc_after(value)
    return after.probe_seq if after is not None and after.probe_run == run_id else None


def cdc_unit(value: bytes) -> str | None:
    """Read ``unit`` from the after image of a Debezium envelope.

    Args:
        value: The message value.

    Returns:
        The unit, or None without after image.
    """
    after = _cdc_after(value)
    return after.unit if after is not None else None


def summarize(received: list[int], sent: int, failed: set[int]) -> ProbeSummary:
    """Count duplicates and lost messages of a probe run.

    Args:
        received: The received sequence numbers, repeats included.
        sent: The number of messages sent.
        failed: The sequence numbers whose delivery failed.

    Returns:
        The counts. A gap that a failed send explains does not count as lost.
    """
    unique = set(received)
    return ProbeSummary(
        sent=sent,
        received=len(received),
        unique=len(unique),
        duplicates=len(received) - len(unique),
        lost=len(set(range(1, sent + 1)) - unique - failed),
        failed=len(failed),
    )


def emit(line: str) -> None:
    """Write one line to stdout."""
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def install_stop_handler() -> threading.Event:
    """Set an event on SIGTERM or SIGINT.

    Returns:
        The event that signals the stop.
    """
    stop = threading.Event()

    def handle(signum: int, _frame: FrameType | None) -> None:
        logger.info("signal %s received, stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    return stop


def new_consumer(settings: SpikeSettings, user: str, group: str) -> Consumer:
    """Create a consumer that starts at the earliest offset and never commits.

    Args:
        settings: The spike settings.
        user: The Kafka user.
        group: The consumer group.

    Returns:
        The consumer.
    """
    config = {
        **ssl_config(settings, user),
        "group.id": group,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": "false",
    }
    return Consumer(config)


def poll_message(consumer: Consumer) -> Message | None:
    """Poll one message and skip partition-end markers.

    Args:
        consumer: The consumer.

    Returns:
        The message, or None when there is none.
    """
    message = consumer.poll(POLL_TIMEOUT_S)
    if message is None:
        return None
    error = message.error()
    if error is not None:
        if error.code() != KafkaError._PARTITION_EOF:  # noqa: SLF001
            logger.warning("consumer error: %s", error)
        return None
    return message


def run_event(settings: SpikeSettings) -> int:
    """Write the check event with CloudEvent headers and read it back.

    Args:
        settings: The spike settings.

    Returns:
        0 when the event came back within 60 s, otherwise 1.
    """
    producer = Producer(ssl_config(settings, EVENT_USER))
    headers: list[tuple[str, str | bytes | None]] = list(event_headers(settings.run_id))
    errors: list[KafkaError] = []

    def on_delivery(error: KafkaError | None, _message: Message) -> None:
        if error is not None:
            errors.append(error)

    producer.produce(EVENT_TOPIC, b"{}", headers=headers, on_delivery=on_delivery)
    if producer.flush(EVENT_TIMEOUT_S):
        logger.error("event not delivered within %s s", EVENT_TIMEOUT_S)
        return 1
    if errors:
        logger.error("event delivery failed: %s", errors[0])
        return 1
    consumer = new_consumer(settings, EVENT_USER, f"spike-dagster-{settings.run_id}")
    consumer.subscribe([EVENT_TOPIC])
    deadline = time.monotonic() + EVENT_TIMEOUT_S
    try:
        while time.monotonic() < deadline:
            message = poll_message(consumer)
            ce_id = dict(message.headers() or []).get("ce_id") if message else None
            if ce_id == settings.run_id.encode():
                emit(f"event ok {settings.run_id}")
                return 0
    finally:
        consumer.close()
    logger.error("event %s not read back within %s s", settings.run_id, EVENT_TIMEOUT_S)
    return 1


def run_cdc(settings: SpikeSettings, topic: str, unit: str, timeout: float) -> int:
    """Read a topic from the start until a change event of the unit appears.

    Args:
        settings: The spike settings.
        topic: The CDC topic.
        unit: The unit to look for.
        timeout: Seconds to wait.

    Returns:
        0 after printing the matching envelope, otherwise 1.
    """
    consumer = new_consumer(settings, CONNECT_USER, f"spike-cdc-find-{settings.run_id}")
    consumer.subscribe([topic])
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            message = poll_message(consumer)
            value = message.value() if message else None
            if value is not None and cdc_unit(value) == unit:
                emit(value.decode("utf-8"))
                return 0
    finally:
        consumer.close()
    logger.error("no change event of unit %s on %s within %s s", unit, topic, timeout)
    return 1


def run_produce(settings: SpikeSettings, stop: threading.Event) -> int:
    """Send a probe message every 100 ms until stopped, then print the result.

    Args:
        settings: The spike settings.
        stop: Event that ends the loop.

    Returns:
        0 after printing the result line.
    """
    config = {**ssl_config(settings, PROBE_USER), "acks": "all", "enable.idempotence": "true"}
    producer = Producer(config)
    failed: set[int] = set()

    def on_delivery(error: KafkaError | None, message: Message) -> None:
        if error is not None:
            value = message.value()
            seq = probe_seq(value, settings.run_id) if value is not None else None
            logger.warning("delivery of seq %s failed: %s", seq, error)
            if seq is not None:
                failed.add(seq)

    sent = 0
    while not stop.is_set():
        seq = sent + 1
        value = ProbeMessage(run_id=settings.run_id, seq=seq).model_dump_json().encode()
        try:
            producer.produce(PROBE_TOPIC, value, on_delivery=on_delivery)
        except BufferError:
            logger.warning("queue full, seq %s failed", seq)
            failed.add(seq)
        sent = seq
        producer.poll(0)
        stop.wait(PRODUCE_INTERVAL_S)
    remaining = producer.flush(FLUSH_TIMEOUT_S)
    if remaining:
        logger.warning("%s messages without delivery report after flush", remaining)
    emit(SentLine(sent=sent, failed=sorted(failed)).model_dump_json())
    return 0


def run_collect(
    settings: SpikeSettings,
    spec: CollectSpec,
    stop: threading.Event,
) -> int:
    """Collect sequence numbers from a topic until stopped, then print them.

    Args:
        settings: The spike settings.
        spec: The Kafka user, consumer group, topic and value parser.
        stop: Event that ends the loop.

    Returns:
        0 after printing the result line.
    """
    consumer = new_consumer(settings, spec.user, spec.group)
    consumer.subscribe([spec.topic])
    received: list[int] = []
    try:
        while not stop.is_set():
            message = poll_message(consumer)
            value = message.value() if message else None
            seq = spec.parse(value, settings.run_id) if value is not None else None
            if seq is not None:
                received.append(seq)
    finally:
        consumer.close()
    emit(ReceivedLine(received=received).model_dump_json())
    return 0


def run_summarize() -> int:
    """Read the sent line and the received line from stdin and print the summary.

    Returns:
        0 after printing the summary.

    Raises:
        ValueError: Stdin holds fewer than two lines.
    """
    lines = [line for line in sys.stdin.read().splitlines() if line.strip()]
    if len(lines) < SUMMARY_LINES:
        msg = f"expected {SUMMARY_LINES} JSON lines on stdin, got {len(lines)}"
        raise ValueError(msg)
    sent = SentLine.model_validate(json.loads(lines[0]))
    received = ReceivedLine.model_validate(json.loads(lines[1]))
    emit(summarize(received.received, sent.sent, set(sent.failed)).model_dump_json())
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the command line parser.

    Returns:
        The parser with one subcommand per step of the spike.
    """
    parser = argparse.ArgumentParser(description="Kafka client of the managed Kafka spike")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("event")
    cdc = commands.add_parser("cdc")
    cdc.add_argument("--topic", required=True)
    cdc.add_argument("--unit", required=True)
    cdc.add_argument("--timeout", type=float, required=True)
    commands.add_parser("produce")
    commands.add_parser("consume")
    cdc_count = commands.add_parser("cdc-count")
    cdc_count.add_argument("--topic", required=True)
    commands.add_parser("summarize")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand.

    Args:
        argv: The arguments, default ``sys.argv[1:]``.

    Returns:
        The exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = build_parser().parse_args(argv)
    if args.command == "summarize":
        return run_summarize()
    settings = SpikeSettings()
    run = settings.run_id
    if args.command == "event":
        return run_event(settings)
    if args.command == "cdc":
        return run_cdc(settings, args.topic, args.unit, args.timeout)
    stop = install_stop_handler()
    if args.command == "produce":
        return run_produce(settings, stop)
    if args.command == "consume":
        spec = CollectSpec(user=PROBE_USER, group=f"spike-probe-{run}", topic=PROBE_TOPIC, parse=probe_seq)
        return run_collect(settings, spec, stop)
    spec = CollectSpec(user=CONNECT_USER, group=f"spike-cdc-{run}", topic=args.topic, parse=cdc_seq)
    return run_collect(settings, spec, stop)


if __name__ == "__main__":
    sys.exit(main())
