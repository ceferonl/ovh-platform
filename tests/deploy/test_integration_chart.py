"""Render the integration chart with `helm template` and check it against the apps and the Compose stack."""

import re
import shutil
import subprocess
import tomllib
from typing import Any

import pytest
import yaml
from tests.deploy.test_chart import REPO_ROOT, containers, find, heap_mib, memory_mib, missing_resources, render
from tests.deploy.test_pinning import ComposeLoader

INTEGRATION_CHART = REPO_ROOT / "deploy" / "kubernetes" / "integration-chart"
COMPOSE_DIR = REPO_ROOT / "deploy" / "docker"
UC3_PROPERTIES = REPO_ROOT / "integration/uc3/src/main/resources/application.properties"
SSHD_CONFIG = COMPOSE_DIR / "uc3-sftp-receiver" / "sshd_config"

REQUIRED = {
    "global.domain": "dev.example.test",
    "uc3.oeapiBaseUrl": "http://gateway.example.test/v2/oeapi",
    "graviteeSetup.managementUrl": "http://management.example.test:8083",
    "graviteeSetup.upstream": "https://api.dev.example.test",
}
REQUIRED_VALUES = tuple(f"{key}={value}" for key, value in REQUIRED.items())
SWITCHES = ("soapStub.enabled=true", "uc3SftpReceiver.enabled=true", "uc3Replay.enabled=true")
KAFKA_DEPLOYMENTS = ("kafka-connect", "uc3", "camel-soap")
ON_DEMAND = ("uc3-replay", "soap-stub", "kafka-verify")
KAFKA_SECRETS = {
    "kafka-connect": "kafka-cdc-connect",
    "uc3": "kafka-uc3",
    "uc3-replay": "kafka-uc3",
    "camel-soap": "kafka-camel-soap",
    "kafka-verify": "kafka-verify",
}
# The files that read the environment of each workload.
ENV_READERS = {
    "kafka-connect": "deploy/docker/kafka-connect/*.sh",
    "kafka-verify": "deploy/docker/kafka-connect/*.sh",
    "uc3": "integration/uc3/src/main/resources/application.properties",
    "uc3-replay": "integration/uc3/src/main/resources/application.properties",
    "camel-soap": "integration/camel/src/main/resources/application.properties",
    "soap-stub": "integration/soap-stub/src/main/java/org/example/integration/soap/stub/SenderSettings.java",
    "uc3-sftp-receiver": "deploy/docker/uc3-sftp-receiver/entrypoint.sh",
    "gravitee-setup": "scripts/gravitee_setup.py",
}
# The key in values.yaml that holds the resources and the heap of each workload.
VALUES_KEYS = {
    "kafka-connect": "kafkaConnect",
    "kafka-verify": "kafkaVerify",
    "uc3": "uc3",
    "uc3-replay": "uc3",
    "camel-soap": "camelSoap",
    "soap-stub": "soapStub",
    "uc3-sftp-receiver": "uc3SftpReceiver",
    "gravitee-setup": "graviteeSetup",
}
# The variable that carries the heap of each Java workload.
HEAP_VARIABLES = {
    "kafka-connect": "KAFKA_HEAP_OPTS",
    "kafka-verify": "KAFKA_HEAP_OPTS",
    "uc3": "JDK_JAVA_OPTIONS",
    "uc3-replay": "JDK_JAVA_OPTIONS",
    "camel-soap": "JDK_JAVA_OPTIONS",
    "soap-stub": "JDK_JAVA_OPTIONS",
}
NO_JAVA = {"uc3-sftp-receiver", "gravitee-setup"}
# Read by the start scripts of Kafka, by the JVM, by Camel Main, or only by Kubernetes in $(PGHOST) and $(PGPORT).
ENV_OF_THE_PLATFORM = {
    "KAFKA_HEAP_OPTS",
    "JDK_JAVA_OPTIONS",
    "KAFKA_LOG4J_OPTS",
    "KAFKA_GC_LOG_OPTS",
    "CAMEL_MAIN_ROUTESINCLUDEPATTERN",
    "CAMEL_MAIN_DURATIONMAXIDLESECONDS",
    "PGHOST",
    "PGPORT",
}

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

