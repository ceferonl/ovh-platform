# SPDX-License-Identifier: MPL-2.0
"""Spike #95: Camel with Kafka under failures, restarts and replays (test cases T1-T9).

Runs only with SRDP_SPIKE_CAMEL=1, through ``just spike-camel-test``: it builds and starts a Kafka stack.
"""

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "spikes" / "camel-kafka" / "compose.yml"
SECRETS_FILE = Path.home() / ".config" / "ovh-platform" / "camel-spike.secrets"
DOCKER = shutil.which("docker")
TOPIC = "srdp.gold.materialized"
DLT = "srdp.gold.materialized.dlt"
CE_TYPE = "srdp.asset.materialized"
BOOTSTRAP = "kafka:9092"
KAFKA_BIN = "/opt/kafka/bin"
RETRY_WINDOW_S = 10
SHORT_OUTAGE_S = 4
LONG_OUTAGE_S = 120
SETTLE_S = 15
DEFAULT_CAMEL_ENV: dict[str, str] = {}

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("SRDP_SPIKE_CAMEL") != "1", reason="set SRDP_SPIKE_CAMEL=1, see just spike-camel-test"
    ),
    pytest.mark.skipif(DOCKER is None, reason="needs the docker CLI"),
    pytest.mark.skipif(not SECRETS_FILE.exists(), reason=f"needs {SECRETS_FILE}, see just spike-camel-up"),
]


def _secret_env() -> dict[str, str]:
    """Read the spike secret file into environment variables."""
    pairs = (line.split("=", 1) for line in SECRETS_FILE.read_text().splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def compose(*args: str, env: dict[str, str] | None = None, stdin: str | None = None) -> str:
    """Run docker compose on the spike file and return stdout; fail the test on a non-zero exit."""
    full_env = {**os.environ, **_secret_env(), **(env or {})}
    result = subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), "--profile", "replay", *args],
        capture_output=True, text=True, input=stdin, env=full_env, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        pytest.fail(f"docker compose {' '.join(args)} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def kafka_tool(tool: str, *args: str, stdin: str | None = None) -> str:
    """Run a Kafka CLI tool inside the broker container."""
    return compose("exec", "-T", "kafka", f"{KAFKA_BIN}/{tool}", "--bootstrap-server", BOOTSTRAP, *args, stdin=stdin)


def sql(query: str) -> str:
    """Run one SQL statement in the spike database and return its unaligned output."""
    return compose("exec", "-T", "postgres", "psql", "-U", "spike", "-d", "spike", "-tAc", query).strip()


def wait_for(condition: Callable[[], bool], timeout_s: float, what: str) -> None:
    """Poll the condition every second until it holds; fail after the timeout."""
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"timed out after {timeout_s} s waiting for {what}")
        time.sleep(1)


def publish(ce_ids: list[str], traceparent: str | None = None) -> None:
    """Publish one synthetic gold event per ce_id, in CloudEvents binary mode."""
    lines = []
    for ce_id in ce_ids:
        headers = (
            f"ce_specversion:1.0,ce_id:{ce_id},ce_source:/srdp/hhs-hr,ce_type:{CE_TYPE},content-type:application/json"
        )
        if traceparent:
            headers += f",traceparent:{traceparent}"
        value = f'{{"asset_key":["gold","hr_employee"],"run_id":"{ce_id}","row_count":200}}'
        lines.append(f"{headers}\tgold/hr_employee\t{value}")
    kafka_tool(
        "kafka-console-producer.sh", "--topic", TOPIC,
        "--reader-property", "parse.headers=true", "--reader-property", "parse.key=true",
        stdin="\n".join(lines) + "\n",
    )  # fmt: skip


def deliveries(prefix: str) -> int:
    """Count the deliveries the receiver recorded for ce_ids with this prefix."""
    return int(sql(f"SELECT count(*) FROM deliveries WHERE ce_id LIKE '{prefix}%'"))


def failed_attempts(prefix: str) -> int:
    """Count the attempts the receiver refused during an outage, for ce_ids with this prefix."""
    return int(sql(f"SELECT count(*) FROM failed_attempts WHERE ce_id LIKE '{prefix}%'"))


def dead_letters(prefix: str) -> int:
    """Count the records on the dead-letter topic whose ce_id has this prefix."""
    out = compose(
        "exec", "-T", "kafka", f"{KAFKA_BIN}/kafka-console-consumer.sh", "--bootstrap-server", BOOTSTRAP,
        "--topic", DLT, "--from-beginning", "--timeout-ms", "5000", "--property", "print.headers=true",
    ) if _has_records(DLT) else ""  # fmt: skip
    return sum(f"ce_id:{prefix}" in line for line in out.splitlines())


