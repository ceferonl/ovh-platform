# SPDX-License-Identifier: MPL-2.0
"""Check the pad D overlay: Gravitee APIM in front of the OEAPI router."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_compose_login import DOMAIN, JUSTFILE, REPO_ROOT, routing

INTEGRATION_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.integration.yml"
HR_INTEGRATION_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.hr-integration.yml"
BASE_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.yml"
MANAGEMENT_CONFIG = REPO_ROOT / "config" / "gravitee" / "management-api.yml"
KAFKA_CONNECT = REPO_ROOT / "deploy" / "docker" / "kafka-connect"
ROUTING_MOUNT = "../../config/traefik/dynamic/gateway.yml:/etc/traefik/dynamic/gateway.yml:ro"
GRAVITEE_SECRETS = {"GRAVITEE_DB_PASSWORD", "GRAVITEE_ADMIN_PASSWORD", "GRAVITEE_JWT_SECRET", "GRAVITEE_NODE_PASSWORD"}
PLATFORM_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.platform.yml"
KAFKA_INIT = REPO_ROOT / "deploy" / "docker" / "kafka-init.sh"
SECRETS_TOML = REPO_ROOT / "deploy" / "secrets.toml"
SOAP_SECRETS = {"SOAP_SENDER_KEYSTORE_PASSWORD", "SOAP_TRUSTSTORE_PASSWORD", "KAFKA_CAMEL_SOAP_PASSWORD"}
SOAP_TOPICS = ("srdp.hr.contract.changed", "srdp.hr.contract.changed.dlt")
JUST = shutil.which("just")
SOAP_RECIPES = (("soap-send", "valid"), ("hr-contract-events", "dump"))
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


class OverlayLoader(yaml.SafeLoader):
    """Safe YAML loader that reads a Compose merge tag such as !override as its plain value."""


def _construct_tagged(loader: OverlayLoader, tag_suffix: str, node: yaml.Node) -> Any:
    """Return the value under a Compose merge tag."""
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


OverlayLoader.add_multi_constructor("!", _construct_tagged)


def integration_config() -> dict[str, Any]:
    """Load the pad D overlay without interpolating it."""
    return yaml.load(INTEGRATION_COMPOSE.read_text(), Loader=OverlayLoader)  # noqa: S506


def integration_services() -> dict[str, Any]:
    """Load the services of the pad D overlay without interpolating it."""
    return integration_config()["services"]


def gateway_routing() -> dict[str, Any]:
    """Return the pad D routing file with SRDP_DOMAIN rendered."""
    return routing("gateway.yml")


def test_every_pad_d_image_is_pinned() -> None:
    """Every image of the overlay is pinned by digest."""
    images = {name: service["image"] for name, service in integration_services().items() if "image" in service}
    assert images
    assert {name: image for name, image in images.items() if not DIGEST.search(image)} == {}


def test_gravitee_routers_run_no_middleware() -> None:
    """The gateway validates the JWT itself and the portal is public."""
    routers = gateway_routing()["routers"]
    assert set(routers) == {"gravitee-gateway", "gravitee-portal", "gravitee-portal-api"}
    assert [name for name, router in routers.items() if "middlewares" in router or "entryPoints" in router] == []


def test_gravitee_hosts_are_gateway_and_portal() -> None:
    """The gateway and the portal get their own hosts and leave api.<domain> alone."""
    rules = {name: router["rule"] for name, router in gateway_routing()["routers"].items()}
    assert rules["gravitee-gateway"] == f"Host(`gateway.{DOMAIN}`)"
    assert rules["gravitee-portal"] == f"Host(`portal.{DOMAIN}`)"
    assert rules["gravitee-portal-api"] == f"Host(`portal.{DOMAIN}`) && PathPrefix(`/portal/`)"


def test_management_api_has_no_route() -> None:
    """Only the portal API of the management API is reachable from outside the Docker network."""
    rules = " ".join(router["rule"] for router in gateway_routing()["routers"].values())
    assert "/management" not in rules


def test_traefik_reaches_every_gravitee_service() -> None:
    """Traefik sits on the app network only, so every routed service joins it."""
    traefik_networks = set(yaml.safe_load(BASE_COMPOSE.read_text())["services"]["traefik"]["networks"])
    services = integration_services()
    for target in gateway_routing()["services"].values():
        (server,) = target["loadBalancer"]["servers"]
        host = server["url"].split("//", 1)[1].split(":", 1)[0]
        assert traefik_networks & set(services[host]["networks"]), host


def test_traefik_mounts_gateway_routing() -> None:
    """The overlay mounts the routing file into Traefik."""
    assert ROUTING_MOUNT in integration_services()["traefik"]["volumes"]


def test_gravitee_secrets_come_from_env() -> None:
    """Every Gravitee credential is a required variable of .env."""
    text = INTEGRATION_COMPOSE.read_text()
    assert {name for name in GRAVITEE_SECRETS if f"${{{name}:?" in text} == GRAVITEE_SECRETS


def test_management_config_has_admin_only() -> None:
    """The default users with known passwords are gone; admin gets its password from the environment."""
    providers = yaml.safe_load(MANAGEMENT_CONFIG.read_text())["security"]["providers"]
    memory = next(provider for provider in providers if provider["type"] == "memory")
    assert [entry["username"] for entry in memory["users"]] == ["admin"]
    env = integration_services()["gravitee-management-api"]["environment"]
    expected = {
        "gravitee_security_providers_0_users_0_password": "GRAVITEE_ADMIN_PASSWORD",
        "gravitee_jwt_secret": "GRAVITEE_JWT_SECRET",
    }
    assert {key: env[key].removeprefix("${").split(":?")[0] for key in expected} == expected


def test_gateway_trusts_the_mkcert_ca() -> None:
    """The gateway fetches the Zitadel keys over TLS with the mkcert root CA in its trust store."""
    gateway = integration_services()["gravitee-gateway"]
    assert "./certs/mkcert-root-ca.pem:/etc/certs/mkcert-root-ca.pem:ro" in gateway["volumes"]
    options = gateway["environment"]["JAVA_TOOL_OPTIONS"]
    assert "-Djavax.net.ssl.trustStore=/tmp/truststore.p12" in options
    assert "-Dvertx.disableDnsResolver=true" in options


def test_gateway_stores_rate_limits_in_postgres() -> None:
    """The rate-limit counters live in gravitee-db."""
    env = integration_services()["gravitee-gateway"]["environment"]
    assert (env["gravitee_management_type"], env["gravitee_ratelimit_type"]) == ("jdbc", "jdbc")


def test_gravitee_services_drop_capabilities() -> None:
    """Every Gravitee service except the database drops all capabilities."""
    services = integration_services()
    hardened = [name for name in services if name.startswith("gravitee-") and name != "gravitee-db"]
    assert len(hardened) == 4
    assert [name for name in hardened if services[name].get("cap_drop") != ["ALL"]] == []


def test_pad_d_recipes_load_the_overlay() -> None:
    """integration-up and integration-down load the platform overlays and both integration overlays."""
    justfile = JUSTFILE.read_text()
    overlays = "-f docker-compose.integration.yml -f docker-compose.hr-integration.yml"
    assert f'integration_compose := platform_compose + " {overlays}"' in justfile
    for recipe in ("integration-up", "integration-down"):
        body = re.search(rf"^{recipe}.*\n((?:\t.*\n)+)", justfile, re.MULTILINE)
        assert body is not None, recipe
        assert "{{integration_compose}}" in body.group(1), recipe


def test_camel_is_hardened() -> None:
    """The SOAP endpoint runs read-only as 65532 without ports or dependencies."""
    camel = integration_services()["camel"]
    assert camel["container_name"] == "srdp-camel"
    assert camel["read_only"] is True
    assert str(camel["user"]) == "65532"
    assert camel["cap_drop"] == ["ALL"]
    assert camel["security_opt"] == ["no-new-privileges:true"]
    assert camel["tmpfs"] == ["/tmp"]  # noqa: S108
    assert camel["restart"] == "unless-stopped"
    assert "ports" not in camel
    assert "depends_on" not in camel


def test_camel_sees_no_private_key() -> None:
    """The camel service mounts the trust volume only, never the sender keys."""
    volumes = integration_services()["camel"]["volumes"]
    assert volumes == ["soap-camel-trust:/etc/soap/trust:ro"]


def test_keys_init_writes_a_volume_of_camel() -> None:
    """soap-keys-init runs as root and may write a volume that camel mounted first."""
    keys_init = integration_services()["soap-keys-init"]
    assert str(keys_init["user"]) == "0:0"
    assert keys_init["cap_drop"] == ["ALL"]
    assert sorted(keys_init["cap_add"]) == ["CHOWN", "DAC_OVERRIDE"]


def test_soap_stub_is_a_tool() -> None:
    """The sender starts only with the tools profile."""
    assert integration_services()["soap-stub"]["profiles"] == ["tools"]


def test_soap_secrets_come_from_env() -> None:
    """Every SOAP credential is a required variable of .env."""
    text = INTEGRATION_COMPOSE.read_text() + PLATFORM_COMPOSE.read_text()
    assert {name for name in SOAP_SECRETS if f"${{{name}:?" in text} == SOAP_SECRETS


def test_kafka_init_creates_soap_topics() -> None:
    """Both topics get the retention of the eventing spec and camel-soap may only write."""
    text = KAFKA_INIT.read_text()
    for topic in SOAP_TOPICS:
        assert f"--topic {topic} " in text or f"--topic {topic}\n" in text, topic
    assert text.count("retention.ms=604800000") >= 2
    assert text.count("retention.bytes=67108864") >= 2
    acls = [line for line in text.splitlines() if "User:camel-soap" in line]
    assert acls
    assert all("Write" in line and "Describe" in line for line in acls)
    assert not any(op in line for line in acls for op in ("Read", "All"))


def test_soap_secrets_are_listed() -> None:
    """secrets.toml lists the three SOAP credentials."""
    text = SECRETS_TOML.read_text()
    for secret, key in (
        ("srdp-soap", "sender-keystore-password"),
        ("srdp-soap", "truststore-password"),
        ("srdp-kafka", "camel-soap-password"),
    ):
        assert f'secret = "{secret}"\nkey = "{key}"\nformat = "alnum:24"' in text, key


def run_just(*args: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run just on the repo Justfile with fixed arguments and return the result."""
    assert JUST is not None
    env = {**os.environ, "PATH": path} if path else None
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), *args], capture_output=True, text=True, check=False, env=env
    )