Manifest = dict[str, Any]


@pytest.fixture(scope="module")
def default() -> list[Manifest]:
    """Render the chart with the required values only."""
    return render(chart=INTEGRATION_CHART, set_values=REQUIRED_VALUES)


@pytest.fixture(scope="module")
def full() -> list[Manifest]:
    """Render the chart with every part on."""
    return render(chart=INTEGRATION_CHART, set_values=REQUIRED_VALUES + SWITCHES)


def workloads(manifests: list[Manifest]) -> dict[str, Manifest]:
    """Return the pod spec of every Deployment, Job and CronJob by name."""
    specs = {}
    for manifest in manifests:
        spec = manifest["spec"]["jobTemplate"]["spec"] if manifest["kind"] == "CronJob" else manifest.get("spec", {})
        if "template" in spec:
            specs[manifest["metadata"]["name"]] = spec["template"]["spec"]
    return specs


def container(manifests: list[Manifest], workload: str) -> Manifest:
    """Return the single container of a workload."""
    (single,) = workloads(manifests)[workload]["containers"]
    return single


def env_of(manifests: list[Manifest], workload: str) -> dict[str, Any]:
    """Return the environment as {name: value} or {name: (secret, key)}."""
    env = {}
    for entry in container(manifests, workload)["env"]:
        ref = entry.get("valueFrom", {}).get("secretKeyRef")
        env[entry["name"]] = (ref["name"], ref["key"]) if ref else entry["value"]
    return env


def mount(manifests: list[Manifest], workload: str, path: str) -> tuple[Manifest, Manifest]:
    """Return the volume mount on this path and its volume."""
    (volume_mount,) = [m for m in container(manifests, workload)["volumeMounts"] if m["mountPath"] == path]
    (volume,) = [v for v in workloads(manifests)[workload]["volumes"] if v["name"] == volume_mount["name"]]
    return volume_mount, volume


def compose_service(name: str) -> dict[str, Any]:
    """Return a service of the integration overlay of Compose."""
    text = (COMPOSE_DIR / "docker-compose.integration.yml").read_text()
    # ComposeLoader subclasses SafeLoader and only adds the two Compose merge tags.
    return yaml.load(text, Loader=ComposeLoader)["services"][name]  # noqa: S506


def test_default_scales_kafka_workloads_to_zero(default: list[Manifest]) -> None:
    assert {name: find(default, "Deployment", name)["spec"]["replicas"] for name in KAFKA_DEPLOYMENTS} == dict.fromkeys(
        KAFKA_DEPLOYMENTS, 0
    )


def test_default_has_no_stub_or_receiver(default: list[Manifest]) -> None:
    assert set(workloads(default)) == {*KAFKA_DEPLOYMENTS, "kafka-verify", "gravitee-setup"}
    assert "PersistentVolumeClaim" not in {m["kind"] for m in default}


def test_stub_and_receiver_follow_their_switch() -> None:
    manifests = render(
        chart=INTEGRATION_CHART, set_values=(*REQUIRED_VALUES, "soapStub.enabled=true,uc3SftpReceiver.enabled=true")
    )
    find(manifests, "CronJob", "soap-stub")
    assert find(manifests, "Deployment", "uc3-sftp-receiver")["spec"]["strategy"] == {"type": "Recreate"}
    claim = find(manifests, "PersistentVolumeClaim", "uc3-sftp-data")
    assert claim["spec"]["resources"]["requests"]["storage"] == "1Gi"
    _, volume = mount(manifests, "uc3-sftp-receiver", "/srv/sftp")
    assert volume["persistentVolumeClaim"]["claimName"] == "uc3-sftp-data"
    assert "uc3-replay" not in workloads(manifests)


def assert_hardened(manifests: list[Manifest]) -> None:
    """Fail unless every pod runs as non-root with a read-only root and a writable /tmp."""
    specs = workloads(manifests)
    assert set(specs) == set(ENV_READERS)
    for name, spec in specs.items():
        assert spec["securityContext"] == {
            "runAsNonRoot": True,
            "fsGroup": 65532,
            "seccompProfile": {"type": "RuntimeDefault"},
        }, name
        assert spec["automountServiceAccountToken"] is False, name
        for one in containers(spec):
            assert one["securityContext"] == {
                "runAsNonRoot": True,
                "readOnlyRootFilesystem": True,
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]},
            }, name
        _, volume = mount(manifests, name, "/tmp")  # noqa: S108
        assert volume["emptyDir"] == {}, name