def _has_records(topic: str) -> bool:
    out = kafka_tool("kafka-get-offsets.sh", "--topic", topic)
    return any(int(line.rsplit(":", 1)[1]) > 0 for line in out.splitlines() if line.count(":") == 2)


def outage(seconds: int) -> None:
    """Let the receiver refuse every delivery for the next number of seconds; 0 ends the outage."""
    sql(
        "INSERT INTO outage (id, until) VALUES (1, now() + make_interval(secs => "
        f"{int(seconds)})) ON CONFLICT (id) DO UPDATE SET until = EXCLUDED.until"
    )


def group_lag_is_zero(group: str, topic: str) -> bool:
    """Tell whether a consumer group has read the topic up to its end."""
    out = kafka_tool("kafka-consumer-groups.sh", "--describe", "--group", group)
    rows = [line.split() for line in out.splitlines() if line.startswith(group) and f" {topic} " in f" {line} "]
    return bool(rows) and all(row[5] == "0" for row in rows)


def reset_group(group: str, topic: str, *target: str) -> None:
    """Move the committed offset of an inactive consumer group, for example to offset 0 or a datetime."""
    kafka_tool("kafka-consumer-groups.sh", "--group", group, "--topic", topic, "--reset-offsets", *target, "--execute")


def start_camel(env: dict[str, str]) -> None:
    """Recreate the camel container with these settings and wait until it delivers a probe event."""
    compose("up", "-d", "--force-recreate", "--no-deps", "camel", env=env)
    probe = f"probe-{uuid.uuid4().hex[:8]}"
    publish([probe])
    wait_for(lambda: deliveries(probe) == 1, 120, f"camel to deliver {probe}")


@pytest.fixture(scope="module")
def stack() -> Iterator[None]:
    """Start the built spike stack once, and remove it with its volumes afterwards."""
    compose("up", "-d", "--wait", "kafka", "postgres", "receiver")
    compose("up", "-d", "--wait", "kafka-init")
    try:
        start_camel(DEFAULT_CAMEL_ENV)
        yield
    finally:
        compose("down", "-v", "--remove-orphans")


@pytest.fixture
def prefix(stack: None) -> Iterator[str]:
    """Give the test its own ce_id prefix, end any outage, and restore the default camel afterwards."""
    outage(0)
    yield f"t{uuid.uuid4().hex[:8]}-"
    outage(0)


@pytest.fixture
def camel_with(stack: None) -> Iterator[Callable[[dict[str, str]], None]]:
    """Run camel with other settings during the test, and with the defaults again afterwards."""
    changed = False

    def _apply(env: dict[str, str]) -> None:
        nonlocal changed
        changed = True
        start_camel(env)

    yield _apply
    if changed:
        start_camel(DEFAULT_CAMEL_ENV)


def test_t1_happy_path(prefix: str) -> None:
    """T1: five events and a healthy receiver give five deliveries and no dead letter."""
    publish([f"{prefix}{n}" for n in range(5)])
    wait_for(lambda: deliveries(prefix) == 5, 60, "5 deliveries")
    time.sleep(SETTLE_S)
    assert (deliveries(prefix), dead_letters(prefix)) == (5, 0)


def test_t2_short_outage(prefix: str) -> None:
    """T2: an outage shorter than the retry window gives one delivery after retries, no dead letter."""
    outage(SHORT_OUTAGE_S)
    publish([f"{prefix}0"])
    wait_for(lambda: deliveries(prefix) == 1, 60, "the delivery after the outage")
    time.sleep(SETTLE_S)
    assert (deliveries(prefix), dead_letters(prefix)) == (1, 0)
    assert failed_attempts(prefix) >= 1


def test_t3_long_outage(prefix: str) -> None:
    """T3: an outage longer than the retry window gives no delivery and one dead letter."""
    outage(LONG_OUTAGE_S)
    publish([f"{prefix}0"])
    wait_for(lambda: dead_letters(prefix) == 1, 90, "the dead letter")
    assert deliveries(prefix) == 0


