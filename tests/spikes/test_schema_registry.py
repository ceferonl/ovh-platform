# SPDX-License-Identifier: MPL-2.0
"""Spike #166: the Compose project and the recipes of the schema registry spike."""

import importlib.util
import json
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from etl.cdc import parse_change

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "schema-registry"
COMPOSE = SPIKE / "compose.yml"
SPIKE_DOCKERFILE = SPIKE / "connect" / "Dockerfile"
JUSTFILE = REPO_ROOT / "Justfile"
CHOICES = REPO_ROOT / "docs" / "reference" / "keuzes-nu-en-later.md"
RUNNER = SPIKE / "runner"
FIXTURES = SPIKE / "fixtures"
DEMO_CONNECT = REPO_ROOT / "deploy" / "docker" / "hhs-kafka-connect" / "Dockerfile"
DEBEZIUM_VERSION = re.compile(r"^ARG DEBEZIUM_VERSION=.*$", re.MULTILINE)
DEBEZIUM_CHECKSUM = re.compile(r"--checksum=sha256:([0-9a-f]{64}) https://repo1\.maven\.org/\S*debezium")


def recipe_body(name: str) -> str:
    """Return the lines after `<name>:` in the Justfile up to the first empty line."""
    lines = JUSTFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"^{re.escape(name)}\b[^:]*:(?!=)", line))
    body: list[str] = []
    for line in lines[start + 1 :]:
        if not line.strip():
            break
        body.append(line)
    return "\n".join(body)


def test_compose_is_own_project() -> None:
    """The spike compose file runs as project srdp-registry-spike."""
    assert yaml.safe_load(COMPOSE.read_text())["name"] == "srdp-registry-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port, so the demo stack keeps its ports."""
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    assert all("ports" not in service for service in services.values())


def test_debezium_pin_matches_demo() -> None:
    """The spike connect image uses the Debezium version and checksum of the demo image."""
    spike, demo = SPIKE_DOCKERFILE.read_text(), DEMO_CONNECT.read_text()
    assert DEBEZIUM_VERSION.search(spike)
    assert DEBEZIUM_VERSION.search(spike).group() == DEBEZIUM_VERSION.search(demo).group()
    assert DEBEZIUM_CHECKSUM.search(spike)
    assert DEBEZIUM_CHECKSUM.search(spike).group(1) == DEBEZIUM_CHECKSUM.search(demo).group(1)


def test_run_recipe_starts_from_empty() -> None:
    """spike-registry-run removes the volumes of an earlier run first."""
    body = recipe_body("spike-registry-run")
    assert "down -v" in body
    assert body.index("down -v") < body.index("up -d")


def test_run_recipe_evolves_after_bronze() -> None:
    """spike-registry-run runs the compatible change, then the breaking change, after bronze."""
    body = recipe_body("spike-registry-run")
    assert body.index("bronze") < body.index("ADD COLUMN opmerking") < body.index("DROP COLUMN kostenplaats")


def test_break_connector_starts_between_steps() -> None:
    """The break connector is created after ADD COLUMN opmerking and before DROP COLUMN kostenplaats."""
    body = recipe_body("spike-registry-run")
    assert body.index("ADD COLUMN opmerking") < body.index("connect.sh break") < body.index("DROP COLUMN kostenplaats")


def test_run_recipe_mode_defaults_to_full() -> None:
    """spike-registry-run takes a mode parameter that defaults to full."""
    assert re.search(r"^spike-registry-run mode='full':", JUSTFILE.read_text(), re.MULTILINE)


def test_connect_closed_key_only_in_closed_mode() -> None:
    """connect.sh adds object.additional.properties only inside the closed-mode branch."""
    text = (SPIKE / "connect" / "connect.sh").read_text()
    assert text.count("object.additional.properties") == 2
    assert text.index("== closed") < text.index("value.converter.object.additional.properties")


def test_close_schema_forbids_extra_properties(spike) -> None:
    """close_schema adds additionalProperties=false and keeps the input unchanged."""
    original = {"type": "object"}
    assert spike.close_schema(original) == {"type": "object", "additionalProperties": False}
    assert original == {"type": "object"}


