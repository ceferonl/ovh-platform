# SPDX-License-Identifier: MPL-2.0
"""Spike #176: the kind cluster, the recipes and the script of the Stackable spike."""

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE = REPO_ROOT / "spikes" / "stackable"
KIND_CONFIG = SPIKE / "kind-config.yaml"
SCRIPT = SPIKE / "spike.sh"
JUSTFILE = REPO_ROOT / "Justfile"
CLUSTER = "srdp-stackable-spike"
MANIFESTS = SPIKE / "manifests"
KAFKA = MANIFESTS / "kafka.yaml"
SOURCE = MANIFESTS / "source.yaml"
CONNECT = MANIFESTS / "connect.yaml"
LAKEKEEPER = MANIFESTS / "lakekeeper.yaml"
TRINO = MANIFESTS / "trino.yaml"
CLEAN = SPIKE / "clean.py"
TRINO_CUBE_COMPOSE = REPO_ROOT / "spikes" / "trino-cube" / "compose.yml"
LAKEKEEPER_IMAGE = (
    "quay.io/lakekeeper/catalog:v0.15.3@sha256:44c71546537d905e6b0a4c4e0b754998e0f8c65b6eab0b7b3c40849082dfb628"
)
S3_VARIABLES = (
    "TRINO_SPIKE_S3_BUCKET",
    "TRINO_SPIKE_S3_ENDPOINT",
    "TRINO_SPIKE_S3_REGION",
    "TRINO_SPIKE_S3_ACCESS_KEY_ID",
    "TRINO_SPIKE_S3_SECRET_ACCESS_KEY",
)
CONNECT_DOCKERFILE = SPIKE / "connect" / "Dockerfile"
DEMO_CONNECT = REPO_ROOT / "deploy" / "docker" / "hhs-kafka-connect" / "Dockerfile"
DEBEZIUM_VERSION = re.compile(r"^ARG DEBEZIUM_VERSION=.*$", re.MULTILINE)
DEBEZIUM_CHECKSUM = re.compile(r"--checksum=sha256:([0-9a-f]{64}) https://repo1\.maven\.org/\S*debezium")
CONTROL_PLANE = "node-role.kubernetes.io/control-plane"
NOTE = REPO_ROOT / "docs" / "research" / "2026-12-24-stackable-platform.md"
CHOICES = REPO_ROOT / "docs" / "reference" / "keuzes-nu-en-later.md"
QUESTIONS = range(1, 8)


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


