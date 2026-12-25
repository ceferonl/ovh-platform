# SPDX-License-Identifier: MPL-2.0
"""Check the UC3 services of the pad D overlay, its Kafka grants and its database."""

import os
import re
import runpy
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from tests.deploy.test_compose import COMPOSE_FILE, render_project
from tests.deploy.test_compose_beelink import BEELINK_INTEGRATION_FILE, DOCKER_DIR, PLATFORM_REQUIRED_ENV, beelink_files
from tests.deploy.test_compose_integration import JUST, refused_before_compose, run_just

PLATFORM_COMPOSE = DOCKER_DIR / "docker-compose.platform.yml"
HR_COMPOSE = DOCKER_DIR / "docker-compose.hr.yml"
INTEGRATION_COMPOSE = DOCKER_DIR / "docker-compose.integration.yml"
HR_INTEGRATION_COMPOSE = DOCKER_DIR / "docker-compose.hr-integration.yml"
STACK_SCRIPT = DOCKER_DIR.parents[1] / "scripts" / "beelink_stack.py"
INTEGRATION_SETUP = DOCKER_DIR / "integration-setup.toml"
KAFKA_INIT = DOCKER_DIR / "kafka-init.sh"
KEYS_SCRIPT = DOCKER_DIR / "uc3-sftp-receiver" / "keys.sh"
INTEGRATION_FILES = (COMPOSE_FILE, PLATFORM_COMPOSE, HR_COMPOSE, INTEGRATION_COMPOSE, HR_INTEGRATION_COMPOSE)
UC3_SERVICES = ["uc3-setup", "uc3-sftp-keys", "uc3-sftp-receiver", "uc3-camel", "uc3-replay"]
CAMEL_SERVICES = ["uc3-camel", "uc3-replay"]
GATEWAY_URL = "http://gravitee-gateway:8082/v2/oeapi"

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker compose")


@pytest.fixture
def project(tmp_path: Path) -> dict[str, Any]:
    """The pad D project with the uc3-replay and monitoring profiles and no optional variable set."""
    return render_project(tmp_path, PLATFORM_REQUIRED_ENV, "uc3-replay", "monitoring", files=INTEGRATION_FILES)


@pytest.fixture
def services(project: dict[str, Any]) -> dict[str, Any]:
    """The resolved services of the pad D project."""
    return project["services"]


def init_lines() -> list[str]:
    """Return the lines of the Kafka init script, without continuations."""
    text = KAFKA_INIT.read_text().replace("\\\n", " ")
    return [" ".join(line.split()) for line in text.splitlines()]


@pytest.mark.parametrize("name", UC3_SERVICES)
def test_uc3_service_is_hardened(services: dict[str, Any], name: str) -> None:
    """Every UC3 service drops all capabilities, forbids new privileges and publishes no port."""
    service = services[name]
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert "ports" not in service


@pytest.mark.parametrize("name", UC3_SERVICES)
def test_uc3_service_has_no_image_tag(name: str) -> None:
    """The source file gives a build and no image, so no pull is needed."""
    source = INTEGRATION_COMPOSE.read_text()
    block = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S)", source, re.MULTILINE | re.DOTALL)
    assert block is not None
    assert "    image:" not in block.group(1)


@pytest.mark.parametrize("name", CAMEL_SERVICES)
def test_camel_is_read_only_with_tmp(services: dict[str, Any], name: str) -> None:
    """The Camel services run read-only as 65532 with a tmpfs /tmp."""
    service = services[name]
    assert service["read_only"] is True
    assert str(service["user"]) == "65532"
    assert service["tmpfs"] == ["/tmp"]  # noqa: S108


def test_camel_networks_skip_dagster(services: dict[str, Any]) -> None:
    """The Camel services share no network with the Dagster services."""
    dagster = set(services["dagster-webserver"]["networks"]) | set(services["dagster-code-hr"]["networks"])
    for name in CAMEL_SERVICES:
        assert set(services[name]["networks"]).isdisjoint(dagster), name


def test_integration_network_members(services: dict[str, Any]) -> None:
    """Exactly Kafka, Postgres, Traefik, the gateway and the two Camel services join integration."""
    members = {name for name, service in services.items() if "integration" in service.get("networks", {})}
    assert members == {"kafka", "postgres", "traefik", "gravitee-gateway", "uc3-camel", "uc3-replay"}