def test_recipes_skip_demo_compose() -> None:
    """The spike recipes name no compose file under deploy/docker."""
    for name in ("spike-registry-run", "spike-registry-down"):
        body = recipe_body(name)
        assert body
        assert "deploy/docker" not in body


def load_runner(name: str) -> ModuleType:
    """Import a runner script of the spike under a name that no other spike uses."""
    module_name = f"schema_registry_{name}"
    spec = importlib.util.spec_from_file_location(module_name, RUNNER / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def decode() -> ModuleType:
    """The decode module."""
    return load_runner("decode")


@pytest.fixture
def spike(decode: ModuleType, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The CLI module, with `decode` importable under its plain name."""
    monkeypatch.setitem(sys.modules, "decode", decode)
    return load_runner("spike")


FIXTURE_SCHEMA = json.loads((FIXTURES / "contract-value.schema.json").read_text())
FIXTURE_MESSAGE = (FIXTURES / "contract-value.message.json").read_bytes()
FIXTURE_PREFIX = bytes.fromhex((FIXTURES / "contract-value.prefix.hex").read_text().strip())


def after_fields(decode: ModuleType, json_schema: dict) -> dict:
    """Return the fields of the `after` struct by name."""
    after = next(f for f in decode.struct_schema(json_schema).fields if f.field == "after")
    return {f.field: f for f in after.fields}


def test_split_value_reads_prefix(decode) -> None:
    """The schema ID and payload come from the 5-byte prefix of the fixture."""
    assert decode.split_value(FIXTURE_PREFIX + FIXTURE_MESSAGE, 0, 0) == (4, FIXTURE_MESSAGE)


def test_split_value_no_prefix_names_offset(decode) -> None:
    """A value without the 0x00 prefix raises ValueError naming partition and offset."""
    with pytest.raises(ValueError, match="partition 0 offset 7"):
        decode.split_value(b'{"op":"r"}', 0, 7)


def test_split_value_short_names_offset(decode) -> None:
    """A value of fewer than 5 bytes raises ValueError naming partition and offset."""
    with pytest.raises(ValueError, match="partition 2 offset 9"):
        decode.split_value(b"\x00\x00\x00", 2, 9)


def test_struct_schema_keeps_semantic_names(decode) -> None:
    """The fixture schema maps startdatum to Date and fte to Decimal with its scale."""
    fields = after_fields(decode, FIXTURE_SCHEMA)
    assert fields["startdatum"].name == "io.debezium.time.Date"
    assert fields["fte"].name == "org.apache.kafka.connect.data.Decimal"
    assert fields["fte"].parameters["scale"] == "4"


def test_struct_schema_orders_by_connect_index(decode) -> None:
    """The fields follow the column order of the table, not the order of the JSON object."""
    names = list(after_fields(decode, FIXTURE_SCHEMA))
    assert names == [
        "contract_id", "employee_id", "org_unit_id", "kostenplaats", "contracttype", "fte", "startdatum",
        "einddatum", "mutatiedatum",
    ]  # fmt: skip


def test_plain_field_has_no_semantic_name(decode) -> None:
    """A property without Connect annotation gets name None."""
    schema = {"properties": {"after": {"type": "object", "properties": {"d": {"type": "integer"}}}}}
    assert after_fields(decode, schema)["d"].name is None


def test_delete_variant_still_has_fields(decode) -> None:
    """An after that is oneOf null or object yields the object fields."""
    obj = {"type": "object", "properties": {"k": {"type": "string", "connect.index": 0}}}
    schema = {"properties": {"after": {"oneOf": [obj, {"type": "null"}]}, "before": {"oneOf": [{"type": "null"}, obj]}}}
    assert list(after_fields(decode, schema)) == ["k"]
    before = next(f for f in decode.struct_schema(schema).fields if f.field == "before")
    assert [f.field for f in before.fields] == ["k"]


def test_fixture_message_parses_to_bronze(decode) -> None:
    """parse_change reads the rebuilt envelope of the fixture into a bronze row."""
    envelope = decode.inline_envelope(FIXTURE_MESSAGE, decode.struct_schema(FIXTURE_SCHEMA))
    row = parse_change(envelope, "contract_id", 0, 0)
    assert row["contract_id"] == "C001"
    assert row["fte"] == Decimal("1.0000")
    assert row["startdatum"] == date(2024, 9, 1)
    assert row["einddatum"] is None


def test_fixture_without_semantics_gives_int(decode) -> None:
    """Without the Date title the start date stays an int, so a comparison reports it."""
    schema = json.loads(json.dumps(FIXTURE_SCHEMA))
    for variant in schema["properties"]["after"]["oneOf"][1]["properties"]["startdatum"]["oneOf"]:
        variant.pop("title", None)
    envelope = decode.inline_envelope(FIXTURE_MESSAGE, decode.struct_schema(schema))
    assert parse_change(envelope, "contract_id", 0, 0)["startdatum"] == 19967


def test_task_failure_summary(decode) -> None:
    """A FAILED task gives its state and the first line of its trace."""
    status = {
        "name": "hr-cdc-registry",
        "connector": {"state": "RUNNING"},
        "tasks": [{"id": 0, "state": "FAILED", "trace": "org.apache.kafka.connect.errors.DataException: x\n\tat a.b"}],
    }
    assert decode.task_failure_summary(status) == [
        decode.TaskState(
            connector="hr-cdc-registry", state="FAILED", trace="org.apache.kafka.connect.errors.DataException: x"
        )
    ]


def test_task_summary_running_has_no_trace(decode) -> None:
    """A running task has no trace."""
    status = {"name": "c", "tasks": [{"id": 0, "state": "RUNNING"}]}
    assert decode.task_failure_summary(status) == [decode.TaskState(connector="c", state="RUNNING", trace=None)]


def test_connector_state_reads_connector_level(decode) -> None:
    """A FAILED connector without tasks still gives its state."""
    assert decode.connector_state({"name": "c", "connector": {"state": "FAILED"}, "tasks": []}) == "FAILED"


def test_connector_state_missing_is_unknown(decode) -> None:
    """A status without a connector block gives UNKNOWN."""
    assert decode.connector_state({"name": "c", "tasks": []}) == "UNKNOWN"


def test_average_size(decode) -> None:
    """The average of 2 and 4 bytes is 3.0."""
    assert decode.average_size([b"ab", b"abcd"]) == 3.0


def test_main_rejects_unknown_command(spike) -> None:
    """An unknown command gives exit code 2."""
    assert spike.main(["nope"]) == 2


HEADINGS = [
    "## Versies en omgeving",
    "## Opzet en herhalen",
    "## Vraag 1: Debezium en Bronze",
    "## Vraag 2: brekende wijziging",
    "## Vraag 3: CloudEvents en Camel",
    "## Vraag 4: formaat",
    "## Vraag 5: registry bij OVHcloud",
    "## Vraag 6: geheugen en beheer",
    "## Wat werkt, wat een omweg vraagt en wat faalt",
    "## Opruimen",
    "## Samenvatting en advies",
]


def note() -> Path:
    """The one research note of this spike."""
    (path,) = (REPO_ROOT / "docs" / "research").glob("*-schema-registry-apicurio.md")
    return path


@pytest.mark.parametrize("heading", HEADINGS)
def test_note_has_section(heading: str) -> None:
    """The note has a section for each question of #166 and for the cleanup."""
    assert heading in note().read_text().splitlines()


def test_note_ends_with_the_advice() -> None:
    """The last level-two heading of the note is the summary with the advice."""
    headings = [line for line in note().read_text().splitlines() if line.startswith("## ")]
    assert headings[-1] == "## Samenvatting en advies"


def test_note_names_the_run_command() -> None:
    """The note names just spike-registry-run and just spike-registry-down."""
    text = note().read_text()
    assert "just spike-registry-run" in text
    assert "just spike-registry-down" in text


def test_note_names_versions() -> None:
    """The note names Apicurio 3., Debezium 3.8.0.Final and Kafka 4.4.0."""
    text = note().read_text()
    assert "Apicurio Registry 3." in text
    assert "3.8.0.Final" in text
    assert "4.4.0" in text


def test_schema_row_links_the_note() -> None:
    """The Berichtschema's row of the Integratie table links the note and is no longer untested."""
    row = next(
        line
        for line in CHOICES.read_text().splitlines()
        if line.startswith("| Berichtschema's | JSON met het schema in elk bericht")
    )
    assert note().name in row
    assert "Niet getest" not in row
