"""Check the Strimzi Kafka profile base offline against the Compose init script."""

import os
import re
from pathlib import Path

import yaml
from tests.deploy.test_gitops import REPO_ROOT, kustomize_build

BASE = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "base"
OVERLAY = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "overlays" / "ovhcloud"
PROBES = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "components" / "spike-probes"
INIT_SCRIPT = REPO_ROOT / "deploy" / "docker" / "kafka-init.sh"
RFC1123 = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")


def render(kind: str) -> list[dict]:
    """Return the rendered base documents of one kind."""
    docs = yaml.safe_load_all(kustomize_build(BASE))
    return [d for d in docs if isinstance(d, dict) and d.get("kind") == kind]


def base_topics() -> list[dict]:
    """Return the KafkaTopic documents of the base."""
    return render("KafkaTopic")


def base_users() -> list[dict]:
    """Return the KafkaUser documents of the base."""
    return render("KafkaUser")


def base_topic_names() -> set[str]:
    """Return the Kafka topic names, read from spec.topicName."""
    return {t["spec"]["topicName"] for t in base_topics()}


def init_script_text() -> str:
    """Return the init script with line continuations joined."""
    return INIT_SCRIPT.read_text().replace("\\\n", " ")


def init_script_topic_configs() -> dict[str, dict[str, str]]:
    """Return topic name to config of every topic the init script creates."""
    text = init_script_text()
    tables = re.search(r"for table in ([\w ]+); do", text)
    names = re.search(r"for name in ([\w ]+); do", text)
    assert tables
    assert names
    loops = {
        "hr-cdc.public.$table": [f"hr-cdc.public.{n}" for n in tables[1].split()],
        "hr-cdc.connect-$name": [f"hr-cdc.connect-{n}" for n in names[1].split()],
    }
    result: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        match = re.match(r"\s*topic --topic (\S+)(.*)", line)
        if not match:
            continue
        configs = dict(re.findall(r"--config (\w+(?:\.\w+)*)=(\S+)", match[2]))
        for name in loops.get(match[1].strip(chr(34)), [match[1]]):
            result[name] = configs
    return result


def init_script_topics() -> set[str]:
    """Return the topic names of the init script."""
    return set(init_script_topic_configs())


def init_script_acls() -> set[tuple[str, str, str, str, frozenset[str]]]:
    """Return (user, resource type, name, pattern, operations) of every acl line."""
    acls = set()
    for line in init_script_text().splitlines():
        match = re.match(r"\s*acl --allow-principal User:(\S+)(.*)", line)
        if not match:
            continue
        rest = match[2]
        operations = frozenset(re.findall(r"--operation (\w+)", rest))
        resource = re.search(r"--(topic|group) (\S+)", rest)
        assert resource
        pattern = "prefix" if "--resource-pattern-type prefixed" in rest else "literal"
        acls.add((match[1], resource[1], resource[2], pattern, operations))
    return acls


def base_acls() -> set[tuple[str, str, str, str, frozenset[str]]]:
    """Return the ACLs of every KafkaUser in the same shape as the init script."""
    return {
        (
            u["metadata"]["name"],
            a["resource"]["type"],
            a["resource"]["name"],
            a["resource"]["patternType"],
            frozenset(a["operations"]),
        )
        for u in base_users()
        for a in u["spec"]["authorization"]["acls"]
    }


def connect_deployment() -> dict:
    """Return the Connect Deployment."""
    return render("Deployment")[0]


def connect_container() -> dict:
    """Return the Connect container."""
    return connect_deployment()["spec"]["template"]["spec"]["containers"][0]


def worker_properties() -> dict[str, str]:
    """Return the worker properties as a dict."""
    config_map = render("ConfigMap")[0]
    text = config_map["data"]["connect-worker.properties"]
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def test_base_topics_match_init_script() -> None:
    """The KafkaTopic names of the base equal the topics of kafka-init.sh."""
    assert base_topic_names() == init_script_topics()


def test_base_topic_configs_match_init_script() -> None:
    """Each base topic holds the init script configs, with min.insync.replicas extra."""
    expected = init_script_topic_configs()
    for topic in base_topics():
        config = {k: str(v) for k, v in topic["spec"]["config"].items()}
        assert expected[topic["spec"]["topicName"]].items() <= config.items()
        assert config["min.insync.replicas"] == "2"
        assert topic["spec"]["replicas"] == 3


def test_base_acls_match_init_script() -> None:
    """Every KafkaUser ACL of the base equals an acl line of kafka-init.sh, and back."""
    assert base_acls() == init_script_acls()