def script_function(name: str) -> str:
    """Return the lines of `<name>() {` up to the first line that is only `}`."""
    lines = SCRIPT.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}() {{"))
    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
    return "\n".join(lines[start : end + 1])


def test_kind_config_has_no_host_ports() -> None:
    """The spike kind config maps no host port, so the demo keeps 80 and 443."""
    config = yaml.safe_load(KIND_CONFIG.read_text())
    assert all("extraPortMappings" not in node for node in config["nodes"])


def test_kind_config_has_three_workers() -> None:
    """The spike cluster has one control plane and three workers."""
    roles = [node["role"] for node in yaml.safe_load(KIND_CONFIG.read_text())["nodes"]]
    assert sorted(roles) == ["control-plane", "worker", "worker", "worker"]


def test_recipes_use_own_cluster() -> None:
    """The run and down recipes name the spike cluster and never the demo cluster."""
    for name in ("spike-stackable-run", "spike-stackable-down"):
        body = recipe_body(name)
        assert "spike.sh" in body
        assert "kind-up" not in body
        assert "--name srdp " not in body
        assert "deploy/" not in body
    assert f"CLUSTER={CLUSTER}" in SCRIPT.read_text()


def test_run_deletes_cluster_first() -> None:
    """spike.sh up deletes an earlier spike cluster before it creates one."""
    up = script_function("cmd_up")
    assert up.index("kind delete cluster") < up.index("kind create cluster")


def test_down_tolerates_missing_cluster() -> None:
    """spike-stackable-down ends with rm -f of the secret file and kubeconfig."""
    body = recipe_body("spike-stackable-down")
    assert "rm -f" in body
    assert script_function("cmd_down").count("|| true") >= 1


def test_run_uses_classic_builder() -> None:
    """spike-stackable-run builds with DOCKER_BUILDKIT=0 on the Podman socket."""
    body = recipe_body("spike-stackable-run")
    assert "DOCKER_BUILDKIT=0" in body
    assert "_spike_cube_docker" in body


def test_script_echoes_no_secret() -> None:
    """spike.sh never echoes a STACKABLE_SPIKE_*PASSWORD or *KEY variable."""
    lines = [line for line in SCRIPT.read_text().splitlines() if "echo" in line or "printf" in line]
    assert not any(re.search(r"\$\{?(STACKABLE|TRINO)_SPIKE_\w*(PASSWORD|KEY)", line) for line in lines)


def test_kind_image_pinned_by_digest() -> None:
    """The Justfile pins the kind node image by digest."""
    pattern = r'^spike_stackable_kind_image := "kindest/node:v[\d.]+@sha256:[0-9a-f]{64}"$'
    assert re.search(pattern, JUSTFILE.read_text(), re.MULTILINE)


def kafka_cluster() -> dict:
    """Return the KafkaCluster document of kafka.yaml."""
    return next(doc for doc in yaml.safe_load_all(KAFKA.read_text()) if doc["kind"] == "KafkaCluster")


def chain_pod_specs() -> list[dict]:
    """Return the pod spec of the Deployment in source.yaml and in connect.yaml."""
    return [
        next(d for d in yaml.safe_load_all(path.read_text()) if d["kind"] == "Deployment")["spec"]["template"]["spec"]
        for path in (SOURCE, CONNECT)
    ]


def test_kafka_has_three_brokers() -> None:
    """The KafkaCluster has three broker replicas."""
    assert kafka_cluster()["spec"]["brokers"]["roleGroups"]["default"]["replicas"] == 3


def test_kafka_uses_kraft() -> None:
    """The KafkaCluster has KRaft controllers and no ZooKeeper reference."""
    spec = kafka_cluster()["spec"]
    assert spec["clusterConfig"]["metadataManager"] == "KRaft"
    assert spec["controllers"]["roleGroups"]["default"]["replicas"] == 3
    assert "zookeeperConfigMapName" not in spec["clusterConfig"]


def test_debezium_pin_matches_demo() -> None:
    """The spike connect image uses the Debezium version and checksum of the demo image."""
    spike, demo = CONNECT_DOCKERFILE.read_text(), DEMO_CONNECT.read_text()
    assert DEBEZIUM_VERSION.search(spike)
    assert DEBEZIUM_VERSION.search(spike).group() == DEBEZIUM_VERSION.search(demo).group()
    assert DEBEZIUM_CHECKSUM.search(spike)
    assert DEBEZIUM_CHECKSUM.search(spike).group(1) == DEBEZIUM_CHECKSUM.search(demo).group(1)


def test_connect_image_on_dhi() -> None:
    """Every FROM line of the connect Dockerfile is a dhi.io image pinned by digest."""
    froms = re.findall(r"^FROM (\S+)", CONNECT_DOCKERFILE.read_text(), re.MULTILINE)
    assert froms
    assert all(re.fullmatch(r"dhi\.io/[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", ref) for ref in froms)


def test_topics_replicate_three_times() -> None:
    """connect.sh creates the CDC and storage topics with replication factor 3."""
    text = (SPIKE / "connect" / "connect.sh").read_text()
    assert "--replication-factor 1" not in text
    assert "replication.factor=1" not in text
    assert "min.insync.replicas=2" in text


def test_chain_pods_avoid_workers() -> None:
    """Source and Connect run on the control plane, so a worker outage hits only a broker."""
    for spec in chain_pod_specs():
        assert spec["nodeSelector"] == {CONTROL_PLANE: ""}
        assert any(t.get("key") == CONTROL_PLANE and t.get("effect") == "NoSchedule" for t in spec["tolerations"])


def test_dhi_pods_use_loaded_images() -> None:
    """Chain containers use a loaded localhost/ tag with IfNotPresent, never a digest."""
    for spec in chain_pod_specs():
        assert all(c["imagePullPolicy"] == "IfNotPresent" for c in spec["containers"])
        assert all(
            c["image"].startswith("localhost/stackable-spike/") and "@sha256:" not in c["image"]
            for c in spec["containers"]
        )


def test_postgres_pin_stays_in_script() -> None:
    """spike.sh keeps the digest pin of the Postgres image that it tags and loads."""
    assert (
        "dhi.io/postgres:18-alpine@sha256:8bffc47fc01fbad9a7346bb6ec483363bbf1731bf21e2981e4f18630a10bac75"
        in SCRIPT.read_text()
    )


def test_kafka_listens_plaintext() -> None:
    """The KafkaCluster turns server TLS off, so Connect reaches the bootstrap on 9092."""
    assert kafka_cluster()["spec"]["clusterConfig"]["tls"]["serverSecretClass"] is None


def test_source_loads_sql_through_psql() -> None:
    """The source runs postgres explicitly and cmd_chain loads source.sql with psql, not initdb."""
    container = chain_pod_specs()[0]["containers"][0]
    assert container["args"][0] == "postgres"
    assert "initdb" not in SOURCE.read_text()
    assert "psql -U hr -d hr -v ON_ERROR_STOP=1 -f /sql/source.sql" in script_function("cmd_chain")


def test_failover_stops_a_worker_node() -> None:
    """cmd_failover stops the kind node of the partition leader with docker stop."""
    body = script_function("cmd_failover")
    assert "docker stop" in body
    assert "srdp-stackable-spike-worker" in body


def test_failover_writes_during_outage() -> None:
    """cmd_failover inserts rows after docker stop and counts them before docker start."""
    body = script_function("cmd_failover")
    assert body.index("docker stop") < body.index("INSERT INTO employee") < body.index("docker start")


def test_failover_restarts_node() -> None:
    """cmd_failover starts the node again and reports the ISR after the restart."""
    body = script_function("cmd_failover")
    assert body.index("docker start") < body.index("isr-after-restart")


@pytest.fixture
def clean(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Load clean.py with a complete fake S3 environment."""
    for name in S3_VARIABLES:
        monkeypatch.setenv(name, "unused")
    spec = importlib.util.spec_from_file_location("stackable_spike_clean", CLEAN)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["stackable_spike_clean"] = module
    spec.loader.exec_module(module)
    return module


def test_clean_refuses_other_prefix(clean: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """clean_prefix raises ValueError when PREFIX is not under stackable-spike/."""
    monkeypatch.setattr(clean, "PREFIX", "trino-spike/ovh/")
    with pytest.raises(ValueError, match="trino-spike/ovh/"):
        clean.clean_prefix()


def test_clean_names_missing_variable(clean: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    """clean_prefix raises KeyError that names a missing TRINO_SPIKE_S3_* variable."""
    monkeypatch.delenv("TRINO_SPIKE_S3_BUCKET", raising=False)
    with pytest.raises(KeyError, match="TRINO_SPIKE_S3_BUCKET"):
        clean.clean_prefix()


def test_lakekeeper_image_matches_trino_spike() -> None:
    """Lakekeeper uses the image pin of spikes/trino-cube/compose.yml."""
    assert LAKEKEEPER_IMAGE in TRINO_CUBE_COMPOSE.read_text()
    assert LAKEKEEPER_IMAGE in LAKEKEEPER.read_text()


def test_trino_catalog_uses_rest() -> None:
    """The TrinoCatalog points at the Lakekeeper REST catalog of the spike namespace."""
    assert "lakekeeper.stackable-spike.svc" in TRINO.read_text()


def test_lakekeeper_runs_on_control_plane() -> None:
    """Every Deployment and Job of lakekeeper.yaml has the control-plane selector and toleration."""
    for doc in yaml.safe_load_all(LAKEKEEPER.read_text()):
        if doc["kind"] not in ("Deployment", "Job"):
            continue
        spec = doc["spec"]["template"]["spec"]
        assert spec["nodeSelector"] == {CONTROL_PLANE: ""}
        assert any(t.get("key") == CONTROL_PLANE and t.get("effect") == "NoSchedule" for t in spec["tolerations"])
        assert all(c["imagePullPolicy"] == "IfNotPresent" for c in spec["containers"])


def test_trino_falls_back_to_generic() -> None:
    """cmd_trino tries the iceberg connector first, then the generic one, and prints the kind."""
    body = script_function("cmd_trino")
    assert body.index("manifests/trino.yaml") < body.index("manifests/trino-generic.yaml")
    assert "result trino-catalog-kind" in body
    generic = next(yaml.safe_load_all((MANIFESTS / "trino-generic.yaml").read_text()))["spec"]["connector"]["generic"]
    assert generic["connectorName"] == "iceberg"
    assert generic["properties"]["iceberg.catalog.type"]["value"] == "rest"


def trino_catalog() -> dict:
    """Return the iceberg TrinoCatalog document of trino.yaml."""
    return next(doc for doc in yaml.safe_load_all(TRINO.read_text()) if doc["kind"] == "TrinoCatalog")


def test_trino_version_is_supported() -> None:
    """The TrinoCluster pins a productVersion that Stackable 26.11 supports."""
    cluster = next(d for d in yaml.safe_load_all(TRINO.read_text()) if d["kind"] == "TrinoCluster")
    assert cluster["spec"]["image"]["productVersion"] in {"483", "481", "477"}


def test_iceberg_catalog_sets_warehouse_by_override() -> None:
    """The iceberg TrinoCatalog has no rest.warehouse and sets it in configOverrides."""
    spec = trino_catalog()["spec"]
    assert "warehouse" not in spec["connector"]["iceberg"]["catalog"]["rest"]
    assert spec["configOverrides"]["iceberg.rest-catalog.warehouse"] == "stackable-spike"


def test_iceberg_catalog_uses_tls_and_region() -> None:
    """The iceberg TrinoCatalog S3 block has a webPki TLS block and a region."""
    inline = trino_catalog()["spec"]["connector"]["iceberg"]["s3"]["inline"]
    assert inline["tls"]["verification"]["server"]["caCert"] == {"webPki": {}}
    assert inline["region"]["name"]


def test_trino_fallback_restarts_pods_first() -> None:
    """The generic fallback deletes the coordinator pod before wait_trino."""
    body = script_function("cmd_trino")
    generic = body.index("manifests/trino-generic.yaml")
    delete = body.index("k delete pod", generic)
    assert generic < delete < body.index("wait_trino", delete)
    assert "result trino-iceberg-error" in body


def test_trino_secret_not_echoed() -> None:
    """cmd_trino builds the S3 secret from a pipe of env, with no echo or printf of a key."""
    body = script_function("cmd_trino")
    assert "grep '^TRINO_SPIKE_S3_'" in body
    assert "spike-s3" in body


def test_memory_reads_docker_stats() -> None:
    """cmd_memory prints one MEMORY line per kind node from docker stats."""
    body = script_function("cmd_memory")
    assert "docker stats --no-stream" in body
    assert "MEMORY" in body


def test_down_cleans_the_bucket() -> None:
    """spike-stackable-down runs clean.py before it removes the secret file."""
    body = recipe_body("spike-stackable-down")
    assert body.index("clean.py") < body.index("rm -f")


def test_down_loads_s3_env_and_always_removes() -> None:
    """spike-stackable-down exports the S3 env and runs rm -f also when clean.py fails."""
    body = recipe_body("spike-stackable-down")
    assert "_spike_trino_ovh_env" in body
    assert re.search(r"clean\.py[^\n]*\|\| rc=\$\?", body)
    assert body.index("rm -f") < body.index('exit "$rc"')


def test_note_names_versions() -> None:
    """The note names the Stackable release and the Kubernetes version of the run."""
    text = NOTE.read_text()
    assert "Stackable" in text
    assert "Kubernetes" in text
    assert re.search(r"\b\d{2}\.\d{1,2}\.\d+\b", text)


def test_note_answers_every_question() -> None:
    """The note has a level-two heading per question 1 to 7."""
    headings = [line for line in NOTE.read_text().splitlines() if line.startswith("## Vraag ")]
    numbers = [re.match(r"## Vraag (\d)", heading) for heading in headings]
    assert [int(number.group(1)) for number in numbers if number] == list(QUESTIONS)


def test_note_has_component_table() -> None:
    """The note has a table with the column Bij Stackable and the three outcomes."""
    text = NOTE.read_text()
    assert "| Onderdeel | Bij Stackable |" in text
    assert all(word in text for word in ("neemt over", "blijft ernaast", "vervalt"))


def test_note_records_host_failure() -> None:
    """The note quotes the cgroup line and the kind error, and names user@.service."""
    text = NOTE.read_text()
    assert "RESULT cgroup-controllers" in text
    assert 'requires setting systemd property "Delegate=yes"' in text
    assert "user@.service" in text


def test_note_ends_with_the_advice() -> None:
    """The last level-two heading of the note is the summary with the advice."""
    headings = [line for line in NOTE.read_text().splitlines() if line.startswith("## ")]
    assert headings[-1] == "## Samenvatting en advies"


def test_choice_rows_link_the_note() -> None:
    """The Stackable and Broker rows of keuzes-nu-en-later link the note."""
    lines = CHOICES.read_text().splitlines()
    for prefix in ("| Dataplatform als geheel |", "| Broker | Apache Kafka via Stackable"):
        assert "2026-12-24-stackable-platform.md" in next(line for line in lines if line.startswith(prefix))
