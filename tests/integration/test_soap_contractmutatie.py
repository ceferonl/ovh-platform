# SPDX-License-Identifier: MPL-2.0
"""Acceptance tests T1-T10 for the SOAP contract mutation integration (#103).

The stack tests run only with SRDP_INTEGRATION_SOAP=1 and the docker and just CLIs.
They send a case with ``just soap-send`` and read both topics with ``just hr-contract-events dump``.
SRDP_SOAP_RUNNER=beelink runs every recipe through ``just beelink-run``.
The parser tests run offline.
"""

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict

EVENT_TOPIC = "srdp.hr.contract.changed"
DLT_TOPIC = "srdp.hr.contract.changed.dlt"
RECORD_END = "|EOR|\n"
HEADER_SEPARATOR = "|#|"
HEADER_KV_SEPARATOR = ":"
VALUE_SEPARATOR = "|K|"
NO_HEADERS = "NO_HEADERS"
TOPIC_MARKER = re.compile(r"^== (\S+)\n", re.MULTILINE)
DEPRECATION_LINE = re.compile(r"^Option --\S+ is deprecated")
BERICHT_ID_LINE = re.compile(r"^bericht_id=(\S+)$", re.MULTILINE)
EVENT_HEADERS = {
    "ce_specversion", "ce_id", "ce_source", "ce_type", "ce_time", "ce_subject", "content-type",
}  # fmt: skip
EVENT_FIELDS = {
    "contract_id", "employee_id", "org_unit_id", "cost_centre_code", "contract_type",
    "fte", "start_date", "end_date", "modified_at",
}  # fmt: skip
DLT_HEADERS = {"content-type", "dlt_reason", "dlt_detail", "dlt_stage", "dlt_time", "dlt_source"}
CE_SOURCE = "/srdp/integration/soap/contractmutatie"
VALID_CONTRACT_ID = "100042-1"
VALID_MODIFIED_AT = "2027-01-04T09:15:00Z"
VALID_EVENT = {
    "contract_id": VALID_CONTRACT_ID,
    "employee_id": "100042",
    "org_unit_id": "TEC-ICT",
    "cost_centre_code": "4110",
    "contract_type": "permanent",
    "fte": 1.0,
    "start_date": "2019-09-01",
    "end_date": None,
    "modified_at": VALID_MODIFIED_AT,
}
EXIT_OK = 0
EXIT_CLIENT_FAULT = 2
EXIT_SERVER_FAULT = 3
SEND_TIMEOUT_S = 600
STDERR_TAIL_CHARS = 300
REPO_ROOT = Path(__file__).resolve().parents[2]
DUMP_TIMEOUT_S = 180
# Below the 30 s timeout of the sender, so exit 3 came from a fault and not a timeout.
KAFKA_DOWN_MAX_S = 28
RECOVERY_WINDOW_S = 120
RECOVERY_POLL_S = 5

# The recipes of the stack tests use the containers of the running stack.
pytestmark = pytest.mark.host_tools("docker")
stack_only = pytest.mark.skipif(
    os.environ.get("SRDP_INTEGRATION_SOAP") != "1" or shutil.which("docker") is None or shutil.which("just") is None,
    reason="set SRDP_INTEGRATION_SOAP=1 and install docker and just, see docs/demo/",
)


class SendResult(BaseModel):
    """Outcome of one run of the sender."""

    model_config = ConfigDict(frozen=True)

    exit_code: int
    bericht_ids: list[str]
    stderr_tail: str = ""


class Record(BaseModel):
    """One Kafka record from the console consumer."""

    model_config = ConfigDict(frozen=True)

    headers: dict[str, str]
    value: str


def parse_dump(text: str) -> dict[str, list[Record]]:
    """Parse the output of ``hr-contract-events dump`` into records per topic.

    Text before the first topic marker and a tail without a record end are ignored.

    Args:
        text: Stdout of the dump recipe.

    Returns:
        The records of each topic, in the order read.

    Raises:
        ValueError: A record has no value separator.
    """
    parts = TOPIC_MARKER.split(text)
    topics: dict[str, list[Record]] = {}
    for topic, body in zip(parts[1::2], parts[2::2], strict=True):
        chunks = [_drop_leading_noise(chunk) for chunk in body.split(RECORD_END)[:-1]]
        topics[topic] = [_parse_record(chunk) for chunk in chunks]
    return topics