def test_base_users_use_mtls() -> None:
    """Every KafkaUser signs in with authentication type tls."""
    assert {u["spec"]["authentication"]["type"] for u in base_users()} == {"tls"}


def test_base_resources_carry_cluster_label() -> None:
    """Every KafkaTopic and KafkaUser has the strimzi.io/cluster label."""
    for doc in [*base_topics(), *base_users()]:
        assert doc["metadata"]["labels"]["strimzi.io/cluster"] == "srdp-kafka"


def test_base_has_no_ovhcloud_value() -> None:
    """The rendered base holds no OVHcloud StorageClass, flavor, region or nodeport."""
    text = kustomize_build(BASE).lower()
    for pattern in (r"cinder", r"\bovh", r"\bb3-8\b", r"nodeport", r"\brbx(-a)?\b", r"\bgra\d*\b", r"\bsbg\d*\b"):
        assert not re.search(pattern, text)


def test_base_topic_names_are_rfc1123() -> None:
    """Every KafkaTopic has a valid metadata.name and the Kafka name in spec.topicName."""
    for topic in base_topics():
        name = topic["metadata"]["name"]
        assert RFC1123.match(name)
        assert name == re.sub(r"[._]", "-", topic["spec"]["topicName"])


def test_base_has_connect_deployment() -> None:
    """The base has the Connect Deployment with the srdp-kafka-connect image and the cdc-connect user."""
    assert connect_deployment()["metadata"]["name"] == "srdp-kafka-connect"
    assert connect_container()["image"] == "srdp-kafka-connect"
    secrets = {
        v["secret"]["secretName"] for v in connect_deployment()["spec"]["template"]["spec"]["volumes"] if "secret" in v
    }
    assert "cdc-connect" in secrets
    assert "cdc-connect" in {u["metadata"]["name"] for u in base_users()}


def test_connect_overrides_start_script() -> None:
    """The Connect container runs connect-distributed.sh with the ConfigMap config, not start.sh."""
    assert connect_container()["command"] == [
        "/opt/kafka/bin/connect-distributed.sh",
        "/config/connect-worker.properties",
    ]


def test_connect_worker_config_uses_mtls() -> None:
    """The worker config has SSL with PKCS12 for every prefix, no sasl key and no literal password."""
    props = worker_properties()
    assert not [k for k in props if "sasl" in k]
    for prefix in ("", "producer.", "consumer.", "admin."):
        assert props[f"{prefix}security.protocol"] == "SSL"
        assert props[f"{prefix}ssl.keystore.type"] == "PKCS12"
        assert props[f"{prefix}ssl.truststore.type"] == "PEM"
        for key in ("ssl.keystore.password", "ssl.key.password"):
            assert props[f"{prefix}{key}"] == "${env:KAFKA_CONNECT_KEYSTORE_PASSWORD}"
    assert props["config.providers"] == "env"
    assert props["bootstrap.servers"] == "srdp-kafka-kafka-bootstrap:9093"
    for name in ("config", "offset", "status"):
        assert props[f"{name}.storage.replication.factor"] == "3"
    assert props["group.id"] == "hr-cdc-connect"


def test_base_cluster_is_kraft_with_three_nodes() -> None:
    """The node pool has three replicas with the controller and broker roles."""
    pool = render("KafkaNodePool")[0]
    assert pool["spec"]["replicas"] == 3
    assert set(pool["spec"]["roles"]) == {"controller", "broker"}
    kafka = render("Kafka")[0]
    listener = kafka["spec"]["kafka"]["listeners"][0]
    assert (listener["port"], listener["tls"], listener["authentication"]["type"]) == (9093, True, "tls")


def test_base_uses_strimzi_v1_api() -> None:
    """Every Strimzi document uses exactly kafka.strimzi.io/v1."""
    docs = [d for d in yaml.safe_load_all(kustomize_build(BASE)) if isinstance(d, dict)]
    versions = {d["apiVersion"] for d in docs if "strimzi.io" in d["apiVersion"]}
    assert versions == {"kafka.strimzi.io/v1"}


def test_base_storage_has_no_class() -> None:
    """No node pool storage volume sets a class."""
    pool = render("KafkaNodePool")[0]
    assert all("class" not in volume for volume in pool["spec"]["storage"]["volumes"])


