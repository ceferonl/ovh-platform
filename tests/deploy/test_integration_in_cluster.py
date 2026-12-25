"""Check offline how the Secrets of Strimzi and the platform reach the clients in the cluster."""

import json
import re
import shutil

import pytest
import yaml
from tests.deploy.test_chart import REPO_ROOT, find, render
from tests.deploy.test_gitops import built_documents, chart_secret_keys, gravitee_secret_keys
from tests.deploy.test_integration_chart import INTEGRATION_CHART, KAFKA_DEPLOYMENTS
from tests.deploy.test_kafka_profile_clouds import OVERLAY

LAYER = REPO_ROOT / "deploy" / "kubernetes" / "integration-in-cluster"
VALUES = LAYER / "values.yaml"
AZURE = REPO_ROOT / "deploy" / "opentofu" / "azure"

BOOTSTRAP = "srdp-kafka-kafka-bootstrap.kafka-profile.svc:9093"
CLUSTER_CA = "srdp-kafka-cluster-ca-cert"
KAFKA_KEYS = {"bootstrap", "ca.crt", "client.crt", "client.key"}
KAFKA_TARGETS = {
    "srdp": {"kafka-cdc-reader", "kafka-publisher", "kafka-lineage", "kafka-subscriber"},
    "integration": {"kafka-cdc-connect", "kafka-uc3", "kafka-camel-soap", "kafka-verify"},
}
# The script cluster_integration_secrets.py makes these two.
SCRIPT_SECRETS = {"integration-uc3", "integration-soap"}
# Each store as (namespace, name), with the namespace that it reads.
STORES = {
    ("srdp", "kafka-clients"): "kafka-profile",
    ("integration", "kafka-clients"): "kafka-profile",
    ("integration", "platform"): "srdp",
}
PLATFORM_SOURCES = {
    "integration-db": {
        "PGHOST": ("srdp-chart-values", "postgres-host"),
        "PGPORT": ("srdp-chart-values", "postgres-port"),
        "ca.crt": ("postgres-ca", "ca.crt"),
        "HR_CDC_PASSWORD": ("srdp-hr-source", "cdc-password"),
        "UC3_PASSWORD": ("srdp-uc3", "db-password"),
        "GRAVITEE_DB_PASSWORD": ("srdp-gravitee", "db-password"),
    },
    "integration-gravitee": {
        key: ("srdp-gravitee", key)
        for key in ("admin-password", "jwt-secret", "node-password", "properties-encryption-secret")
    },
}
# The keys that Strimzi writes to the Secret of a TLS user and to the CA Secret of the cluster.
STRIMZI_USER_KEYS = {"ca.crt", "user.crt", "user.key", "user.p12", "user.password"}
STRIMZI_CA_KEYS = {"ca.crt", "ca.p12", "ca.password"}
TEMPLATE = re.compile(r'\{\{ index \. "([^"]+)" \}\}')

needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")


@pytest.fixture(scope="module")
def docs() -> list[dict]:
    """Return the documents of the layer."""
    return built_documents(LAYER)


def render_chart() -> list[dict]:
    """Render the integration chart with values.yaml and the two values that a recipe adds."""
    return render(
        chart=INTEGRATION_CHART,
        set_values=("global.domain=dev.example.test", "graviteeSetup.upstream=https://api.dev.example.test"),
        extra_args=("-f", str(VALUES)),
    )


def integration_secret_keys() -> set[tuple[str, str]]:
    """Return each (Secret, key) that the rendered integration chart and Gravitee read."""
    return chart_secret_keys(render_chart()) | gravitee_secret_keys()


def external_secrets(docs: list[dict]) -> list[dict]:
    """Return the ExternalSecrets of the layer."""
    return [d for d in docs if d["kind"] == "ExternalSecret"]


def source_keys() -> dict[str, set[str]]:
    """Return the keys of every source Secret, as Strimzi, Key Vault and OpenTofu write them."""
    keys = {name: set(spec) for name, spec in json.loads((AZURE / "keyvault-secrets.json").read_text()).items()}
    secrets_tf = (AZURE / "secrets.tf").read_text()
    keys["srdp-chart-values"] = set(re.findall(r"^\s+(postgres-\w+)\s+= ", secrets_tf, re.MULTILINE))
    assert 'jsonencode({ "ca.crt" = file(' in secrets_tf
    keys["postgres-ca"] = {"ca.crt"}
    users = [d["metadata"]["name"] for d in built_documents(OVERLAY) if d["kind"] == "KafkaUser"]
    return keys | dict.fromkeys(users, STRIMZI_USER_KEYS) | {CLUSTER_CA: STRIMZI_CA_KEYS}