def test_every_container_is_hardened(full: list[Manifest]) -> None:
    assert_hardened(full)


def test_every_container_has_resources(full: list[Manifest]) -> None:
    """Every container and init container sets CPU and memory requests and limits."""
    specs = workloads(full)
    assert set(specs) == set(VALUES_KEYS)
    missing = {
        f"{name}/{one['name']}": gaps
        for name, spec in specs.items()
        for one in containers(spec)
        if (gaps := missing_resources(one))
    }
    assert missing == {}


def test_resources_come_from_their_own_key(full: list[Manifest]) -> None:
    """An environment changes one memory limit of a component and keeps its other three values."""
    memory = {key: f"{2001 + index}Mi" for index, key in enumerate(sorted(set(VALUES_KEYS.values())))}
    overrides = (f"{key}.resources.limits.memory={limit}" for key, limit in memory.items())
    changed = render(chart=INTEGRATION_CHART, set_values=(*REQUIRED_VALUES, *SWITCHES, *overrides))
    default = {name: container(full, name)["resources"] for name in VALUES_KEYS}
    expected = {
        name: {**default[name], "limits": {**default[name]["limits"], "memory": memory[key]}}
        for name, key in VALUES_KEYS.items()
    }
    assert {name: container(changed, name)["resources"] for name in VALUES_KEYS} == expected


def test_every_workload_is_java_or_not(full: list[Manifest]) -> None:
    """A new workload must be sorted here, so a Java workload cannot miss the heap test."""
    assert set(workloads(full)) == set(HEAP_VARIABLES) | NO_JAVA


@pytest.mark.parametrize("workload", HEAP_VARIABLES)
def test_heap_is_at_most_half_of_the_limit(full: list[Manifest], workload: str) -> None:
    """The JVM does not see the container limit on every kernel, so the chart fixes the heap."""
    heap = heap_mib(env_of(full, workload)[HEAP_VARIABLES[workload]])
    assert heap * 2 <= memory_mib(container(full, workload)["resources"]["limits"]["memory"])


def test_java_opts_come_from_their_own_key() -> None:
    """An environment sets the heap of each Java workload through the javaOpts of its component."""
    keys = sorted({VALUES_KEYS[name] for name in HEAP_VARIABLES})
    heaps = {key: f"-Xmx{101 + index}m" for index, key in enumerate(keys)}
    overrides = (f"{key}.javaOpts={opts}" for key, opts in heaps.items())
    changed = render(chart=INTEGRATION_CHART, set_values=(*REQUIRED_VALUES, *SWITCHES, *overrides))
    rendered = {name: env_of(changed, name)[variable] for name, variable in HEAP_VARIABLES.items()}
    assert rendered == {name: heaps[VALUES_KEYS[name]] for name in HEAP_VARIABLES}


@pytest.mark.parametrize(("image", "heap"), [("uc3", 192), ("camel", 256), ("soap-stub", None)])
def test_image_leaves_the_heap_to_the_environment(image: str, heap: int | None) -> None:
    """An -Xmx on the command line wins from JDK_JAVA_OPTIONS, so the image sets only a default."""
    text = (REPO_ROOT / "integration" / image / "Dockerfile").read_text()
    entrypoint = re.search(r"^ENTRYPOINT .*$", text, re.MULTILINE)
    assert entrypoint
    assert "-Xmx" not in entrypoint[0]
    default = re.search(r"^ENV JDK_JAVA_OPTIONS=(\S+)$", text, re.MULTILINE)
    assert (heap_mib(default[1]) if default else None) == heap


def test_chart_renders_no_secret(full: list[Manifest]) -> None:
    assert "Secret" not in {m["kind"] for m in full}