def test_base_spreads_brokers_over_nodes() -> None:
    """The node pool keeps its own broker pods, by the labels of Strimzi, on different nodes."""
    pool = render("KafkaNodePool")[0]
    affinity = pool["spec"]["template"]["pod"]["affinity"]["podAntiAffinity"]
    assert affinity["requiredDuringSchedulingIgnoredDuringExecution"] == [
        {
            "topologyKey": "kubernetes.io/hostname",
            "labelSelector": {
                "matchLabels": {"strimzi.io/cluster": "srdp-kafka", "strimzi.io/pool-name": "brokers"},
            },
        }
    ]
    assert pool["metadata"]["name"] == "brokers"
    assert pool["metadata"]["labels"]["strimzi.io/cluster"] == "srdp-kafka"


def test_base_sets_broker_resources() -> None:
    """The node pool requests 500m CPU and 2Gi memory, limits memory, and sets a 1g heap."""
    spec = render("KafkaNodePool")[0]["spec"]
    assert spec["resources"] == {"requests": {"cpu": "500m", "memory": "2Gi"}, "limits": {"memory": "2Gi"}}
    assert spec["jvmOptions"] == {"-Xms": "1g", "-Xmx": "1g"}


def render_overlay(tmp_path: Path, *, with_probes: bool = False) -> list[dict]:
    """Return the documents of the ovhcloud overlay, with spike-probes when asked."""
    lines = [
        "apiVersion: kustomize.config.k8s.io/v1beta1",
        "kind: Kustomization",
        f"resources: [{os.path.relpath(OVERLAY, tmp_path)}]",
    ]
    if with_probes:
        lines.append(f"components: [{os.path.relpath(PROBES, tmp_path)}]")
    (tmp_path / "kustomization.yaml").write_text("\n".join(lines) + "\n")
    return [d for d in yaml.safe_load_all(kustomize_build(tmp_path)) if isinstance(d, dict)]


def overlay_doc(tmp_path: Path, kind: str) -> dict:
    """Return the first overlay document of one kind."""
    return next(d for d in render_overlay(tmp_path) if d["kind"] == kind)


def probe_docs(tmp_path: Path, kind: str) -> list[dict]:
    """Return the spike-probes documents of one kind."""
    return [
        d for d in render_overlay(tmp_path, with_probes=True) if d["kind"] == kind and "spike" in d["metadata"]["name"]
    ]


def test_overlay_storage_is_cinder(tmp_path: Path) -> None:
    """The ovhcloud overlay sets a csi-cinder StorageClass on the node pool."""
    volumes = overlay_doc(tmp_path, "KafkaNodePool")["spec"]["storage"]["volumes"]
    assert len(volumes) == 1
    assert volumes[0]["class"] == "csi-cinder-high-speed"
    assert volumes[0]["size"] == "10Gi"
    assert volumes[0]["type"] == "persistent-claim"


def test_overlay_external_listener_is_restricted(tmp_path: Path) -> None:
    """The external listener is nodeport with Local traffic policy, mTLS and one ipBlock peer."""
    listeners = {x["name"]: x for x in overlay_doc(tmp_path, "Kafka")["spec"]["kafka"]["listeners"]}
    external = listeners["external"]
    assert (external["port"], external["type"], external["tls"]) == (9094, "nodeport", True)
    assert external["authentication"]["type"] == "tls"
    assert external["configuration"]["externalTrafficPolicy"] == "Local"
    assert external["networkPolicyPeers"] == [{"ipBlock": {"cidr": "CHANGE_ME_CLIENT_CIDR"}}]


def test_overlay_keeps_internal_tls_listener(tmp_path: Path) -> None:
    """The overlay still has the internal tls listener of the base."""
    listeners = {x["name"]: x for x in overlay_doc(tmp_path, "Kafka")["spec"]["kafka"]["listeners"]}
    assert (listeners["tls"]["port"], listeners["tls"]["type"]) == (9093, "internal")


def test_overlay_pins_kafka_version(tmp_path: Path) -> None:
    """The overlay pins Kafka 4.3.2 with metadata version 4.3-IV0."""
    kafka = overlay_doc(tmp_path, "Kafka")["spec"]["kafka"]
    assert (kafka["version"], kafka["metadataVersion"]) == ("4.3.2", "4.3-IV0")


def test_overlay_node_pool_sets_only_storage(tmp_path: Path) -> None:
    """The ovhcloud overlay changes nothing on the node pool of the base except its storage."""
    base = render("KafkaNodePool")[0]
    overlay = overlay_doc(tmp_path, "KafkaNodePool")
    assert overlay["metadata"] == base["metadata"]
    assert {k: v for k, v in overlay["spec"].items() if k != "storage"} == {
        k: v for k, v in base["spec"].items() if k != "storage"
    }


