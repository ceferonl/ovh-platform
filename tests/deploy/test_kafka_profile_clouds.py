"""Check the cloud overlays of the Strimzi Kafka profile offline."""

import re
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_gitops import REPO_ROOT, kustomize_build

OVERLAYS = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "overlays"
OVERLAY = OVERLAYS / "azure"
SCALEWAY = OVERLAYS / "scaleway"
COMPONENT = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "components" / "integration-layer"


def build(overlay: Path) -> list[dict]:
    """Return the documents of an overlay."""
    return [d for d in yaml.safe_load_all(kustomize_build(overlay)) if isinstance(d, dict)]


@pytest.fixture(scope="module", params=[OVERLAY, SCALEWAY], ids=lambda path: path.name)
def docs(request: pytest.FixtureRequest) -> list[dict]:
    """Return the documents of each cloud overlay."""
    return build(request.param)


@pytest.fixture(scope="module")
def azure_docs() -> list[dict]:
    """Return the documents of the azure overlay."""
    return build(OVERLAY)


@pytest.fixture(scope="module")
def scaleway_docs() -> list[dict]:
    """Return the documents of the scaleway overlay."""
    return build(SCALEWAY)


def one(docs: list[dict], kind: str, name: str) -> dict:
    """Return the single document with this kind and name."""
    (doc,) = [d for d in docs if (d["kind"], d["metadata"]["name"]) == (kind, name)]
    return doc


def test_overlay_uses_premium_disks(azure_docs: list[dict]) -> None:
    """The brokers keep their data on premium disks."""
    (volume,) = one(azure_docs, "KafkaNodePool", "brokers")["spec"]["storage"]["volumes"]
    assert (volume["class"], volume["size"], volume["deleteClaim"]) == ("managed-csi-premium", "20Gi", False)


def test_brokers_run_on_the_kafka_pool(azure_docs: list[dict]) -> None:
    """The brokers require the kafka node label and stay spread."""
    affinity = one(azure_docs, "KafkaNodePool", "brokers")["spec"]["template"]["pod"]["affinity"]
    terms = affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"]
    assert terms == [{"matchExpressions": [{"key": "workload", "operator": "In", "values": ["kafka"]}]}]
    assert affinity["podAntiAffinity"]  # the spread of the base stays


def test_scaleway_uses_block_storage(scaleway_docs: list[dict]) -> None:
    """The brokers keep their data on block storage."""
    (volume,) = one(scaleway_docs, "KafkaNodePool", "brokers")["spec"]["storage"]["volumes"]
    assert (volume["class"], volume["size"], volume["deleteClaim"]) == ("sbs-default", "20Gi", False)


def test_scaleway_brokers_spread_over_nodes(scaleway_docs: list[dict]) -> None:
    """The brokers stay spread over the nodes of the one pool."""
    affinity = one(scaleway_docs, "KafkaNodePool", "brokers")["spec"]["template"]["pod"]["affinity"]
    terms = affinity["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
    assert [term["topologyKey"] for term in terms] == ["kubernetes.io/hostname"]
    assert "nodeAffinity" not in affinity


def test_overlay_pins_kafka_4_4(docs: list[dict]) -> None:
    """Kafka runs 4.4 with a TLS listener only and small operators."""
    kafka = one(docs, "Kafka", "srdp-kafka")["spec"]
    assert (kafka["kafka"]["version"], kafka["kafka"]["metadataVersion"]) == ("4.4.0", "4.4-IV2")
    assert [item["name"] for item in kafka["kafka"]["listeners"]] == ["tls"]
    requests = {"requests": {"cpu": "50m", "memory": "256Mi"}}
    assert kafka["entityOperator"]["topicOperator"]["resources"] == requests
    assert kafka["entityOperator"]["userOperator"]["resources"] == requests


def test_connect_comes_from_the_chart(docs: list[dict]) -> None:
    """The overlay holds no Connect worker of its own."""
    assert not [d for d in docs if d["kind"] in {"Deployment", "ConfigMap"}]


def test_verify_only_reads_soap_events(docs: list[dict]) -> None:
    """The verify user reads the SOAP event topic and nothing else."""
    user = one(docs, "KafkaUser", "verify")
    assert user["metadata"]["namespace"] == "kafka-profile"
    assert user["metadata"]["labels"]["strimzi.io/cluster"] == "srdp-kafka"
    assert user["spec"]["authentication"]["type"] == "tls"
    acls = user["spec"]["authorization"]["acls"]
    assert {(a["resource"]["type"], a["resource"]["name"], a["resource"]["patternType"]) for a in acls} == {
        ("topic", "srdp.hr.contract.changed", "literal"),
        ("group", "console-consumer-", "prefix"),
    }
    assert {a["resource"]["type"]: set(a["operations"]) for a in acls} == {
        "topic": {"Read", "Describe"},
        "group": {"Read"},
    }


def test_component_names_no_cloud() -> None:
    """The shared component stays usable for another cloud."""
    text = "\n".join(p.read_text().lower() for p in COMPONENT.iterdir())
    assert text
    assert not re.search(r"azure|managed-csi|ovh|cinder|scaleway|sbs-", text)