def test_uc3_metrics_network_members(services: dict[str, Any]) -> None:
    """Only Prometheus and uc3-camel join the uc3-metrics network."""
    members = {name for name, service in services.items() if "uc3-metrics" in service.get("networks", {})}
    assert members == {"prometheus", "uc3-camel"}


def test_receiver_only_on_uc3_network(services: dict[str, Any]) -> None:
    """The receiver is reachable on the uc3 network only."""
    assert set(services["uc3-sftp-receiver"]["networks"]) == {"uc3"}


def test_traefik_has_auth_alias_twice(services: dict[str, Any]) -> None:
    """Traefik answers auth.<domain> on app and on integration."""
    networks = services["traefik"]["networks"]
    for name in ("app", "integration"):
        assert any(alias.startswith("auth.") for alias in networks[name]["aliases"]), name


def test_camel_does_not_depend_on_kafka(services: dict[str, Any]) -> None:
    """A Kafka or receiver failure does not stop uc3-camel from starting."""
    depends = set(services["uc3-camel"]["depends_on"])
    assert depends == {"uc3-setup", "uc3-sftp-keys"}
    assert services["uc3-camel"]["restart"] == "unless-stopped"


def test_replay_starts_only_on_demand(services: dict[str, Any]) -> None:
    """uc3-replay sits in its own profile, never restarts and stops after 15 s idle."""
    replay = services["uc3-replay"]
    assert replay["profiles"] == ["uc3-replay"]
    assert replay["restart"] == "no"
    assert replay["environment"]["CAMEL_MAIN_DURATIONMAXIDLESECONDS"] == "15"
    assert "replay.camel.yaml" in replay["environment"]["CAMEL_MAIN_ROUTESINCLUDEPATTERN"]
    assert "gold-event.camel.yaml" not in replay["environment"]["CAMEL_MAIN_ROUTESINCLUDEPATTERN"]


def test_camel_never_halts(services: dict[str, Any]) -> None:
    """Only a test sets UC3_HALT_AFTER_WRITE."""
    for name in CAMEL_SERVICES:
        assert "UC3_HALT_AFTER_WRITE" not in services[name]["environment"], name


@pytest.mark.parametrize("name", CAMEL_SERVICES)
def test_camel_gets_only_client_key(services: dict[str, Any], name: str) -> None:
    """Camel holds the client key and the client key volume, and never the host key."""
    service = services[name]
    assert "UC3_SFTP_HOST_PRIVATE_KEY" not in service["environment"]
    assert "UC3_SFTP_CLIENT_PRIVATE_KEY" in service["environment"]
    keys = [volume for volume in service["volumes"] if volume["target"] == "/run/uc3-keys"]
    assert [(volume["source"], volume["read_only"]) for volume in keys] == [("uc3-client-keys", True)]
    assert all(volume["source"] != "uc3-server-keys" for volume in service["volumes"])


def test_receiver_gets_only_host_key(services: dict[str, Any]) -> None:
    """The receiver holds the host key and the read-only server key volume, never the client key."""
    receiver = services["uc3-sftp-receiver"]
    assert "UC3_SFTP_CLIENT_PRIVATE_KEY" not in receiver["environment"]
    assert "UC3_SFTP_HOST_PRIVATE_KEY" in receiver["environment"]
    mounts = {volume["source"]: volume for volume in receiver["volumes"]}
    assert mounts["uc3-server-keys"]["read_only"] is True
    assert set(mounts) == {"uc3-server-keys", "uc3-sftp-data"}


def test_keys_service_has_no_network(services: dict[str, Any]) -> None:
    """The key writer needs no network and starts the script as entrypoint."""
    keys = services["uc3-sftp-keys"]
    assert keys["network_mode"] == "none"
    assert keys["entrypoint"] == ["/usr/local/bin/keys.sh"]
    assert keys["read_only"] is True
    assert keys["restart"] == "on-failure"


@pytest.mark.parametrize("name", CAMEL_SERVICES)
def test_client_ids_may_be_empty(services: dict[str, Any], name: str) -> None:
    """Without UC3_CLIENT_ID and UC3_CLIENT_SECRET the stack still renders."""
    env = services[name]["environment"]
    assert env["UC3_CLIENT_ID"] == ""
    assert env["UC3_CLIENT_SECRET"] == ""