def _drop_leading_noise(chunk: str) -> str:
    """Drop the leading deprecation lines of the console consumer."""
    lines = chunk.split("\n")
    while lines and DEPRECATION_LINE.match(lines[0]):
        lines.pop(0)
    return "\n".join(lines)


def _parse_record(chunk: str) -> Record:
    """Split one record into its headers and its value."""
    header_block, separator, value = chunk.partition(VALUE_SEPARATOR)
    if not separator:
        msg = f"record without {VALUE_SEPARATOR!r}, starts with {chunk[:60]!r}"
        raise ValueError(msg)
    headers: dict[str, str] = {}
    if header_block != NO_HEADERS:
        for pair in header_block.split(HEADER_SEPARATOR):
            key, _, header_value = pair.partition(HEADER_KV_SEPARATOR)
            headers[key] = header_value
    return Record(headers=headers, value=value)


def select_events(records: list[Record], bericht_id: str) -> list[Record]:
    """Keep the events whose ``ce_id`` is the BerichtId."""
    return [record for record in records if record.headers.get("ce_id") == bericht_id]


def select_dead_letters(records: list[Record], bericht_id: str) -> list[Record]:
    """Keep the dead-letter records whose raw request holds the BerichtId."""
    return [record for record in records if bericht_id in record.value]


def parse_send(exit_code: int, stdout: str, stderr: str = "") -> SendResult:
    """Read the BerichtIds from the stdout of the sender and keep the end of its stderr."""
    return SendResult(
        exit_code=exit_code,
        bericht_ids=BERICHT_ID_LINE.findall(stdout),
        stderr_tail=stderr.strip()[-STDERR_TAIL_CHARS:],
    )


def _recipe(recipe: str, *args: str) -> list[str]:
    """Build the command for a recipe, through beelink-run on the Beelink."""
    if os.environ.get("SRDP_SOAP_RUNNER") == "beelink":
        return ["just", "beelink-run", recipe, *args]
    return ["just", recipe, *args]


