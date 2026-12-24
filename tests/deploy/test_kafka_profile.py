"""Check the Strimzi Kafka profile base offline against the Compose init script."""

import re

import yaml
from tests.deploy.test_gitops import REPO_ROOT, kustomize_build

BASE = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "base"
INIT_SCRIPT = REPO_ROOT / "deploy" / "docker" / "hhs-kafka-init.sh"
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
    """The KafkaTopic names of the base equal the topics of hhs-kafka-init.sh."""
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
    """Every KafkaUser ACL of the base equals an acl line of hhs-kafka-init.sh, and back."""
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
    """The base has the Connect Deployment with the hhs-kafka-connect image and the cdc-connect user."""
    assert connect_deployment()["metadata"]["name"] == "srdp-kafka-connect"
    assert connect_container()["image"] == "hhs-kafka-connect"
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