def refused_before_compose(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a recipe with a fake docker on PATH and assert that docker never ran."""
    fake = tmp_path / "docker"
    fake.write_text(f"#!/bin/sh\ntouch {tmp_path}/called\n")
    fake.chmod(0o755)
    result = run_just(*args, path=f"{tmp_path}:{os.environ['PATH']}")
    assert not (tmp_path / "called").exists()
    return result


def test_soap_recipes_load_the_overlay() -> None:
    """Both SOAP recipes use integration_compose, so soap-stub and kafka are found."""
    justfile = JUSTFILE.read_text()
    for recipe in ("soap-send", "hr-contract-events"):
        body = re.search(rf"^{recipe} .*\n((?:\t.*\n)+)", justfile, re.MULTILINE)
        assert body is not None, recipe
        assert "{{integration_compose}}" in body.group(1), recipe


@pytest.mark.skipif(JUST is None, reason="needs just")
@pytest.mark.parametrize(("recipe", "arg"), SOAP_RECIPES)
def test_soap_recipes_set_compose_env(recipe: str, arg: str) -> None:
    """Each SOAP recipe sets SRDP_DOMAIN and SRDP_LOGIN_PUBLIC_HOST as platform-down does."""
    # A dry run keeps the backtick of domain, so the assignment is compared as text.
    platform_down = run_just("--dry-run", "platform-down").stderr
    assignment = (
        "SRDP_LOGIN_PUBLIC_HOST=" + platform_down.split("SRDP_LOGIN_PUBLIC_HOST=", 1)[1].split(" docker compose", 1)[0]
    )
    dry_run = run_just("--dry-run", recipe, arg).stderr
    assert "cd deploy/docker" in dry_run
    assert "SRDP_DOMAIN=" in dry_run
    assert assignment in dry_run


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_send_rejects_unknown_case(tmp_path: Path) -> None:
    """An unknown case exits 2 with a message before Compose runs."""
    result = refused_before_compose(tmp_path, "soap-send", "foo")
    assert result.returncode == 2
    assert "Unknown case" in result.stderr


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_send_passes_known_cases() -> None:
    """The recipe accepts every case of spec section 10 and passes it to the sender."""
    cases = [
        "valid",
        "xsd-invalid",
        "tampered",
        "untrusted",
        "unsigned",
        "body-not-signed",
        "expired",
        "resend",
        "doctype",
    ]
    for case in cases:
        dry_run = run_just("--dry-run", "soap-send", case).stderr
        assert f"soap-stub send '{case}'" in dry_run, case
    assert "DOCKER_BUILDKIT=0 COMPOSE_BAKE=false" in dry_run


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_events_rejects_other_modes(tmp_path: Path) -> None:
    """Only follow and dump reach Compose, any other mode exits 2."""
    result = refused_before_compose(tmp_path, "hr-contract-events", "tail")
    assert result.returncode == 2
    assert "Unknown mode" in result.stderr


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_dump_keeps_password_inside() -> None:
    """The dump builds its client config in the container and uses unique separators."""
    dry_run = run_just("--dry-run", "hr-contract-events", "dump").stderr
    assert "exec -T kafka bash -c" in dry_run
    assert "${KAFKA_LISTENER_NAME_INTERNAL_PLAIN_SASL_JAAS_CONFIG%%" in dry_run
    assert "KAFKA_ADMIN_PASSWORD" not in dry_run
    for option in ("--from-beginning --timeout-ms 10000", "print.headers=true", 'headers.separator="|#|"'):
        assert option in dry_run, option
    for separator in ('key.separator="|K|"', "|EOR|"):
        assert separator in dry_run, separator


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_events_config_holds_only_admin() -> None:
    """The client config cuts the server JAAS at the first user_ entry and is removed on exit."""
    dry_run = run_just("--dry-run", "hr-contract-events", "dump").stderr
    assert "%% user_*}" in dry_run
    assert 'trap "rm -f $conf" EXIT' in dry_run
    assert "exec " not in dry_run.split("bash -c", 1)[1]


@pytest.mark.skipif(JUST is None, reason="needs just")
def test_soap_events_dump_reads_both_topics_on_error() -> None:
    """A failing consumer does not stop the dump before the second topic, and the recipe still fails."""
    dry_run = run_just("--dry-run", "hr-contract-events", "dump").stderr
    assert '|| rc=$?; done; exit "$rc"' in dry_run


def run_wait(seconds: int, command: str) -> subprocess.CompletedProcess[str]:
    """Run wait_until of Kafka Connect in bash, without the pause between two attempts."""
    script = f'source "$1"; sleep() {{ :; }}; wait_until {seconds} {command}'
    return subprocess.run(  # noqa: S603  # fixed command, no user input
        ["/usr/bin/env", "bash", "-c", script, "bash", str(KAFKA_CONNECT / "wait.sh")],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_wait_until_retries_until_success(tmp_path) -> None:
    """The wait ends with exit 0 at the first attempt that succeeds."""
    attempts = tmp_path / "attempts"
    probe = tmp_path / "probe.sh"
    probe.write_text(f'echo x >> "{attempts}"; [ "$(wc -l < "{attempts}")" -ge 3 ]\n')
    assert run_wait(20, f'bash "{probe}"').returncode == 0
    assert attempts.read_text().count("x") == 3


def test_wait_until_stops_at_the_limit() -> None:
    """The wait ends with exit 1 and shows the last error of the command."""
    result = run_wait(1, "bash -c 'echo denied >&2; exit 1'")
    assert (result.returncode, result.stderr) == (1, "denied\n")


def test_connect_waits_for_acl_before_worker() -> None:
    """start.sh describes the offsets topic as cdc-connect before it starts the worker."""
    script = (KAFKA_CONNECT / "start.sh").read_text().replace("\\\n", "")
    wait = re.search(r"wait_until \d+ .*kafka-topics\.sh .*--command-config \"\$props\" .*", script)
    assert wait is not None
    assert "--describe --topic hr-cdc.connect-offsets" in wait.group()
    assert wait.end() < script.index("connect-distributed.sh")


def test_kafka_init_sets_connect_topic_acl_last() -> None:
    """The topic ACL that start.sh waits for comes after the group ACL of cdc-connect."""
    script = (REPO_ROOT / "deploy" / "docker" / "kafka-init.sh").read_text()
    assert script.index("--group hr-cdc-connect") < script.index("--topic hr-cdc. ")


def test_connect_images_are_hardened() -> None:
    """Every stage of the Kafka Connect image starts from dhi.io, so no re-pushed tag breaks the build."""
    stages = re.findall(r"^FROM\s+(\S+)", (KAFKA_CONNECT / "Dockerfile").read_text(), re.MULTILINE)
    assert stages
    assert [image for image in stages if not image.startswith("dhi.io/")] == []


def test_debezium_plugin_comes_from_maven() -> None:
    """The plugin is the tarball of the ARG version on Maven Central."""
    dockerfile = (KAFKA_CONNECT / "Dockerfile").read_text()
    version = re.search(r"^ARG DEBEZIUM_VERSION=(\S+)$", dockerfile, re.MULTILINE)
    add = re.search(r"^ADD --checksum=sha256:[0-9a-f]{64} (\S+) ", dockerfile, re.MULTILINE)
    assert version is not None
    assert add is not None
    maven = "https://repo1.maven.org/maven2/io/debezium/debezium-connector-postgres"
    url = f"{maven}/{version[1]}/debezium-connector-postgres-{version[1]}-plugin.tar.gz"
    assert add[1].replace("${DEBEZIUM_VERSION}", version[1]) == url


def test_renovate_tracks_debezium_version() -> None:
    """A Renovate regex manager reads the Maven dependency and version from the Dockerfile."""
    managers = json.loads((REPO_ROOT / "renovate.json").read_text())["customManagers"]
    dockerfile = (KAFKA_CONNECT / "Dockerfile").read_text()
    path = str((KAFKA_CONNECT / "Dockerfile").relative_to(REPO_ROOT))
    found = [
        match.groupdict()
        for manager in managers
        if any(re.search(pattern.strip("/"), path) for pattern in manager["managerFilePatterns"])
        for pattern in manager["matchStrings"]
        if (match := re.search(pattern.replace("(?<", "(?P<"), dockerfile))
    ]
    assert found == [
        {"datasource": "maven", "depName": "io.debezium:debezium-connector-postgres", "currentValue": "3.8.0.Final"}
    ]


def test_connect_does_not_depend_on_kafka() -> None:
    """A Kafka failure does not stop the rest of the demo."""
    hr_connect = yaml.safe_load(HR_INTEGRATION_COMPOSE.read_text())["services"]["kafka-connect"]
    assert "depends_on" not in integration_services()["kafka-connect"]
    assert set(hr_connect["depends_on"]) == {"hr-source", "hr-source-cdc-init"}