def delivered(external_secret: dict, keys: dict[str, set[str]]) -> dict[str, tuple[str, str]]:
    """Return {key: (source Secret, source key)} after the rewrites, and fail when two sources give one key."""
    result: dict[str, tuple[str, str]] = {}
    for source in external_secret["spec"]["dataFrom"]:
        name = source["extract"]["key"]
        for key in keys[name]:
            rewritten = key
            for rule in source.get("rewrite", []):
                target = re.sub(r"\$(\d+)", r"\\g<\1>", rule["regexp"]["target"])
                rewritten = re.sub(rule["regexp"]["source"], target, rewritten)
            assert rewritten not in result, (external_secret["metadata"]["name"], rewritten)
            result[rewritten] = (name, key)
    return result


def resolved(external_secret: dict, keys: dict[str, set[str]]) -> dict[str, tuple[str, str]]:
    """Return {target key: (source Secret, source key)} of every template expression."""
    available = delivered(external_secret, keys)
    result = {}
    for target, value in external_secret["spec"]["target"]["template"]["data"].items():
        if "{{" in value:
            match = TEMPLATE.fullmatch(value)
            assert match, (target, value)
            result[target] = available[match[1]]
    return result


def test_every_kafka_client_gets_its_secret(docs: list[dict]) -> None:
    """Both namespaces hold exactly the kafka- Secrets of their clients, with the four keys of the contract."""
    kafka = [d for d in external_secrets(docs) if d["spec"]["secretStoreRef"]["name"] == "kafka-clients"]
    targets = {namespace: set() for namespace in KAFKA_TARGETS}
    for doc in kafka:
        target = doc["spec"]["target"]
        targets[doc["metadata"]["namespace"]].add(target["name"])
        assert set(target["template"]["data"]) == KAFKA_KEYS, target["name"]
        assert target["template"]["data"]["bootstrap"] == BOOTSTRAP, target["name"]
    assert targets == KAFKA_TARGETS
    assert len(kafka) == sum(map(len, KAFKA_TARGETS.values()))


def test_ca_of_the_cluster_reaches_the_clients(docs: list[dict]) -> None:
    """ca.crt comes from srdp-kafka-cluster-ca-cert and never from the Secret of the user."""
    keys = source_keys()
    names = set().union(*KAFKA_TARGETS.values())
    kafka = {d["spec"]["target"]["name"]: d for d in external_secrets(docs) if d["spec"]["target"]["name"] in names}
    assert set(kafka) == names
    for name, doc in kafka.items():
        user = name.removeprefix("kafka-")
        assert doc["spec"]["target"]["template"]["data"]["ca.crt"] == '{{ index . "cluster-ca.crt" }}', name
        (ca,) = [s for s in doc["spec"]["dataFrom"] if s["extract"]["key"] == CLUSTER_CA]
        assert ca["rewrite"] == [{"regexp": {"source": "^(.*)$", "target": "cluster-$1"}}], name
        assert resolved(doc, keys) == {
            "ca.crt": (CLUSTER_CA, "ca.crt"),
            "client.crt": (user, "user.crt"),
            "client.key": (user, "user.key"),
        }, name


def test_platform_keys_come_from_their_source(docs: list[dict]) -> None:
    """Each template of integration-db and integration-gravitee resolves to the right key of the right Secret."""
    keys = source_keys()
    platform = [d for d in external_secrets(docs) if d["spec"]["secretStoreRef"]["name"] == "platform"]
    assert {d["spec"]["target"]["name"]: resolved(d, keys) for d in platform} == PLATFORM_SOURCES


