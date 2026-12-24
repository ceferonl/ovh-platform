"""Check the OpenMetadata base of the GitOps tree: render the pinned upstream charts offline."""

import base64
import copy
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_gitops import FAKE_CHART_VALUES, GITOPS, set_path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE = GITOPS / "openmetadata/base"
CHARTS = GITOPS / "openmetadata/charts"
NAMESPACE = "srdp"
RELEASE_FILES = {"openmetadata": "helmrelease.yaml", "openmetadata-search": "helmrelease-search.yaml"}
SERVER = "docker.io/openmetadata/server:2.1.2@sha256:0a9eebfc52f076373d3e4b2fb7cc9986b638f0ee3d75a2ef532ee3eee2ced515"
SEARCH = (
    "docker.io/opensearchproject/opensearch:3.4.0"
    "@sha256:1647ce2e07371f1ac8bbad28890a64ef77c5a694a61f656120f0ace09e66bf48"
)
OUTSIDE_SECRETS = {"srdp-openmetadata", "srdp-openmetadata-jwt", "postgres-ca"}
SERVER_CONTAINERS = {"run-db-migrations", "openmetadata", "cron-reindex"}

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")


@pytest.fixture(scope="module", autouse=True)
def _upstream_charts() -> None:
    """Fail rather than skip without the chart archives, so CI cannot pass by testing nothing."""
    if not all((CHARTS / f"{chart}-{version}.tgz").is_file() for chart, version in pinned_charts()):
        pytest.fail("charts missing, run `just openmetadata-charts`")


def release(name: str) -> dict:
    """Return the HelmRelease of a release name."""
    return yaml.safe_load((BASE / RELEASE_FILES[name]).read_text())


def pinned_charts() -> list[tuple[str, str]]:
    """Return the chart name and version of every HelmRelease."""
    specs = [release(name)["spec"]["chart"]["spec"] for name in RELEASE_FILES]
    return [(spec["chart"], spec["version"]) for spec in specs]


def chart_pins() -> dict[str, str]:
    """Return the chart version per release name."""
    return {name: release(name)["spec"]["chart"]["spec"]["version"] for name in RELEASE_FILES}