def test_images_use_registry_and_release_tag(default: list[Manifest]) -> None:
    """The registry follows srdp.toml, and one tag value moves every image."""
    registry = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["project_registry"]
    assert container(default, "uc3")["image"] == f"{registry}/uc3:dev"

    moved = render(
        chart=INTEGRATION_CHART,
        set_values=(*REQUIRED_VALUES, *SWITCHES, "global.registry=registry.example.test", "global.tag=1.2.3"),
    )
    images = {name: container(moved, name)["image"] for name in workloads(moved)}
    assert images == {
        name: f"registry.example.test/{image}:1.2.3"
        for name, image in {
            "kafka-connect": "kafka-connect",
            "kafka-verify": "kafka-connect",
            "uc3": "uc3",
            "uc3-replay": "uc3",
            "camel-soap": "camel",
            "soap-stub": "soap-stub",
            "uc3-sftp-receiver": "uc3-sftp-receiver",
            "gravitee-setup": "gravitee-setup",
        }.items()
    }


def test_release_tag_line_has_the_marker() -> None:
    """The release workflow replaces the one tag line with the marker."""
    text = (INTEGRATION_CHART / "values.yaml").read_text()
    assert re.findall(r'tag: "[^"]+" # platform-release-tag', text) == ['tag: "dev" # platform-release-tag']


def test_kafka_secrets_are_optional(full: list[Manifest]) -> None:
    """A pod spec without Kafka stays valid, but a missing Secret of another part stops the pod."""
    seen = set()
    for name, spec in workloads(full).items():
        refs = [
            entry["valueFrom"]["secretKeyRef"] for entry in container(full, name)["env"] if "valueFrom" in entry
        ] + [{"name": v["secret"]["secretName"], **v["secret"]} for v in spec["volumes"] if "secret" in v]
        for ref in refs:
            is_kafka = ref["name"].startswith("kafka-")
            assert ref.get("optional", False) is is_kafka, (name, ref)
            if is_kafka:
                seen.add(ref["name"])
    assert seen == set(KAFKA_SECRETS.values())


@pytest.mark.parametrize("workload", KAFKA_SECRETS)
def test_kafka_clients_use_mtls(full: list[Manifest], workload: str) -> None:
    """Each client reads the address and the certificates from its own Secret."""
    secret = KAFKA_SECRETS[workload]
    env = env_of(full, workload)
    assert env["KAFKA_SECURITY_PROTOCOL"] == "SSL"
    assert env["KAFKA_BOOTSTRAP_SERVERS"] == (secret, "bootstrap")
    _, volume = mount(full, workload, "/etc/kafka")
    assert volume["secret"]["secretName"] == secret
    ssl = {name: value for name, value in env.items() if name.startswith("KAFKA_SSL_")}
    if workload in {"kafka-connect", "kafka-verify"}:
        assert ssl == {
            "KAFKA_SSL_CA_LOCATION": "/etc/kafka/ca.crt",
            "KAFKA_SSL_CERTIFICATE_LOCATION": "/etc/kafka/client.crt",
            "KAFKA_SSL_KEY_LOCATION": "/etc/kafka/client.key",
        }
    else:
        assert ssl == {
            "KAFKA_SSL_TRUSTSTORE_LOCATION": "/etc/kafka/ca.crt",
            "KAFKA_SSL_KEYSTORE_KEY": (secret, "client.key"),
            "KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN": (secret, "client.crt"),
        }


def test_replicas_value_sets_deployments() -> None:
    manifests = render(
        chart=INTEGRATION_CHART,
        set_values=(*REQUIRED_VALUES, "kafkaConnect.replicas=1", "uc3.replicas=2", "camelSoap.replicas=3"),
    )
    assert [find(manifests, "Deployment", name)["spec"]["replicas"] for name in KAFKA_DEPLOYMENTS] == [1, 2, 3]


def test_on_demand_jobs_are_suspended(full: list[Manifest]) -> None:
    """Only a recipe starts these jobs, and a failed job does not run twice."""
    assert {m["metadata"]["name"] for m in full if m["kind"] == "CronJob"} == set(ON_DEMAND)
    for name in ON_DEMAND:
        spec = find(full, "CronJob", name)["spec"]
        assert spec["suspend"] is True, name
        assert spec["concurrencyPolicy"] == "Forbid", name
        assert spec["jobTemplate"]["spec"]["backoffLimit"] == 0, name
        assert spec["jobTemplate"]["spec"]["template"]["spec"]["restartPolicy"] == "Never", name