@pytest.mark.parametrize("name", CAMEL_SERVICES)
def test_camel_calls_gateway_directly(services: dict[str, Any], name: str) -> None:
    """Camel asks the gateway, not Traefik, and fetches its token at auth.<domain>."""
    env = services[name]["environment"]
    assert env["UC3_OEAPI_BASE_URL"] == GATEWAY_URL
    assert env["UC3_TOKEN_URL"].startswith("https://auth.")
    assert env["UC3_TOKEN_URL"].endswith("/oauth/v2/token")


def test_code_location_reads_as_lineage(services: dict[str, Any]) -> None:
    """dagster-code-hr reads the delivery topic as the principal lineage."""
    env = services["dagster-code-hr"]["environment"]
    assert env["UC3_EVENTS_BOOTSTRAP_SERVERS"] == "kafka:9092"
    assert env["UC3_EVENTS_USERNAME"] == "lineage"
    assert env["UC3_EVENTS_PASSWORD"] == PLATFORM_REQUIRED_ENV["KAFKA_LINEAGE_PASSWORD"]
    assert env["UC3_SFTP_LINEAGE_NAMESPACE"] == "sftp://uc3-sftp-receiver:2222"
    assert env["UC3_OEAPI_LINEAGE_NAMESPACE"] == "https://api.srdp.localhost"


def test_setup_mounts_integration_config(services: dict[str, Any]) -> None:
    """uc3-setup reads its own setup file and mounts no DuckLake volume."""
    setup = services["uc3-setup"]
    assert setup["container_name"] == "srdp-uc3-setup"
    assert [(volume["source"], volume["target"]) for volume in setup["volumes"]] == [
        (str(INTEGRATION_SETUP), "/etc/srdp/srdp.toml")
    ]
    assert "SETUP_PASSWORDS__UC3" in setup["environment"]
    assert "SETUP_PASSWORDS__ZITADEL" not in setup["environment"]
    assert set(setup["depends_on"]) == {"postgres"}
    assert setup["restart"] == "on-failure"


def test_pad_d_setup_has_one_uc3_database() -> None:
    """The setup file manages one database, uc3, owned by role uc3, without a DuckLake catalog."""
    setup = tomllib.loads(INTEGRATION_SETUP.read_text())["setup"]
    assert setup["manage_databases"] is True
    assert setup["databases"] == [{"name": "uc3", "role": "uc3", "ducklake_catalog": False}]


def test_init_creates_uc3_topics_before_acls() -> None:
    """Both UC3 topics exist before the first ACL, with the configs of the spec."""
    lines = init_lines()
    first_acl = next(i for i, line in enumerate(lines) if line.startswith("acl "))
    dlt = next(i for i, line in enumerate(lines) if line.startswith("topic --topic srdp.uc3.dlt "))
    delivered = next(i for i, line in enumerate(lines) if line.startswith("topic --topic srdp.uc3.delivered "))
    assert dlt < first_acl
    assert delivered < first_acl
    assert lines[dlt] == (
        "topic --topic srdp.uc3.dlt --config cleanup.policy=delete --config retention.ms=2592000000"
        " --config retention.bytes=67108864 --config segment.ms=86400000"
    )
    assert lines[delivered] == (
        "topic --topic srdp.uc3.delivered --config cleanup.policy=delete --config retention.ms=604800000"
        " --config retention.bytes=67108864 --config segment.ms=86400000 --config segment.bytes=16777216"
    )


def test_init_grants_uc3_and_lineage() -> None:
    """The ACLs of uc3 and lineage match the tables of the spec, and uc3 cannot write gold events."""
    lines = init_lines()
    expected = [
        "--allow-principal User:uc3 --operation Read --operation Describe --topic srdp.gold.materialized",
        "--allow-principal User:uc3 --operation Read --group uc3-hr-csv-delivery",
        "--allow-principal User:uc3 --operation Read --operation Write --operation Describe --topic srdp.uc3.dlt",
        "--allow-principal User:uc3 --operation Write --operation Describe --topic srdp.uc3.delivered",
        "--allow-principal User:uc3 --operation Read --group uc3-replay",
        "--allow-principal User:lineage --operation Read --operation Describe --topic srdp.uc3.delivered",
        "--allow-principal User:lineage --operation Read --group uc3-delivery-sensor",
    ]
    for grant in expected:
        assert f"acl {grant}" in lines, grant
    uc3_gold = [line for line in lines if "User:uc3" in line and "srdp.gold.materialized" in line]
    assert all("Write" not in line for line in uc3_gold)
    assert sum("User:uc3 " in line for line in lines) == 5
    assert sum("User:lineage " in line for line in lines) == 2