def test_overlay_commits_no_ip(tmp_path: Path) -> None:
    """The overlay holds only the CHANGE_ME_CLIENT_CIDR placeholder, no IPv4 address."""
    text = "\n".join(p.read_text() for p in OVERLAY.iterdir())
    assert "CHANGE_ME_CLIENT_CIDR" in text
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)


OPERATIONS = {"readwrite": frozenset({"Read", "Write", "Describe"}), "admin": frozenset({"All"})}
# locals.acl_rules of deploy/opentofu/ovhcloud/kafka-spike/main.tf, without the hr-cdc-managed topic
# that only the managed Kafka had. admin on spike.connect-* becomes All on prefix spike.connect-.
EXPECTED_TOPIC_ACLS = {
    ("spike-connect", "topic", "spike.hr-cdc.public.employee", "literal", OPERATIONS["readwrite"]),
    ("spike-connect", "topic", "spike.connect-", "prefix", OPERATIONS["admin"]),
    ("spike-dagster", "topic", "spike.gold.events", "literal", OPERATIONS["readwrite"]),
    ("spike-camel", "topic", "spike.camel", "literal", OPERATIONS["readwrite"]),
    ("spike-probe", "topic", "spike.probe", "literal", OPERATIONS["readwrite"]),
}
# Consumer groups: spike.py:496-498 (probe, dagster, cdc), connect-worker.properties.tmpl:30 (spike-connect)
# and the groupId spike-camel-{{env:KAFKA_SPIKE_RUN_ID}} of the Camel route.
EXPECTED_GROUP_ACLS = {
    ("spike-connect", "group", "spike-connect", "literal", frozenset({"Read"})),
    ("spike-connect", "group", "spike-cdc-", "prefix", frozenset({"Read"})),
    ("spike-dagster", "group", "spike-dagster-", "prefix", frozenset({"Read"})),
    ("spike-probe", "group", "spike-probe-", "prefix", frozenset({"Read"})),
    ("spike-camel", "group", "spike-camel-", "prefix", frozenset({"Read"})),
}


def probe_acls(tmp_path: Path, resource_type: str) -> set[tuple[str, str, str, str, frozenset[str]]]:
    """Return the ACLs of the spike users on one resource type."""
    return {
        (
            u["metadata"]["name"],
            a["resource"]["type"],
            a["resource"]["name"],
            a["resource"]["patternType"],
            frozenset(a["operations"]),
        )
        for u in probe_docs(tmp_path, "KafkaUser")
        for a in u["spec"]["authorization"]["acls"]
        if a["resource"]["type"] == resource_type
    }


def test_spike_probes_topic_acls_match_kafka_spike(tmp_path: Path) -> None:
    """The topic ACLs of spike-probes equal acl_rules of kafka-spike/main.tf."""
    assert probe_acls(tmp_path, "topic") == EXPECTED_TOPIC_ACLS


def test_spike_probes_have_group_acls(tmp_path: Path) -> None:
    """Each spike user has Read on the consumer groups that its client uses."""
    assert probe_acls(tmp_path, "group") == EXPECTED_GROUP_ACLS


def test_spike_probes_topics_and_users(tmp_path: Path) -> None:
    """The component adds the seven spike topics and four mTLS users with the cluster label."""
    topics = {t["spec"]["topicName"] for t in probe_docs(tmp_path, "KafkaTopic")}
    assert topics == {
        "spike.gold.events",
        "spike.camel",
        "spike.probe",
        "spike.hr-cdc.public.employee",
        "spike.connect-configs",
        "spike.connect-offsets",
        "spike.connect-status",
    }
    users = probe_docs(tmp_path, "KafkaUser")
    assert {u["metadata"]["name"] for u in users} == {"spike-connect", "spike-dagster", "spike-camel", "spike-probe"}
    for doc in [*users, *probe_docs(tmp_path, "KafkaTopic")]:
        assert doc["metadata"]["labels"]["strimzi.io/cluster"] == "srdp-kafka"
        assert doc["metadata"]["namespace"] == "kafka-profile"
    assert {u["spec"]["authentication"]["type"] for u in users} == {"tls"}


def test_spike_connect_topics_are_compact(tmp_path: Path) -> None:
    """The three spike.connect-* topics have cleanup.policy compact, 3 replicas and 1 partition."""
    topics = [t for t in probe_docs(tmp_path, "KafkaTopic") if t["spec"]["topicName"].startswith("spike.connect-")]
    assert len(topics) == 3
    for topic in topics:
        assert topic["spec"]["config"]["cleanup.policy"] == "compact"
        assert (topic["spec"]["replicas"], topic["spec"]["partitions"]) == (3, 1)