@pytest.mark.parametrize("key", REQUIRED)
def test_required_values_fail_when_empty(key: str) -> None:
    values = tuple(f"{name}={value}" for name, value in REQUIRED.items() if name != key)
    with pytest.raises(subprocess.CalledProcessError) as error:
        render(chart=INTEGRATION_CHART, set_values=values)
    assert f"set {key}" in error.value.stderr


def test_disabled_parts_need_no_values() -> None:
    """Without the parts that use them, the required values may stay empty."""
    assert render(chart=INTEGRATION_CHART, set_values=("uc3.enabled=false", "graviteeSetup.enabled=false"))


def test_sftp_service_matches_known_hosts(full: list[Manifest]) -> None:
    """UC3 connects to the host and port of its defaults, which are also in known_hosts."""
    uri = UC3_PROPERTIES.read_text()
    host = re.search(r"env:UC3_SFTP_HOST:([^}]+)}", uri)
    port = re.search(r"env:UC3_SFTP_PORT:(\d+)}", uri)
    assert host
    assert port
    service = find(full, "Service", host[1])
    assert [p["port"] for p in service["spec"]["ports"]] == [int(port[1])]
    receiver = find(full, "Deployment", "uc3-sftp-receiver")
    assert service["spec"]["selector"].items() <= receiver["spec"]["template"]["metadata"]["labels"].items()
    assert f"[{host[1]}]:{port[1]} " in (COMPOSE_DIR / "uc3-sftp-receiver" / "keys.sh").read_text()
    assert not {"UC3_SFTP_HOST", "UC3_SFTP_PORT"} & set(env_of(full, "uc3"))


def test_soap_stub_sends_to_the_service(full: list[Manifest]) -> None:
    service = find(full, "Service", "camel-soap")
    assert [p["port"] for p in service["spec"]["ports"]] == [8080]
    deployment = find(full, "Deployment", "camel-soap")
    assert service["spec"]["selector"].items() <= deployment["spec"]["template"]["metadata"]["labels"].items()
    assert env_of(full, "soap-stub")["SOAP_ENDPOINT"] == "http://camel-soap:8080/soap/contractmutatie"
    assert container(full, "soap-stub")["args"] == ["send", "valid"]