def test_known_hosts_line_names_port() -> None:
    """keys.sh writes known_hosts as [uc3-sftp-receiver]:2222 <key type> <key>."""
    script = KEYS_SCRIPT.read_text()
    assert "printf '[uc3-sftp-receiver]:2222 %s\\n' \"$host_pub\"" in script


def test_uc3_replay_bind_mounts_have_z(tmp_path: Path) -> None:
    """Every bind mount of uc3-replay on the Beelink carries the SELinux label z, read-only."""
    replay = render_project(tmp_path, PLATFORM_REQUIRED_ENV, "uc3-replay", files=tuple(beelink_files()))["services"][
        "uc3-replay"
    ]
    binds = [volume for volume in replay["volumes"] if volume["type"] == "bind"]
    assert binds
    for mount in binds:
        assert mount["read_only"] is True
        assert mount["bind"]["selinux"] == "z"


def test_beelink_file_lists_uc3_services() -> None:
    """The Beelink integration override names the three UC3 services that bind-mount files."""
    text = BEELINK_INTEGRATION_FILE.read_text()
    for name in ("uc3-setup", "uc3-camel", "uc3-replay"):
        assert f"\n  {name}:\n" in text


UC3_RECIPES = (
    "uc3",
    "uc3-replay",
    "uc3-schedule",
    "uc3-chain",
    "uc3-dlt",
    "uc3-files",
    "uc3-reset",
    "check-uc3",
)
RECIPE_ARGS = {"uc3": ("stop", "uc3-camel"), "uc3-schedule": ("on",)}
needs_just = pytest.mark.skipif(JUST is None, reason="needs just")


@needs_just
def test_demo_uc3_refuses_other_action(tmp_path: Path) -> None:
    """An action other than stop or start exits 2 before Compose runs."""
    result = refused_before_compose(tmp_path, "uc3", "restart", "uc3-camel")
    assert result.returncode == 2


@needs_just
def test_demo_uc3_refuses_other_service(tmp_path: Path) -> None:
    """A service other than uc3-camel or uc3-sftp-receiver exits 2 before Compose runs."""
    result = refused_before_compose(tmp_path, "uc3", "stop", "kafka")
    assert result.returncode == 2


@needs_just
def test_replay_refuses_other_mode(tmp_path: Path) -> None:
    """A mode other than halt-after-write exits 2, names the mode and runs no docker."""
    result = refused_before_compose(tmp_path, "uc3-replay", "1;id")
    assert result.returncode == 2
    assert "1;id" in result.stderr


@needs_just
def test_halt_only_with_halt_mode() -> None:
    """The dry run sets UC3_HALT_AFTER_WRITE only for the mode halt-after-write."""
    assert "UC3_HALT_AFTER_WRITE=true" in run_just("--dry-run", "uc3-replay", "halt-after-write").stderr
    assert "UC3_HALT_AFTER_WRITE" not in run_just("--dry-run", "uc3-replay").stderr


@needs_just
def test_replay_restarts_camel_after_run() -> None:
    """The dry run starts uc3-camel after the run line and exits with the run code."""
    lines = run_just("--dry-run", "uc3-replay").stderr.splitlines()
    run_at = next(i for i, line in enumerate(lines) if "--name srdp-uc3-replay" in line)
    start_at = next(i for i, line in enumerate(lines) if "start uc3-camel" in line)
    assert "|| rc=$?" in lines[run_at]
    assert start_at > run_at
    assert 'exit "$rc"' in lines[start_at:]


REPLAY_LOG = """\
Step 1/9 : FROM dhi.io/maven:3-jdk21-dev
[main] INFO org.apache.camel.main.MainSupport - Apache Camel (Main) 4.22.3 is starting
[main] INFO org.apache.kafka.clients.consumer.ConsumerConfig - ConsumerConfig values:
[Camel (uc3-camel) thread #1 - KafkaConsumer[srdp.uc3.dlt]] INFO uc3-deliver - wrote hr-medewerkers-r1.csv with 1 rows
[Camel (uc3-camel) thread #1 - KafkaConsumer[srdp.uc3.dlt]] INFO uc3-report - reported hr-medewerkers-r1.csv ce_id=r1:gold/hr_employee
[main] ERROR org.example.integration.uc3.ReplayAbort - replay stops at event r2:gold/hr_employee
[main] INFO org.apache.camel.impl.engine.AbstractCamelContext - Apache Camel 4.22.3 (uc3-camel) shutdown in 5ms
"""


