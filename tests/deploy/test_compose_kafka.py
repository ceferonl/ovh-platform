# SPDX-License-Identifier: MPL-2.0
"""Check the gold topic, the Kafka principals and the listener in the integration overlays."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from tests.deploy.test_compose import COMPOSE_FILE, DEV_OVERRIDE_FILE, DOCKER, render_project
from tests.deploy.test_compose_beelink import PLATFORM_REQUIRED_ENV
from tests.deploy.test_compose_integration import (
    hr_integration_services,
    integration_config,
    integration_services,
    run_just,
)
from tests.deploy.test_compose_login import HR_COMPOSE, PLATFORM_COMPOSE, hr_services, platform_services

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_SCRIPT = REPO_ROOT / "deploy" / "docker" / "kafka-init.sh"
JUSTFILE = REPO_ROOT / "Justfile"
JUST = shutil.which("just")
SECRETS_TOML = REPO_ROOT / "deploy" / "secrets.toml"
TOPIC = "srdp.gold.materialized"
GOLD_TOPIC_LINE = (
    f"topic --topic {TOPIC} --config cleanup.policy=delete"
    " --config retention.ms=604800000 --config retention.bytes=67108864"
    " --config segment.ms=86400000 --config segment.bytes=16777216"
)
INTEGRATION_ONLY = {"kafka", "kafka-init", "gold-event-listener"}
LAKEHOUSE_FILES = (COMPOSE_FILE, DEV_OVERRIDE_FILE, PLATFORM_COMPOSE, HR_COMPOSE)


def jaas(service: str, listener: str) -> str:
    """Return the JAAS config of a listener of a service."""
    env = integration_services()[service]["environment"]
    return env[f"KAFKA_LISTENER_NAME_{listener}_PLAIN_SASL_JAAS_CONFIG"]


def script_lines() -> list[str]:
    """Return the stripped lines of the init script, without continuations."""
    text = INIT_SCRIPT.read_text().replace("\\\n", " ")
    return [" ".join(line.split()) for line in text.splitlines()]


def test_jaas_knows_publisher_and_subscriber() -> None:
    """The INTERNAL JAAS lists both new users and keeps the cdc users."""
    internal = " ".join(jaas("kafka", "INTERNAL").split())
    assert 'user_publisher="${KAFKA_PUBLISHER_PASSWORD:?' in internal
    assert 'user_subscriber="${KAFKA_SUBSCRIBER_PASSWORD:?' in internal
    assert 'user_uc3="${KAFKA_UC3_PASSWORD:?' in internal
    assert 'user_lineage="${KAFKA_LINEAGE_PASSWORD:?' in internal
    assert "user_cdc-connect" in internal
    assert "user_cdc-reader" in internal
    assert "publisher" not in jaas("kafka", "CONTROLLER")


def test_broker_gets_no_loose_passwords() -> None:
    """The broker reads passwords only through its JAAS config."""
    env = integration_services()["kafka"]["environment"]
    assert [key for key in env if key.endswith("_PASSWORD")] == []


def test_code_location_publishes_as_publisher() -> None:
    """The code location publishes gold events as the publisher principal."""
    env = hr_integration_services()["dagster-code-hr"]["environment"]
    assert env["GOLD_EVENTS_BOOTSTRAP_SERVERS"] == "kafka:9092"
    assert env["GOLD_EVENTS_USERNAME"] == "publisher"
    assert env["GOLD_EVENTS_PASSWORD"].startswith("${KAFKA_PUBLISHER_PASSWORD:?")


def test_listener_is_hardened() -> None:
    """The listener runs the hr image read-only without capabilities."""
    listener = integration_services()["gold-event-listener"]
    code = hr_services()["dagster-code-hr"]
    assert listener["read_only"] is True
    assert listener["cap_drop"] == ["ALL"]
    assert listener["security_opt"] == ["no-new-privileges:true"]
    assert "/tmp" in listener["tmpfs"]  # noqa: S108
    assert listener["restart"] == "unless-stopped"
    assert listener["networks"] == ["db"]
    assert listener["command"] == ["python", "-m", "srdp.events.listener"]
    assert listener["container_name"] == "srdp-gold-event-listener"
    assert listener["image"] == code["image"]
    assert listener["build"] == code["build"]
    assert "extends" not in listener


@pytest.mark.parametrize("name", ["kafka", "kafka-init"])
def test_kafka_services_are_hardened(name: str) -> None:
    """Broker and init job drop capabilities, and only the broker joins the integration network."""
    service = integration_services()[name]
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert "/tmp" in service["tmpfs"]  # noqa: S108
    assert service["networks"] == (["db", "integration"] if name == "kafka" else ["db"])
    if name == "kafka-init":
        assert service["read_only"] is True


def test_listener_reads_as_subscriber() -> None:
    """The listener gets the three event variables and no other credential."""
    env = integration_services()["gold-event-listener"]["environment"]
    assert set(env) == {
        "GOLD_EVENTS_BOOTSTRAP_SERVERS",
        "GOLD_EVENTS_USERNAME",
        "GOLD_EVENTS_PASSWORD",
    }
    assert env["GOLD_EVENTS_BOOTSTRAP_SERVERS"] == "kafka:9092"
    assert env["GOLD_EVENTS_USERNAME"] == "subscriber"
    assert env["GOLD_EVENTS_PASSWORD"].startswith("${KAFKA_SUBSCRIBER_PASSWORD:?")


def test_nothing_depends_on_kafka() -> None:
    """No service waits for the broker, so Kafka failure stops nothing."""
    overlays = (platform_services(), hr_services(), integration_services(), hr_integration_services())
    for name, service in [item for services in overlays for item in services.items()]:
        depends = service.get("depends_on", {})
        assert not {"kafka", "kafka-init"} & set(depends), name


def test_kafka_services_publish_no_port() -> None:
    """Broker, init job and listener stay inside the db network."""
    services = integration_services()
    for name in ("kafka", "kafka-init", "gold-event-listener"):
        assert "ports" not in services[name], name


def test_init_creates_gold_topic_before_acls() -> None:
    """The gold topic has its five settings and exists before the first ACL."""
    lines = script_lines()
    assert any(line.startswith(GOLD_TOPIC_LINE) for line in lines)
    topics = [i for i, line in enumerate(lines) if line.startswith("topic ")]
    acls = [i for i, line in enumerate(lines) if line.startswith("acl ")]
    assert max(topics) < min(acls)


def created_topic_policies(tmp_path: Path) -> dict[str, str | None]:
    """Run the init script against stub Kafka tools, and return the cleanup.policy per topic."""
    calls = tmp_path / "calls"
    stubs = {"kafka-topics.sh": f'echo "$*" >> "{calls}"', "kafka-acls.sh": "exit 0"}
    for name, body in stubs.items():
        stub = tmp_path / name
        stub.write_text(f"#!/usr/bin/env bash\n{body}\n")
        stub.chmod(0o755)
    script = INIT_SCRIPT.read_text()
    script = script.replace("/opt/kafka/bin", str(tmp_path))
    script = script.replace("/tmp/admin.properties", str(tmp_path / "admin.properties"))  # noqa: S108
    subprocess.run(  # noqa: S603
        ["bash", "-c", script],  # noqa: S607
        env={**os.environ, "KAFKA_ADMIN_PASSWORD": "synthetic"},
        capture_output=True,
        check=True,
    )
    policies: dict[str, str | None] = {}
    for call in calls.read_text().splitlines():
        args = call.split()
        settings = [args[i + 1] for i, arg in enumerate(args) if arg == "--config"]
        policy = [s.partition("=")[2] for s in settings if s.startswith("cleanup.policy=")]
        policies[args[args.index("--topic") + 1]] = policy[0] if policy else None
    return policies


def test_every_topic_sets_cleanup_policy(tmp_path: Path) -> None:
    """No topic falls back on the cleanup.policy default of the broker."""
    policies = created_topic_policies(tmp_path)
    assert policies
    assert [name for name, policy in policies.items() if policy is None] == []


def test_history_topics_are_never_compacted(tmp_path: Path) -> None:
    """The CDC topics and the contract topics have the policy delete."""
    policies = created_topic_policies(tmp_path)
    history = [
        "hr-cdc.public.organisation_unit",
        "hr-cdc.public.employee",
        "hr-cdc.public.contract",
        "srdp.hr.contract.changed",
        "srdp.hr.contract.changed.dlt",
    ]
    assert {name: policies[name] for name in history} == dict.fromkeys(history, "delete")


def test_init_grants_publisher_and_subscriber() -> None:
    """The script grants the publisher Write and the subscriber Read."""
    lines = script_lines()
    expected = [
        f"acl --allow-principal User:publisher --operation Write --operation Describe --topic {TOPIC}",
        f"acl --allow-principal User:subscriber --operation Read --operation Describe --topic {TOPIC}",
        "acl --allow-principal User:subscriber --operation Read --group gold-event-listener",
    ]
    for line in expected:
        assert line in lines


def test_secrets_list_kafka_principals() -> None:
    """secrets.toml lists both new passwords as 24 alphanumeric characters."""
    secrets = tomllib.loads(SECRETS_TOML.read_text())["secret"]
    found = {(s["secret"], s["key"]): s["format"] for s in secrets}
    for key in ("publisher-password", "subscriber-password", "uc3-password", "lineage-password"):
        assert found[("srdp-kafka", key)] == "alnum:24"


def run_kafka(action: str, service: str) -> subprocess.CompletedProcess[str]:
    """Run `just kafka` without raising on a non-zero exit."""
    assert JUST is not None
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "kafka", action, service],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_kafka_recipe_refuses_other_action() -> None:
    """Kafka exits 2 on an action other than stop or start."""
    result = run_kafka("restart", "kafka")
    assert result.returncode == 2
    assert "kafka: use stop or start" in result.stderr


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_kafka_recipe_refuses_other_service() -> None:
    """Kafka exits 2 on a service other than kafka or the listener."""
    result = run_kafka("stop", "postgres")
    assert result.returncode == 2
    assert "kafka: use stop or start" in result.stderr


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_kafka_recipe_does_not_expand_action(tmp_path: Path) -> None:
    """A shell payload in the action is refused and never runs."""
    marker = tmp_path / "pwned"
    result = run_kafka(f"$(touch {marker})", "kafka")
    assert result.returncode == 2
    assert not marker.exists()


def test_events_recipe_follows_listener_log() -> None:
    """The events recipe follows the log of the listener container."""
    lines = JUSTFILE.read_text().splitlines()
    body = lines[lines.index("events:") + 1]
    assert body.strip() == "docker logs --follow srdp-gold-event-listener"


def test_kafka_recipes_pass_beelink_run() -> None:
    """beelink-run allows the three Kafka recipes."""
    path = REPO_ROOT / "scripts" / "beelink_stack.py"
    spec = importlib.util.spec_from_file_location("beelink_stack_kafka", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["beelink_stack_kafka"] = module
    spec.loader.exec_module(module)
    for recipe in ("events", "kafka", "check-kafka-access"):
        assert module._recipe_allowed(recipe)


def test_lakehouse_files_name_no_kafka() -> None:
    """The platform and HR overlays name no Kafka service, volume or variable."""
    for path in (PLATFORM_COMPOSE, HR_COMPOSE):
        assert "kafka" not in path.read_text().lower(), path.name
        assert "GOLD_EVENTS" not in path.read_text(), path.name


def test_integration_overlay_owns_kafka() -> None:
    """The integration overlay defines the broker, the init job, the listener and the volume."""
    services = integration_services()
    assert all("image" in services[name] for name in INTEGRATION_ONLY)
    assert integration_config()["volumes"]["kafka-data"] == {"name": "srdp-kafka-data"}


@pytest.mark.skipif(DOCKER is None, reason="needs docker compose")
def test_lakehouse_renders_without_kafka(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lakehouse needs no KAFKA_ variable and gives hr no broker."""
    for name in PLATFORM_REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    env = {name: value for name, value in PLATFORM_REQUIRED_ENV.items() if not name.startswith("KAFKA_")}
    services = render_project(tmp_path, env, files=LAKEHOUSE_FILES)["services"]
    assert not INTEGRATION_ONLY & set(services)
    code = services["dagster-code-hr"]["environment"]
    assert [name for name in code if name.endswith("BOOTSTRAP_SERVERS")] == []


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize("args", [("kafka", "stop", "kafka"), ("check-kafka-access",)])
def test_kafka_recipes_load_integration(args: tuple[str, ...]) -> None:
    """The Kafka recipes load the overlay that defines the broker and the listener."""
    assert "-f docker-compose.integration.yml" in run_just("--dry-run", *args).stderr