def test_chart_lints() -> None:
    args = ["helm", "lint", str(INTEGRATION_CHART), *(part for v in REQUIRED_VALUES for part in ("--set", v))]
    result = subprocess.run(args, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr


def test_gravitee_setup_reads_bundled_spec(full: list[Manifest]) -> None:
    """The setup reads the document in its own image, because the public API hides it behind the login."""
    env = env_of(full, "gravitee-setup")
    assert env["OEAPI_SPEC_URL"] == "file:///opt/gravitee-setup/openapi.json"
    assert "/opt/gravitee-setup/openapi.json" in (COMPOSE_DIR / "gravitee-setup.Dockerfile").read_text()
    assert env["GRAVITEE_UPSTREAM"] == REQUIRED["graviteeSetup.upstream"]
    assert env["GRAVITEE_MANAGEMENT_URL"] == REQUIRED["graviteeSetup.managementUrl"]
    assert env["GRAVITEE_ADMIN_PASSWORD"] == ("integration-gravitee", "admin-password")
    assert env["SRDP_DOMAIN"] == REQUIRED["global.domain"]
    annotations = find(full, "Job", "gravitee-setup")["metadata"]["annotations"]
    assert annotations == {
        "helm.sh/hook": "post-install,post-upgrade",
        "helm.sh/hook-delete-policy": "before-hook-creation",
    }


@pytest.mark.parametrize("workload", ["uc3", "uc3-replay"])
def test_uc3_ca_file_is_mounted(full: list[Manifest], workload: str) -> None:
    """PemTrust reads one certificate, so the file holds exactly one."""
    volume_mount, volume = mount(full, workload, "/etc/uc3-ca")
    assert volume["configMap"]["name"] == "uc3-ca"
    assert "subPath" not in volume_mount
    (key,) = find(full, "ConfigMap", "uc3-ca")["data"]
    assert env_of(full, workload)["UC3_CA_FILE"] == f"/etc/uc3-ca/{key}"
    pem = find(full, "ConfigMap", "uc3-ca")["data"][key]
    assert pem == (INTEGRATION_CHART / "files" / "uc3-ca.pem").read_text()
    assert pem.count("-----BEGIN CERTIFICATE-----") == 1
    assert "PRIVATE KEY" not in pem


def test_uc3_ca_file_can_be_replaced() -> None:
    manifests = render(chart=INTEGRATION_CHART, set_values=(*REQUIRED_VALUES, "uc3.caFile=/etc/other/ca.pem"))
    assert env_of(manifests, "uc3")["UC3_CA_FILE"] == "/etc/other/ca.pem"


def test_sftp_keys_mounted_as_single_file(full: list[Manifest]) -> None:
    """The root of a Secret volume is writable for others, and StrictModes of sshd refuses that."""
    path = re.search(r"^AuthorizedKeysFile (\S+)$", SSHD_CONFIG.read_text(), re.MULTILINE)
    assert path
    volume_mount, volume = mount(full, "uc3-sftp-receiver", path[1])
    assert volume_mount["subPath"] == "authorized_keys"
    assert volume_mount["readOnly"] is True
    assert volume["secret"] == {
        "secretName": "integration-uc3",
        "defaultMode": 0o440,
        "items": [{"key": "authorized_keys", "path": "authorized_keys"}],
    }


def test_uc3_reaches_postgres_over_tls(full: list[Manifest]) -> None:
    """Kubernetes expands $(PGHOST) only from an entry earlier in the list."""
    names = [entry["name"] for entry in container(full, "uc3")["env"]]
    assert max(names.index("PGHOST"), names.index("PGPORT")) < names.index("UC3_DB_URL")
    env = env_of(full, "uc3")
    assert env["PGHOST"] == ("integration-db", "PGHOST")
    assert env["PGPORT"] == ("integration-db", "PGPORT")
    assert (
        env["UC3_DB_URL"] == "jdbc:postgresql://$(PGHOST):$(PGPORT)/uc3?sslmode=verify-full&sslrootcert=/etc/pg/ca.crt"
    )
    _, volume = mount(full, "uc3", "/etc/pg")
    assert volume["secret"]["items"] == [{"key": "ca.crt", "path": "ca.crt"}]


def test_uc3_env_comes_from_its_secrets(full: list[Manifest]) -> None:
    env = env_of(full, "uc3")
    assert env["UC3_DB_PASSWORD"] == ("integration-db", "UC3_PASSWORD")
    assert env["UC3_CLIENT_ID"] == ("integration-uc3", "client-id")
    assert env["UC3_CLIENT_SECRET"] == ("integration-uc3", "client-secret")
    assert env["SRDP_PROJECT_ID"] == ("integration-uc3", "project-id")
    assert env["UC3_SFTP_CLIENT_PRIVATE_KEY"] == ("integration-uc3", "client-private-key")
    assert env["UC3_OEAPI_BASE_URL"] == REQUIRED["uc3.oeapiBaseUrl"]
    assert env["UC3_TOKEN_URL"] == "https://auth.dev.example.test/oauth/v2/token"  # noqa: S105
    _, volume = mount(full, "uc3", "/run/uc3-keys")
    assert volume["secret"]["items"] == [{"key": "known_hosts", "path": "known_hosts"}]


def test_uc3_and_replay_load_the_compose_routes(full: list[Manifest]) -> None:
    """The replay has its own routes and idle limit, and the rest of its environment is that of uc3."""
    added = {}
    for workload, service in {"uc3": "uc3-camel", "uc3-replay": "uc3-replay"}.items():
        added[workload] = {n: v for n, v in env_of(full, workload).items() if n.startswith("CAMEL_MAIN_")}
        compose = compose_service(service)["environment"]
        assert added[workload] == {n: v for n, v in compose.items() if n.startswith("CAMEL_MAIN_")}
    uc3, replay = (env_of(full, workload).items() - added[workload].items() for workload in ("uc3", "uc3-replay"))
    assert uc3 == replay


def test_connect_reads_the_source_over_tls(full: list[Manifest]) -> None:
    env = env_of(full, "kafka-connect")
    assert {name: value for name, value in env.items() if name.startswith(("HR_SOURCE_", "KAFKA_CONNECT_"))} == {
        "HR_SOURCE_HOST": ("integration-db", "PGHOST"),
        "HR_SOURCE_PORT": ("integration-db", "PGPORT"),
        "HR_SOURCE_DB": "hr",
        "HR_SOURCE_SSLMODE": "verify-full",
        "HR_SOURCE_SSLROOTCERT": "/etc/pg/ca.crt",
        "HR_SOURCE_CDC_PASSWORD": ("integration-db", "HR_CDC_PASSWORD"),
        "KAFKA_CONNECT_WAIT_TOPIC": "",
        "KAFKA_CONNECT_REPLICATION_FACTOR": "3",
    }
    mount(full, "kafka-connect", "/etc/pg")


def test_connect_keeps_the_compose_settings(full: list[Manifest]) -> None:
    """The JVM options and the health check are those of Compose."""
    compose = compose_service("kafka-connect")
    env = env_of(full, "kafka-connect")
    for name in ("KAFKA_HEAP_OPTS", "KAFKA_LOG4J_OPTS", "KAFKA_GC_LOG_OPTS"):
        assert env[name] == compose["environment"][name]
    probe = container(full, "kafka-connect")["readinessProbe"]
    assert probe["exec"]["command"] == compose["healthcheck"]["test"][1:]


def test_soap_keystores_are_split(full: list[Manifest]) -> None:
    """The receiver gets no signing key, and the sender gets no trust store."""
    _, trust = mount(full, "camel-soap", "/etc/soap/trust")
    assert [item["key"] for item in trust["secret"]["items"]] == ["truststore.p12"]
    _, keys = mount(full, "soap-stub", "/etc/soap/keys")
    assert [item["key"] for item in keys["secret"]["items"]] == ["sender.p12", "untrusted.p12"]
    assert env_of(full, "camel-soap")["SOAP_TRUSTSTORE_PASSWORD"] == ("integration-soap", "truststore-password")
    stub = env_of(full, "soap-stub")
    assert stub["SOAP_SENDER_KEYSTORE_PASSWORD"] == ("integration-soap", "sender-keystore-password")


def test_kafka_verify_reads_the_soap_topic(full: list[Manifest]) -> None:
    script = container(full, "kafka-verify")["command"][-1]
    for part in (
        "--topic srdp.hr.contract.changed",
        "--partition 0",
        "--offset earliest",
        "print.timestamp=true",
        "print.value=false",
        "--timeout-ms",
    ):
        assert part in script


def test_camel_soap_is_ready_when_its_port_answers(full: list[Manifest]) -> None:
    """The recipe padd-soap-send waits for a ready pod, because soap-stub sends only once."""
    camel = container(full, "camel-soap")
    assert camel["readinessProbe"]["tcpSocket"] == {"port": 8080}
    assert [port["containerPort"] for port in camel["ports"]] == [8080]


def test_uc3_rollout_waits_for_a_stable_pod(full: list[Manifest]) -> None:
    """Without a probe a pod is available at its start, so padd-kafka-up would accept a pod that crashes."""
    assert "readinessProbe" not in container(full, "uc3")
    assert find(full, "Deployment", "uc3")["spec"]["minReadySeconds"] == 30


@pytest.mark.parametrize("workload", ENV_READERS)
def test_every_env_name_is_read_by_its_app(full: list[Manifest], workload: str) -> None:
    """A renamed variable would silently fall back to the Compose default."""
    source = "\n".join(path.read_text() for path in REPO_ROOT.glob(ENV_READERS[workload]))
    unread = {
        name for name in set(env_of(full, workload)) - ENV_OF_THE_PLATFORM if not re.search(rf"\b{name}\b", source)
    }
    assert not unread