def _run(command: list[str], timeout_s: int) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its text output."""
    return subprocess.run(  # noqa: S603
        command, capture_output=True, text=True, timeout=timeout_s, check=False, cwd=REPO_ROOT
    )


def send(case: str) -> SendResult:
    """Send one case with the soap-stub."""
    result = _run(_recipe("soap-send", case), SEND_TIMEOUT_S)
    return parse_send(result.returncode, result.stdout, result.stderr)


def dump() -> dict[str, list[Record]]:
    """Read both topics from the start."""
    result = _run(_recipe("hr-contract-events", "dump"), DUMP_TIMEOUT_S)
    if result.returncode != 0:
        pytest.fail(f"hr-contract-events dump exited {result.returncode}: {result.stderr.strip()[-300:]}")
    return parse_dump(result.stdout)


def kafka(action: str) -> None:
    """Stop or start the kafka service."""
    result = _run(_recipe("kafka", action, "kafka"), SEND_TIMEOUT_S)
    if result.returncode != 0:
        pytest.fail(f"kafka {action} exited {result.returncode}: {result.stderr.strip()[-300:]}")


def send_one(case: str, exit_code: int) -> str:
    """Send a case, check its exit code and return its BerichtId."""
    result = send(case)
    assert result.exit_code == exit_code, f"exit {result.exit_code}, stderr: {result.stderr_tail}"
    assert len(result.bericht_ids) == 1
    return result.bericht_ids[0]


def check_rejected(case: str, reason: str) -> None:
    """Check that a case gives no event and one dead-letter record with the reason."""
    bericht_id = send_one(case, EXIT_CLIENT_FAULT)
    snapshot = dump()
    assert select_events(snapshot.get(EVENT_TOPIC, []), bericht_id) == []
    dead = select_dead_letters(snapshot.get(DLT_TOPIC, []), bericht_id)
    assert len(dead) == 1
    assert dead[0].headers["dlt_reason"] == reason
    assert set(dead[0].headers) == DLT_HEADERS


def wait_until(condition: Callable[[], bool], window_s: int) -> bool:
    """Poll a condition every few seconds until it holds or the window ends."""
    deadline = time.monotonic() + window_s
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(RECOVERY_POLL_S)
    return False


SYNTHETIC_DUMP = (
    "just: lease claimed\n"
    "== srdp.hr.contract.changed\n"
    'ce_id:abc|#|ce_type:srdp.hr.contract.changed|#|ce_time:2027-01-04T09:15:00Z|K|{"fte": 1.0}|EOR|\n'
    'ce_id:def|K|{"fte": 0.8}|EOR|\n'
    "== srdp.hr.contract.changed.dlt\n"
    "dlt_detail:Received event DTD, instead of START_ELEMENT.\n at [row,col]: [1,23]|#|dlt_reason:xsd_invalid|#|"
    "dlt_stage:validation|K|<a>\n<BerichtId>abc</BerichtId>\n</a>|EOR|\n"
    "NO_HEADERS|K|raw|EOR|\n"
    "Processed a total of 3 messages\n"
)


def test_parser_splits_topics_and_records() -> None:
    """The parser keeps each record under its topic."""
    parsed = parse_dump(SYNTHETIC_DUMP)
    assert {topic: len(items) for topic, items in parsed.items()} == {EVENT_TOPIC: 2, DLT_TOPIC: 2}


def test_parser_reads_headers_and_value() -> None:
    """The parser splits the headers on the separators."""
    first = parse_dump(SYNTHETIC_DUMP)[EVENT_TOPIC][0]
    assert first.headers == {
        "ce_id": "abc",
        "ce_type": "srdp.hr.contract.changed",
        "ce_time": "2027-01-04T09:15:00Z",
    }
    assert first.value == '{"fte": 1.0}'


def test_parser_keeps_newlines_in_a_value() -> None:
    """A value with newlines stays one record."""
    dead = parse_dump(SYNTHETIC_DUMP)[DLT_TOPIC][0]
    assert dead.value == "<a>\n<BerichtId>abc</BerichtId>\n</a>"


def test_parser_keeps_colons_in_a_header_value() -> None:
    """A header value with colons and a newline stays whole."""
    dead = parse_dump(SYNTHETIC_DUMP)[DLT_TOPIC][0]
    assert dead.headers["dlt_detail"] == "Received event DTD, instead of START_ELEMENT.\n at [row,col]: [1,23]"
    assert dead.headers["dlt_reason"] == "xsd_invalid"


def test_parser_ignores_text_before_a_record() -> None:
    """Deprecation lines in front of the first record do not join its first header."""
    noise = (
        "Option --command-config is deprecated and will be removed. Use --x instead.\n"
        "Option --formatter-property is deprecated and will be removed. Use --y instead.\n"
    )
    parsed = parse_dump(f"== t\n{noise}ce_type:a|#|ce_id:b|K|v|EOR|\n")
    assert parsed["t"][0].headers == {"ce_type": "a", "ce_id": "b"}


def test_parser_reads_no_headers_as_empty() -> None:
    """A record without headers gives an empty header map."""
    assert parse_dump(SYNTHETIC_DUMP)[DLT_TOPIC][1].headers == {}


def test_parser_rejects_a_record_without_value() -> None:
    """A record without the value separator raises ValueError."""
    with pytest.raises(ValueError, match="record without"):
        parse_dump("== t\nbroken|EOR|\n")


def test_selectors_filter_on_bericht_id() -> None:
    """Events match on ce_id and dead letters on the raw request."""
    parsed = parse_dump(SYNTHETIC_DUMP)
    assert len(select_events(parsed[EVENT_TOPIC], "abc")) == 1
    assert len(select_dead_letters(parsed[DLT_TOPIC], "abc")) == 1
    assert select_events(parsed[EVENT_TOPIC], "zzz") == []


def test_parse_send_reads_bericht_id_and_exit() -> None:
    """The send parser ignores lines that are not bericht_id."""
    result = parse_send(2, "lease ok\nbericht_id=u-1\nstatus=500 fault=x\n")
    assert result == SendResult(exit_code=2, bericht_ids=["u-1"])


def test_runner_uses_the_repo_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The command runner starts in the repo root, whatever the test cwd is."""
    monkeypatch.chdir(tmp_path)
    result = _run(["pwd"], 10)
    assert Path(result.stdout.strip()) == REPO_ROOT
    assert (REPO_ROOT / "Justfile").is_file()