@pytest.mark.parametrize(
    ("variant", "expected"),
    [({}, 1), ({"SPIKE_DELIVER_ROUTE": "deliver-plain"}, 2)],
    ids=["idempotent", "plain"],
)
def test_t4_retry_beyond_poll_interval(
    prefix: str, camel_with: Callable[[dict[str, str]], None], variant: dict[str, str], expected: int
) -> None:
    """T4: a retry longer than max.poll.interval.ms; the commit fails and the record comes back after the rebalance."""
    camel_with({"SPIKE_MAX_POLL_INTERVAL_MS": "5000", **variant})
    outage(7)
    publish([f"{prefix}0"])
    wait_for(lambda: deliveries(prefix) >= 1, 60, "the delivery after the outage")
    time.sleep(SETTLE_S + RETRY_WINDOW_S)
    assert (deliveries(prefix), dead_letters(prefix)) == (expected, 0)


@pytest.mark.parametrize(
    ("variant", "expected"),
    [({}, 1), ({"SPIKE_EAGER": "true"}, 0)],
    ids=["eager-false", "eager-true"],
)
def test_t5_restart_during_retry(
    prefix: str, camel_with: Callable[[dict[str, str]], None], variant: dict[str, str], expected: int
) -> None:
    """T5: camel is killed during a retry and started again while the outage lasts."""
    camel_with(variant)
    outage(20)
    publish([f"{prefix}0"])
    wait_for(lambda: failed_attempts(prefix) >= 1, 30, "the first failed attempt")
    compose("kill", "-s", "SIGKILL", "camel")
    compose("start", "camel")
    time.sleep(20 + RETRY_WINDOW_S + SETTLE_S)
    assert (deliveries(prefix), dead_letters(prefix)) == (expected, 0)


def test_t6_dlt_replay_delivers_once(prefix: str) -> None:
    """T6: a replay of the dead-letter topic delivers the record exactly once, also when replayed twice."""
    group = "camel-spike-replay-dlt"
    outage(LONG_OUTAGE_S)
    publish([f"{prefix}0"])
    wait_for(lambda: dead_letters(prefix) == 1, 90, "the dead letter")
    outage(0)
    for run in range(2):
        compose("up", "-d", "--no-deps", "camel-replay-dlt")
        wait_for(lambda: group_lag_is_zero(group, DLT), 120, f"replay run {run + 1} to reach the end of the DLT")
        wait_for(lambda: deliveries(prefix) >= 1, 60, "the replayed delivery")
        compose("stop", "camel-replay-dlt")
        reset_group(group, DLT, "--to-earliest")
    time.sleep(SETTLE_S)
    assert (deliveries(prefix), dead_letters(prefix)) == (1, 1)


def test_t7_main_topic_replay(prefix: str) -> None:
    """T7: a replay of the main topic from offset 0 and from a time adds no delivery."""
    group = "camel-spike-replay-main"
    start = time.strftime("%Y-%m-%dT%H:%M:%S.000", time.gmtime(time.time() - 5))
    publish([f"{prefix}{n}" for n in range(3)])
    wait_for(lambda: deliveries(prefix) == 3, 60, "3 deliveries")
    for target in (("--to-offset", "0"), ("--to-datetime", start)):
        reset_group(group, TOPIC, *target)
        compose("up", "-d", "--no-deps", "camel-replay-main")
        wait_for(lambda: group_lag_is_zero(group, TOPIC), 120, f"the replay {target} to reach the end")
        compose("stop", "camel-replay-main")
    assert deliveries(prefix) == 3


def test_t8_duplicate_ce_id(prefix: str) -> None:
    """T8: the same event published twice gives one delivery."""
    publish([f"{prefix}0", f"{prefix}0"])
    wait_for(lambda: deliveries(prefix) >= 1, 60, "the delivery")
    time.sleep(SETTLE_S)
    assert deliveries(prefix) == 1


def test_t9_headers_and_trace(prefix: str) -> None:
    """T9: ce_id and ce_type arrive as text, and the receiver sees the trace id of the event."""
    trace_id = uuid.uuid4().hex
    publish([f"{prefix}0"], traceparent=f"00-{trace_id}-{uuid.uuid4().hex[:16]}-01")
    wait_for(lambda: deliveries(prefix) == 1, 60, "the delivery")
    ce_id, ce_type, traceparent = sql(
        f"SELECT ce_id, ce_type, traceparent FROM deliveries WHERE ce_id LIKE '{prefix}%'"
    ).split("|")
    assert (ce_id, ce_type) == (f"{prefix}0", CE_TYPE)
    assert traceparent.split("-")[1] == trace_id
