# SPDX-License-Identifier: MPL-2.0
"""Spike #165: cost estimate of the managed Kafka spike."""

import importlib.util
import io
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "docs" / "research" / "2026-12-23-managed-kafka-ovhcloud"
NOTE = REPO_ROOT / "docs" / "research" / "2026-12-23-managed-kafka-ovhcloud.md"
CHOICES = REPO_ROOT / "docs" / "reference" / "keuzes-nu-en-later.md"
HEADINGS = [
    "## Samenvatting en advies",
    "## Opzet",
    "## Vraag 1: Debezium in de catalogus",
    "## Vraag 2: authenticatie per client",
    "## Vraag 3: uitval en upgrade",
    "## Vraag 4: kosten en upgrade",
    "## Vraag 5: eigen cluster",
    "## Aan en uit",
    "## Opruimen",
    "## Verschillen met #105",
]
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
FIXED = {("kafka", "production", "b3-8"): Decimal("0.25")}


def load(name: str) -> ModuleType:
    """Import a script of the spike under a name that no other spike uses."""
    module_name = f"managed_kafka_{name}"
    spec = importlib.util.spec_from_file_location(module_name, SPIKE / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cost() -> ModuleType:
    """The cost module."""
    return load("cost")


@pytest.fixture(scope="module")
def spike() -> ModuleType:
    """The spike client module."""
    return load("spike")


def test_cost_rounds_up_started_hours(cost) -> None:
    """A 3-node cluster created 90 minutes ago costs 2 hours times 3 nodes."""
    r = cost.Resource(kind="kafka", plan="production", flavor="b3-8", nodes=3, created_at=NOW - timedelta(minutes=90))
    result = cost.estimate([r], NOW, FIXED)
    assert result.lines[0].hours == 2
    assert result.total == Decimal("1.50")


def test_cost_bills_at_least_one_hour(cost) -> None:
    """A resource created now costs one hour."""
    assert cost.hours_billed(NOW, NOW) == 1


@pytest.mark.parametrize(("minutes", "hours"), [(60, 1), (61, 2), (119, 2), (120, 2), (121, 3)])
def test_hours_billed_boundaries(cost, minutes: int, hours: int) -> None:
    """Started hours round up at the exact hour boundary."""
    assert cost.hours_billed(NOW - timedelta(minutes=minutes), NOW) == hours


@pytest.mark.parametrize(
    "stamp",
    ["2026-12-23T10:00:00", "2026-12-23T10:00:00Z", "2026-12-23T11:00:00+01:00", "2026-12-23T10:00:00.000+00:00"],
)
def test_created_at_offset_forms_parse(cost, stamp: str) -> None:
    """Naive, Z and +01:00 creation times all mean 10:00 UTC and cost 2 hours."""
    r = cost.Resource.model_validate(
        {"kind": "kafka", "plan": "production", "flavor": "b3-8", "nodes": 1, "created_at": stamp}
    )
    assert cost.hours_billed(r.created_at, NOW) == 2


def test_cost_unknown_price_raises(cost) -> None:
    """A resource without a price raises ValueError that names its key."""
    r = cost.Resource(kind="postgresql", plan="essential", flavor="db1-4", nodes=1, created_at=NOW)
    with pytest.raises(ValueError, match="db1-4"):
        cost.estimate([r], NOW, FIXED)


@pytest.mark.parametrize(("total", "count"), [("49.99", 0), ("50.01", 1), ("100.01", 2)])
def test_cost_warnings(cost, total: str, count: int) -> None:
    """The estimate warns above EUR 50 and again above EUR 100."""
    assert len(cost.warnings_for(Decimal(total))) == count


@pytest.mark.parametrize(
    ("key", "nodes", "hourly"),
    [
        (("kafka", "production", "b3-8"), 3, "0.83"),
        (("kafka", "business", "db1-4"), 3, "0.48"),
        (("kafkaConnect", "discovery", "b3-8"), 1, "0.20"),
        (("kafkaConnect", "production", "b3-8"), 3, "0.60"),
        (("postgresql", "essential", "db1-4"), 1, "0.07"),
    ],
)
def test_prices_match_spec_table(cost, key, nodes: int, hourly: str) -> None:
    """The catalogue prices per node add up to the hourly prices of the spec."""
    assert (cost.PRICES[key] * nodes).quantize(Decimal("0.01")) == Decimal(hourly)


def test_prices_have_instance_fallback(cost) -> None:
    """The fallback VM d2-2 has a price."""
    assert cost.PRICES[("instance", "", "d2-2")] > 0


def test_ssl_config_names_user_files(spike) -> None:
    """The SSL config points to the CA and to the cert and key of the user."""
    s = spike.SpikeSettings(bootstrap="b:1", run_id="20261223120000", secrets_dir=Path("/s"))
    assert spike.ssl_config(s, "spike-probe") == {
        "bootstrap.servers": "b:1",
        "security.protocol": "SSL",
        "ssl.ca.location": "/s/ca.pem",
        "ssl.certificate.location": "/s/spike-probe.cert",
        "ssl.key.location": "/s/spike-probe.key",
        "ssl.endpoint.identification.algorithm": "https",
    }


def test_ssl_config_can_skip_hostname_check(spike) -> None:
    """KAFKA_SPIKE_SSL_ENDPOINT_ALGORITHM=none turns the librdkafka hostname check off."""
    s = spike.SpikeSettings(bootstrap="b:1", run_id="20261223120000", ssl_endpoint_algorithm="none")
    assert spike.ssl_config(s, "spike-probe")["ssl.endpoint.identification.algorithm"] == "none"


def test_probe_seq_ignores_other_run(spike) -> None:
    """A probe message of another run gives None."""
    assert spike.probe_seq(b'{"run_id": "A", "seq": 4}', "A") == 4
    assert spike.probe_seq(b'{"run_id": "B", "seq": 4}', "A") is None


def test_probe_seq_ignores_garbage(spike) -> None:
    """A value that is not a probe message gives None."""
    assert spike.probe_seq(b"not json", "A") is None
    assert spike.probe_seq(b'{"run_id": "A", "seq": 0}', "A") is None


CDC_AFTER: dict[str, object] = {"id": 1, "probe_run": "A", "probe_seq": 7, "unit": "HR"}


def envelope(after: dict[str, object] | None) -> bytes:
    """Build a Debezium envelope with schema around an after image."""
    return json.dumps({"schema": {}, "payload": {"before": None, "after": after}}).encode()


def test_cdc_seq_reads_debezium_after(spike) -> None:
    """The CDC parser reads probe_seq from payload.after for its own run only."""
    assert spike.cdc_seq(envelope(CDC_AFTER), "A") == 7
    assert spike.cdc_seq(envelope(CDC_AFTER), "B") is None


def test_cdc_parsers_tolerate_delete_and_garbage(spike) -> None:
    """A delete without after image and a non-JSON value give None."""
    assert spike.cdc_seq(envelope(None), "A") is None
    assert spike.cdc_unit(envelope(None)) is None
    assert spike.cdc_seq(b"", "A") is None
    assert spike.cdc_unit(b"x") is None


def test_cdc_unit_reads_unit(spike) -> None:
    """The unit comes from payload.after."""
    assert spike.cdc_unit(envelope(CDC_AFTER)) == "HR"


def test_cdc_parsers_read_schemaless_value(spike) -> None:
    """A value without schema wrapper, as the managed Connect writes it, gives its after image."""
    value = json.dumps({"before": None, "after": CDC_AFTER, "op": "u"}).encode()
    assert spike.cdc_unit(value) == "HR"
    assert spike.cdc_seq(value, "A") == 7


def test_summarize_counts_loss_and_duplicates(spike) -> None:
    """Gaps not explained by failed sends count as lost; repeats count as duplicates."""
    r = spike.summarize([1, 2, 2, 4], sent=6, failed={5})
    assert (r.received, r.unique, r.duplicates, r.lost, r.failed) == (4, 3, 1, 2, 1)


def test_event_headers_are_cloudevents(spike) -> None:
    """The event carries the binary-mode CloudEvent headers with the run ID as id."""
    headers = dict(spike.event_headers("R"))
    assert headers["ce_id"] == b"R"
    assert headers["ce_specversion"] == b"1.0"
    assert headers["ce_source"] == b"/srdp/kafka-spike"
    assert headers["ce_type"] == b"nl.hhs.kafka-spike.check"
    assert headers["content-type"] == b"application/json"


def test_settings_reject_bad_run_id(spike) -> None:
    """A run ID that is not 14 digits fails at the boundary."""
    with pytest.raises(ValidationError):
        spike.SpikeSettings(bootstrap="b:1", run_id="abc")


def test_settings_read_environment(spike, monkeypatch) -> None:
    """The settings come from KAFKA_SPIKE_ variables."""
    monkeypatch.setenv("KAFKA_SPIKE_BOOTSTRAP", "h:9")
    monkeypatch.setenv("KAFKA_SPIKE_RUN_ID", "20261223120000")
    s = spike.SpikeSettings()
    assert (s.bootstrap, s.secrets_dir) == ("h:9", Path("/secrets"))


def test_summarize_command_reads_two_lines(spike, monkeypatch, capsys) -> None:
    """The summarize command joins the sent line and the received line."""
    lines = '{"sent": 3, "failed": [3]}\n{"received": [1, 1]}\n'
    monkeypatch.setattr(sys, "stdin", io.StringIO(lines))
    assert spike.main(["summarize"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"sent": 3, "received": 2, "unique": 1, "duplicates": 1, "lost": 1, "failed": 1}


def test_consumer_never_commits(spike, monkeypatch) -> None:
    """A consumer does not commit offsets, so a rerun reads from the beginning."""
    seen: list[dict[str, str]] = []
    monkeypatch.setattr(spike, "Consumer", seen.append)
    s = spike.SpikeSettings(bootstrap="b:1", run_id="20261223120000")
    spike.new_consumer(s, "spike-connect", "g")
    assert seen[0]["enable.auto.commit"] == "false"
    assert seen[0]["auto.offset.reset"] == "earliest"


@pytest.mark.parametrize("heading", HEADINGS)
def test_note_answers_each_question(heading: str) -> None:
    """The note has a section for each question of #165 and for the cleanup."""
    assert f"\n{heading}\n" in NOTE.read_text()


def test_note_names_plan_region_and_version() -> None:
    """The note names the plan, the region, the Kafka version and a monthly price."""
    text = NOTE.read_text()
    assert all(term in text for term in ("production", "RBX", "4.2", "per maand"))


def test_note_ends_with_the_advice() -> None:
    """The last level-two heading of the note is the summary with the advice."""
    headings = [line for line in NOTE.read_text().splitlines() if line.startswith("## ")]
    assert headings[-1] == "## Samenvatting en advies"


def test_broker_row_links_the_note() -> None:
    """The Broker row of keuzes-nu-en-later links the spike note."""
    row = next(line for line in CHOICES.read_text().splitlines() if line.startswith("| Broker | Eén Kafka-container"))
    assert "2026-12-23-managed-kafka-ovhcloud.md" in row
