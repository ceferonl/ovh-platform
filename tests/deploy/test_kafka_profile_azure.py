"""Check the Azure overlay of the Strimzi Kafka profile offline."""

import re

import pytest
import yaml
from tests.deploy.test_gitops import REPO_ROOT, kustomize_build

OVERLAY = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "overlays" / "azure"
COMPONENT = REPO_ROOT / "deploy" / "kubernetes" / "kafka-profile" / "components" / "integration-layer"


@pytest.fixture(scope="module")
def docs() -> list[dict]:
    """Return the documents of the azure overlay."""
    return [d for d in yaml.safe_load_all(kustomize_build(OVERLAY)) if isinstance(d, dict)]


def one(docs: list[dict], kind: str, name: str) -> dict:
    """Return the single document with this kind and name."""
    (doc,) = [d for d in docs if (d["kind"], d["metadata"]["name"]) == (kind, name)]
    return doc


def test_overlay_uses_premium_disks(docs: list[dict]) -> None:
    """The brokers keep their data on premium disks."""
    (volume,) = one(docs, "KafkaNodePool", "brokers")["spec"]["storage"]["volumes"]
    assert (volume["class"], volume["size"], volume["deleteClaim"]) == ("managed-csi-premium", "20Gi", False)


def test_brokers_run_on_the_kafka_pool(docs: list[dict]) -> None:
    """The brokers require the kafka node label and stay spread."""
    affinity = one(docs, "KafkaNodePool", "brokers")["spec"]["template"]["pod"]["affinity"]
    terms = affinity["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"]
    assert terms == [{"matchExpressions": [{"key": "workload", "operator": "In", "values": ["kafka"]}]}]
    assert affinity["podAntiAffinity"]  # the spread of the base stays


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