def run_fake_replay(tmp_path: Path, exit_code: int) -> subprocess.CompletedProcess[str]:
    """Run uc3-replay with a fake docker whose run prints REPLAY_LOG and exits with the code."""
    (tmp_path / "replay.log").write_text(REPLAY_LOG)
    fake = tmp_path / "docker"
    fake.write_text(
        f'#!/bin/sh\ncase " $* " in *" run "*) cat {tmp_path}/replay.log; exit {exit_code};; esac\nexit 0\n'
    )
    fake.chmod(0o755)
    return run_just("uc3-replay", path=f"{tmp_path}:{os.environ['PATH']}")


@needs_just
def test_replay_shows_only_the_outcome(tmp_path: Path) -> None:
    """A replay with exit code 0 prints the UC3 log lines and no build or Camel startup lines."""
    result = run_fake_replay(tmp_path, 0)
    assert result.returncode == 0
    assert "INFO uc3-deliver - wrote hr-medewerkers-r1.csv with 1 rows" in result.stdout
    assert "INFO uc3-report - reported hr-medewerkers-r1.csv" in result.stdout
    assert "KafkaConsumer[srdp.uc3.dlt]" not in result.stdout
    for noise in ("Step 1/9", "Apache Camel", "ConsumerConfig"):
        assert noise not in result.stdout + result.stderr


@needs_just
@pytest.mark.parametrize("exit_code", [1, 137])
def test_failed_replay_shows_full_log(tmp_path: Path, exit_code: int) -> None:
    """A replay with another exit code keeps that code and prints the full log on stderr."""
    result = run_fake_replay(tmp_path, exit_code)
    assert result.returncode == exit_code
    assert REPLAY_LOG in result.stderr
    assert f"exit code {exit_code}" in result.stderr


@needs_just
def test_schedule_refuses_other_state(tmp_path: Path) -> None:
    """A state other than on or off exits 2 before Compose runs."""
    assert refused_before_compose(tmp_path, "uc3-schedule", "pause").returncode == 2


@needs_just
def test_files_refuses_other_name(tmp_path: Path) -> None:
    """A name outside the CSV pattern exits 2 before Compose runs."""
    assert refused_before_compose(tmp_path, "uc3-files", "../etc/passwd").returncode == 2


@needs_just
def test_check_refuses_other_args(tmp_path: Path) -> None:
    """Arguments other than deliveries <ce_id> exit 2 before Compose runs."""
    assert refused_before_compose(tmp_path, "check-uc3", "deliveries", "x;id").returncode == 2
    assert refused_before_compose(tmp_path, "check-uc3", "other").returncode == 2


@needs_just
def test_check_passes_valid_ce_id() -> None:
    """A valid ce_id reaches the dry-run command line."""
    out = run_just("--dry-run", "check-uc3", "deliveries", "0a-1f:gold/hr_employee").stderr
    assert "etl.cli check-uc3" in out


@needs_just
def test_check_without_args_guards_empty_array() -> None:
    """Without arguments the recipe expands the empty array in a way that bash 3.2 accepts under set -u."""
    out = run_just("--dry-run", "check-uc3").stderr
    assert 'etl.cli check-uc3 ${parts[@]+"${parts[@]}"}' in out


@needs_just
def test_uc3_recipes_pass_beelink_run() -> None:
    """Every UC3 recipe is on the list of recipes that beelink-run accepts."""
    assert set(UC3_RECIPES) <= runpy.run_path(str(STACK_SCRIPT))["ALLOWED_RECIPES"]
    listed = run_just("--summary").stdout.split()
    assert set(UC3_RECIPES) <= set(listed)


@needs_just
@pytest.mark.parametrize("recipe", UC3_RECIPES)
def test_uc3_recipe_picks_compose_like_zitadel(recipe: str) -> None:
    """Each recipe uses COMPOSE_FILE when set, else integration_compose, and sets the domain variables."""
    out = run_just("--dry-run", recipe, *RECIPE_ARGS.get(recipe, ())).stderr
    assert 'if [ -n "${COMPOSE_FILE:-}" ]; then compose="docker compose"; else compose="docker compose -f' in out
    assert "docker-compose.integration.yml" in out
    assert "SRDP_LOGIN_PUBLIC_HOST=" in out
    assert "SRDP_DOMAIN=" in out