@stack_only
def test_t1_valid_gives_one_event() -> None:
    """AC1: a valid request gives one event with seven headers and nine fields."""
    bericht_id = send_one("valid", EXIT_OK)
    snapshot = dump()
    events = select_events(snapshot[EVENT_TOPIC], bericht_id)
    assert len(events) == 1
    assert set(events[0].headers) == EVENT_HEADERS
    assert events[0].headers["ce_specversion"] == "1.0"
    assert events[0].headers["ce_type"] == EVENT_TOPIC
    assert events[0].headers["ce_source"] == CE_SOURCE
    assert events[0].headers["ce_subject"] == VALID_CONTRACT_ID
    assert events[0].headers["ce_time"] == VALID_MODIFIED_AT
    assert events[0].headers["content-type"] == "application/json"
    value = json.loads(events[0].value)
    assert set(value) == EVENT_FIELDS
    assert value == VALID_EVENT
    assert select_dead_letters(snapshot.get(DLT_TOPIC, []), bericht_id) == []


@stack_only
def test_t2_xsd_invalid_goes_to_dlt() -> None:
    """AC2: an Fte of 1.5 gives xsd_invalid and no event."""
    check_rejected("xsd-invalid", "xsd_invalid")


@stack_only
def test_t3_tampered_goes_to_dlt() -> None:
    """AC2: a body changed after signing gives signature_invalid."""
    check_rejected("tampered", "signature_invalid")


@stack_only
def test_t4_untrusted_goes_to_dlt() -> None:
    """A key outside the truststore gives certificate_untrusted."""
    check_rejected("untrusted", "certificate_untrusted")


@stack_only
def test_t5_unsigned_goes_to_dlt() -> None:
    """A request without Security header gives security_header_invalid."""
    check_rejected("unsigned", "security_header_invalid")


@stack_only
def test_t6_body_not_signed_goes_to_dlt() -> None:
    """A signed Timestamp only gives signature_coverage."""
    check_rejected("body-not-signed", "signature_coverage")


@stack_only
def test_t7_expired_goes_to_dlt() -> None:
    """A past Expires gives timestamp_expired."""
    check_rejected("expired", "timestamp_expired")


@stack_only
def test_t8_resend_gives_two_events_one_id() -> None:
    """A resend gives two events with the same ce_id."""
    bericht_id = send_one("resend", EXIT_OK)
    events = select_events(dump()[EVENT_TOPIC], bericht_id)
    assert len(events) == 2
    assert {event.headers["ce_id"] for event in events} == {bericht_id}


@stack_only
def test_t9_kafka_down_gives_server_fault() -> None:
    """Kafka down gives exit 3 within 28 s and no record, then recovery."""
    kafka("stop")
    try:
        started = time.monotonic()
        down = send("valid")
        elapsed_s = time.monotonic() - started
    finally:
        kafka("start")
        recovered = send_until_ok()
    assert down.exit_code == EXIT_SERVER_FAULT
    assert elapsed_s < KAFKA_DOWN_MAX_S
    assert recovered is not None
    snapshot = dump()
    for bericht_id in down.bericht_ids:
        assert select_events(snapshot.get(EVENT_TOPIC, []), bericht_id) == []
        assert select_dead_letters(snapshot.get(DLT_TOPIC, []), bericht_id) == []
    assert len(select_events(snapshot[EVENT_TOPIC], recovered)) == 1


def send_until_ok() -> str | None:
    """Send valid until exit 0 within the recovery window and return that BerichtId."""
    ok: list[str] = []

    def attempt() -> bool:
        result = send("valid")
        if result.exit_code == EXIT_OK and result.bericht_ids:
            ok.append(result.bericht_ids[0])
        return bool(ok)

    return ok[0] if wait_until(attempt, RECOVERY_WINDOW_S) else None


@stack_only
def test_t10_doctype_goes_to_dlt() -> None:
    """A request with a DOCTYPE gives soap_invalid."""
    check_rejected("doctype", "soap_invalid")