def test_stores_read_only_their_secrets(docs: list[dict]) -> None:
    """Each Role allows only get on secrets, and its resourceNames equal the keys that its store extracts."""
    stores = {(d["metadata"]["namespace"], d["metadata"]["name"]): d for d in docs if d["kind"] == "SecretStore"}
    assert {key: d["spec"]["provider"]["kubernetes"]["remoteNamespace"] for key, d in stores.items()} == STORES
    extracted = {key: set() for key in STORES}
    for doc in external_secrets(docs):
        reference = doc["spec"]["secretStoreRef"]
        assert reference["kind"] == "SecretStore"
        extracted[doc["metadata"]["namespace"], reference["name"]] |= {
            s["extract"]["key"] for s in doc["spec"]["dataFrom"]
        }
    roles = {(d["metadata"]["namespace"], d["metadata"]["name"]): d["rules"] for d in docs if d["kind"] == "Role"}
    bindings = [d for d in docs if d["kind"] == "RoleBinding"]
    accounts = {(d["metadata"]["namespace"], d["metadata"]["name"]) for d in docs if d["kind"] == "ServiceAccount"}
    assert (len(roles), len(bindings), len(accounts)) == (len(STORES),) * 3
    assert not [d for d in docs if d["kind"].startswith("Cluster")]
    for (namespace, name), store in stores.items():
        provider = store["spec"]["provider"]["kubernetes"]
        assert provider["server"] == {"caProvider": {"type": "ConfigMap", "name": "kube-root-ca.crt", "key": "ca.crt"}}
        account = provider["auth"]["serviceAccount"]["name"]
        assert (namespace, account) in accounts
        subject = {"kind": "ServiceAccount", "name": account, "namespace": namespace}
        (binding,) = [b for b in bindings if b["subjects"] == [subject]]
        assert binding["metadata"]["namespace"] == provider["remoteNamespace"]
        assert binding["roleRef"]["kind"] == "Role"
        (rule,) = roles[provider["remoteNamespace"], binding["roleRef"]["name"]]
        assert (rule["apiGroups"], rule["resources"], rule["verbs"]) == ([""], ["secrets"], ["get"])
        assert len(rule["resourceNames"]) == len(set(rule["resourceNames"]))
        assert set(rule["resourceNames"]) == extracted[namespace, name], (namespace, name)


@needs_helm
def test_chart_reads_only_delivered_keys(docs: list[dict]) -> None:
    """Every (secret, key) that the rendered integration-chart and Gravitee read is delivered here or by the script."""
    made = {
        (d["spec"]["target"]["name"], key)
        for d in external_secrets(docs)
        if d["metadata"]["namespace"] == "integration"
        for key in d["spec"]["target"]["template"]["data"]
    }
    read = integration_secret_keys()
    assert {secret for secret, _ in read} >= SCRIPT_SECRETS
    assert {(secret, key) for secret, key in read if secret not in SCRIPT_SECRETS} == made


@needs_helm
def test_values_turn_every_part_on() -> None:
    """The chart with values.yaml runs the three Kafka workloads at one replica, with stub, receiver and replay."""
    manifests = render_chart()
    replicas = {name: find(manifests, "Deployment", name)["spec"]["replicas"] for name in KAFKA_DEPLOYMENTS}
    assert replicas == {"kafka-connect": 1, "uc3": 1, "camel-soap": 1}
    find(manifests, "Deployment", "uc3-sftp-receiver")
    for name in ("soap-stub", "uc3-replay", "kafka-verify"):
        find(manifests, "CronJob", name)


def test_values_leave_the_domain_to_the_recipe() -> None:
    """values.yaml sets the addresses inside the cluster, and no domain or upstream."""
    values = yaml.safe_load(VALUES.read_text())
    assert "global" not in values
    assert values["uc3"]["oeapiBaseUrl"] == "http://gravitee-apim-gateway:82/v2/oeapi"
    assert values["graviteeSetup"] == {"managementUrl": "http://gravitee-apim-api:83"}


def test_layer_makes_the_namespace(docs: list[dict]) -> None:
    """The layer makes only the namespace integration, because srdp and kafka-profile exist before it."""
    assert [d["metadata"]["name"] for d in docs if d["kind"] == "Namespace"] == ["integration"]


def test_shared_layer_names_no_cloud() -> None:
    """No file names a cloud or a StorageClass, because #350 uses the same layer."""
    text = "\n".join(p.read_text().lower() for p in LAYER.iterdir())
    assert text
    assert not re.search(r"azure|key.?vault|managed-csi|ovh|okms|cinder|scaleway|sbs-|storageclass", text)