def render_release(name: str) -> list[dict]:
    """Render the pinned chart of a HelmRelease with its values and fake valuesFrom values."""
    spec = release(name)["spec"]
    values = copy.deepcopy(spec["values"])
    for ref in spec.get("valuesFrom", []):
        set_path(values, ref["targetPath"], FAKE_CHART_VALUES[ref["valuesKey"]])
    chart = spec["chart"]["spec"]
    archive = CHARTS / f"{chart['chart']}-{chart['version']}.tgz"
    result = subprocess.run(  # noqa: S603
        ["helm", "template", spec["releaseName"], str(archive), "--namespace", NAMESPACE, "--values", "-"],  # noqa: S607
        input=yaml.safe_dump(values),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def pod_specs(docs: list[dict]) -> list[dict]:
    """Return every pod spec in the render."""
    specs = []
    for doc in docs:
        if doc["kind"] == "Pod":
            specs.append(doc["spec"])
        elif doc["kind"] == "CronJob":
            specs.append(doc["spec"]["jobTemplate"]["spec"]["template"]["spec"])
        elif "template" in doc.get("spec", {}):
            specs.append(doc["spec"]["template"]["spec"])
    return specs


def containers(docs: list[dict]) -> list[dict]:
    """Return every container and init container in the render."""
    return [c for pod in pod_specs(docs) for c in [*pod.get("initContainers", []), *pod["containers"]]]


def images(docs: list[dict]) -> list[str]:
    """Return the image of every container."""
    return [c["image"] for c in containers(docs)]


def secret_names(docs: list[dict]) -> set[str]:
    """Return the name of every Secret that a pod reads or mounts."""
    names = set()
    for pod in pod_specs(docs):
        names |= {ref["name"] for ref in pod.get("imagePullSecrets", [])}
        for volume in pod.get("volumes", []):
            if "secret" in volume:
                names.add(volume["secret"]["secretName"])
            names |= {s["secret"]["name"] for s in volume.get("projected", {}).get("sources", []) if "secret" in s}
    for container in containers(docs):
        names |= {s["secretRef"]["name"] for s in container.get("envFrom", []) if "secretRef" in s}
        refs = [e.get("valueFrom", {}) for e in container.get("env", [])]
        names |= {r["secretKeyRef"]["name"] for r in refs if "secretKeyRef" in r}
    return names


def server_containers(docs: list[dict]) -> list[dict]:
    """Return the migration, server and reindex containers."""
    found = [c for c in containers(docs) if c["name"] in SERVER_CONTAINERS]
    assert sorted(c["name"] for c in found) == sorted(SERVER_CONTAINERS)
    return found


def chart_secret_env(docs: list[dict]) -> dict[str, str]:
    """Decode the Secrets of the chart, without the double quotes that the chart encodes too."""
    return {
        key: base64.b64decode(value).decode().strip('"')
        for doc in docs
        if doc["kind"] == "Secret"
        for key, value in doc.get("data", {}).items()
    }


def test_charts_are_pinned() -> None:
    assert chart_pins() == {"openmetadata": "2.1.2", "openmetadata-search": "3.4.0"}


def test_justfile_pulls_the_pinned_charts() -> None:
    """`just openmetadata-charts` pulls the chart, version and repository that each HelmRelease names."""
    repositories = {
        doc["metadata"]["name"]: doc["spec"]["url"]
        for doc in yaml.safe_load_all((BASE / "helmrepository.yaml").read_text())
    }
    specs = [release(name)["spec"]["chart"]["spec"] for name in RELEASE_FILES]
    wanted = {(s["chart"], repositories[s["sourceRef"]["name"]], s["version"]) for s in specs}
    pulls = re.findall(r"helm pull (\S+) --repo (\S+) --version (\S+)", (REPO_ROOT / "Justfile").read_text())
    assert set(pulls) == wanted


@pytest.mark.parametrize(("name", "image"), [("openmetadata", SERVER), ("openmetadata-search", SEARCH)])
def test_every_image_has_the_digest(name: str, image: str) -> None:
    assert set(images(render_release(name))) == {image}


def test_secret_refs_exist() -> None:
    """Every Secret that a pod reads comes from the chart or from an ExternalSecret."""
    docs = render_release("openmetadata")
    made = {d["metadata"]["name"] for d in docs if d["kind"] == "Secret"}
    assert secret_names(docs) - made == OUTSIDE_SECRETS


def test_server_mounts_ca_and_keys() -> None:
    """The server, the migration and the reindex job mount the CA and the own key pair."""
    for container in server_containers(render_release("openmetadata")):
        mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
        assert mounts == {"/pg-ca": "postgres-ca", "/jwt": "jwt"}


def test_server_uses_own_keys() -> None:
    env = chart_secret_env(render_release("openmetadata"))
    assert env["RSA_PUBLIC_KEY_FILE_PATH"] == "/jwt/public_key.der"
    assert env["RSA_PRIVATE_KEY_FILE_PATH"] == "/jwt/private_key.der"
    assert env["DB_PARAMS"] == "sslmode=verify-full&sslrootcert=/pg-ca/ca.crt"
    assert env["DB_HOST"] == FAKE_CHART_VALUES["postgres-host"]
    assert env["ELASTICSEARCH_HOST"] == "openmetadata-search"


def test_fernet_key_from_secret() -> None:
    """Every server container reads the Fernet key and the database password from srdp-openmetadata."""
    for container in server_containers(render_release("openmetadata")):
        refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in container["env"] if "valueFrom" in e}
        assert refs["FERNET_KEY"] == {"name": "srdp-openmetadata", "key": "fernet-key"}
        assert refs["DB_USER_PASSWORD"] == {"name": "srdp-openmetadata", "key": "db-password"}


def test_reindex_is_manual_and_forced() -> None:
    [job] = [d for d in render_release("openmetadata") if d["kind"] == "CronJob"]
    assert job["spec"]["suspend"] is True
    [container] = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    words = " ".join([*container.get("command", []), *container.get("args", [])]).split()
    assert "--force" in words


def test_search_service_name() -> None:
    services = {d["metadata"]["name"] for d in render_release("openmetadata-search") if d["kind"] == "Service"}
    assert "openmetadata-search" in services
    assert not any("opensearch-cluster-master" in name for name in services)


def test_search_needs_no_privilege() -> None:
    """No search container is privileged or root, and the index needs no sysctl and has no security plugin."""
    docs = render_release("openmetadata-search")
    for pod in pod_specs(docs):
        for container in [*pod.get("initContainers", []), *pod["containers"]]:
            security = {**pod.get("securityContext", {}), **container.get("securityContext", {})}
            assert not security.get("privileged", False), container["name"]
            assert security.get("runAsUser", 0) != 0, container["name"]
    [config] = [d["data"]["opensearch.yml"] for d in docs if "opensearch.yml" in d.get("data", {})]
    settings = yaml.safe_load(config)
    assert settings["node.store.allow_mmap"] is False
    assert settings["plugins.security.disabled"] is True


def test_releases_wait_in_order() -> None:
    """The server waits for the search index and for SRDP, which creates the database."""
    assert release("openmetadata")["spec"]["dependsOn"] == [
        {"name": "openmetadata-search", "namespace": "srdp"},
        {"name": "srdp", "namespace": "srdp"},
    ]
    for name in RELEASE_FILES:
        found = release(name)
        assert found["metadata"]["namespace"] == "srdp"
        assert found["spec"]["releaseName"] == found["metadata"]["name"] == name
        assert found["spec"]["timeout"] == "15m"
        assert found["spec"]["install"]["remediation"]["retries"] == 3
