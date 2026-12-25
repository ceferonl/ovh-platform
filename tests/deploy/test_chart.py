"""Render the Helm chart with `helm template` and check its contract with the Compose stack."""

import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.chart_schemas import (
    SCHEMA_COPIES,
    SCHEMA_COPIES_DIR,
    external_schemas,
    helm_template,
    offline_chart,
    offline_env,
    unpack_chart,
)
from tests.deploy.hub_env import hub_active
from tests.deploy.test_compose_monitoring import ALLOY_CONFIG, redact_expressions

from srdp.hub.config import HubSettings
from srdp.resources.k8s import BASE_RUN_K8S_CONFIG
from srdp.setup.bootstrap import DATABASE_WAIT_SECONDS, DatabaseTarget
from srdp.setup.garage import GARAGE_WAIT_SECONDS
from srdp.setup.local_secrets import compose_gated_hosts, load_secrets, without_scope

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART_DIR = REPO_ROOT / "deploy" / "kubernetes" / "srdp-chart"
DEFAULT_REGISTRY = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["registry"]

EXTERNAL_POSTGRES_FILES = ("values-prod.example.yaml", "values-external-postgres.example.yaml")
PADC_FILES = ("values.yaml", "values-prod.example.yaml", "values-platform.yaml", "values-hr.yaml", "values-padc.yaml")
PADC_SCALARS = (
    "global.postgresqlHost=pg.example.internal",
    "global.postgresqlPort=25432",
    "zitadel.zitadel.configmapConfig.Database.Postgres.Host=pg.example.internal",
    "zitadel.zitadel.configmapConfig.Database.Postgres.Port=25432",
    "dagster.postgresql.postgresqlHost=pg.example.internal",
    "dagster.postgresql.service.port=25432",
    "ducklakeStorage.s3.endpoint=s3.example.internal",
    "ducklakeStorage.s3.region=gra",
    "ducklakeStorage.s3.bucket=lake-example",
    "global.domain=dev.hhs.example.test",
)
CHART_VALUES_NAME = "srdp-chart-values"
NO_SLASH = "srdp-no-encoded-slash@kubernetescrd"
ICEBERG_FILES = ("values.yaml", "values-platform.yaml", "values-hr.yaml", "values-iceberg.yaml")
ICEBERG_VALUES = (
    "lakekeeper.projectId=405432919381773573",
    "lakekeeper.s3.bucket=lake-example",
    "lakekeeper.s3.prefix=dev",
    "lakekeeper.s3.endpoint=s3.example.test",
    "lakekeeper.s3.region=gra",
)
WORKLOAD_KINDS = frozenset({"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "ReplicaSet"})

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

Manifest = dict[str, Any]


@pytest.fixture(scope="module", autouse=True)
def _chart_dependencies() -> None:
    """Fail rather than skip without the subcharts, so CI cannot pass by testing nothing."""
    if not (CHART_DIR / "charts").is_dir():
        pytest.fail("chart dependencies missing, run `just chart-deps`")


def render(
    *values_files: str,
    set_values: tuple[str, ...] = (),
    set_json: tuple[str, ...] = (),
    extra_args: tuple[str, ...] = (),
    chart: Path = CHART_DIR,
) -> list[Manifest]:
    """Render a chart with the given values files (relative to the chart), --set and --set-json overrides and raw helm args.

    The Dagster schema refers to definitions on the internet, so only schema_error checks schemas, on a chart that uses the copy in the repo.
    """
    args = ["srdp", str(chart), "--namespace", "srdp", "--skip-schema-validation"]
    for values_file in values_files:
        args += ["-f", str(chart / values_file)]
    for set_value in set_values:
        args += ["--set", set_value]
    for json_value in set_json:
        args += ["--set-json", json_value]
    args += extra_args
    return [doc for doc in yaml.safe_load_all(helm_template(*args)) if doc]


def find(manifests: list[Manifest], kind: str, name: str) -> Manifest:
    """Return the single manifest with this kind and name."""
    matches = [m for m in manifests if m["kind"] == kind and m["metadata"]["name"] == name]
    assert len(matches) == 1, f"expected one {kind}/{name}, found {len(matches)}"
    return matches[0]


def workload_pod_specs(manifests: list[Manifest], kinds: frozenset[str] = WORKLOAD_KINDS) -> list[tuple[str, Manifest]]:
    """Return (name, pod spec) for every workload of these kinds."""
    return [
        (
            m["metadata"]["name"],
            (m["spec"]["jobTemplate"]["spec"] if m["kind"] == "CronJob" else m["spec"])["template"]["spec"],
        )
        for m in manifests
        if m["kind"] in kinds
    ]


def pod_specs(manifests: list[Manifest]) -> list[tuple[str, Manifest]]:
    """Return (name, pod spec) for every Deployment and Job."""
    return workload_pod_specs(manifests, frozenset({"Deployment", "Job"}))


def containers(spec: Manifest) -> list[Manifest]:
    """Return the init containers and containers of a pod spec."""
    return spec.get("initContainers", []) + spec.get("containers", [])


@pytest.fixture(scope="module")
def local() -> list[Manifest]:
    """Render the chart the way `just local-deploy` does."""
    return render("values.yaml", "values-local.yaml")


@pytest.fixture(scope="module")
def local_monitoring() -> list[Manifest]:
    """Render the chart the way `just local-deploy` does, with the monitoring component on."""
    values_files, set_values = RENDERS["local-monitoring"]
    return render(*values_files, set_values=set_values)


@pytest.fixture(scope="module")
def iceberg_garage() -> list[Manifest]:
    """Render the chart on Iceberg with the bundled Garage, so that setup gets every key."""
    garage = ("garage.enabled=true", "ducklakeStorage.s3.bucket=ducklake")
    return render(*ICEBERG_FILES, set_values=(*ICEBERG_VALUES, *garage))


def test_streamlit_runs_behind_the_login(local: list[Manifest]) -> None:
    deployment = find(local, "Deployment", "streamlit")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["image"].endswith("/streamlit:dev")
    assert find(local, "Service", "streamlit")["spec"]["ports"][0]["targetPort"] == 8000

    ingress = find(local, "Ingress", "streamlit-ingress")
    assert ingress["spec"]["rules"][0]["host"] == "streamlit.srdp.localhost"
    assert "oauth-auth" in ingress["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"]
    auth_hosts = [r["host"] for r in find(local, "Ingress", "auth-routes-ingress")["spec"]["rules"]]
    assert "streamlit.srdp.localhost" in auth_hosts


def test_setup_job_gets_the_same_setup_as_srdp_toml(local: list[Manifest]) -> None:
    """The chart keeps its own copy of [setup], compared as the models srdp-setup loads, so defaults count too."""
    rendered = tomllib.loads(find(local, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])["setup"]
    repo = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["setup"]
    assert rendered["manage_databases"] == repo["manage_databases"]
    targets = [DatabaseTarget(**d) for d in rendered["databases"]]
    assert targets == [DatabaseTarget(**d) for d in repo["databases"]]
    assert {d.name for d in targets if d.enabled} == {"zitadel", "dagster", "marquez", "ducklake", "ods"}


def test_setup_can_be_told_not_to_manage_databases() -> None:
    manifests = render("values.yaml", "values-local.yaml", set_values=("setup.manageDatabases=false",))
    toml = tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert toml["setup"]["manage_databases"] is False


def test_dagster_code_location_uses_the_compose_module_path(local: list[Manifest]) -> None:
    deployment = find(local, "Deployment", "srdp-dagster-user-deployments-cbs-example")
    args = deployment["spec"]["template"]["spec"]["containers"][0]["args"]
    assert args[args.index("-m") + 1] == "etl.definitions"


def test_compose_and_chart_queue_runs_the_same_way(local: list[Manifest]) -> None:
    """At most 3 runs at once, one of them a backfill, on both deployment targets."""
    instance = yaml.safe_load(find(local, "ConfigMap", "srdp-dagster-instance")["data"]["dagster.yaml"])
    compose = yaml.safe_load((REPO_ROOT / "config" / "dagster" / "dagster.yaml").read_text())
    backfills = [{"key": "workload_kind", "value": "backfill", "limit": 1}]
    for coordinator in (instance["run_coordinator"], compose["run_coordinator"]):
        assert coordinator["class"] == "QueuedRunCoordinator"
        assert coordinator["config"]["max_concurrent_runs"] == 3
        assert coordinator["config"]["tag_concurrency_limits"] == backfills


@pytest.mark.parametrize(
    "name",
    ["srdp-dagster-user-deployments-cbs-example", "api", "duckdb-ui", "marimo", "streamlit"],
)
def test_ducklake_readers_and_writers_share_one_data_volume(local: list[Manifest], name: str) -> None:
    spec = find(local, "Deployment", name)["spec"]["template"]["spec"]
    claims = [v["persistentVolumeClaim"]["claimName"] for v in spec.get("volumes", []) if "persistentVolumeClaim" in v]
    assert claims == ["ducklake-data"]
    container = spec["containers"][0]
    env = {e["name"]: e.get("value") for e in container.get("env", [])}
    mount_paths = [m["mountPath"] for m in container.get("volumeMounts", [])]
    assert env["DUCKLAKE_DATA_PATH"] in mount_paths


GENERATED = {(s.secret, s.key) for s in without_scope(load_secrets())}


@pytest.mark.parametrize(
    "values_files",
    [("values.yaml",), ("values.yaml", "values-local.yaml"), ("values.yaml", *EXTERNAL_POSTGRES_FILES)],
)
def test_chart_renders_no_platform_secret(values_files: tuple[str, ...]) -> None:
    """The Secrets come from outside the chart, so a render holds none of them."""
    manifests = render(*values_files)
    names = {m["metadata"]["name"] for m in manifests if m["kind"] == "Secret"}
    assert not names & {name for name, _ in GENERATED}


def _secret_refs(node: object) -> set[tuple[str, str]]:
    if isinstance(node, dict):
        refs = {(node["secretKeyRef"]["name"], node["secretKeyRef"]["key"])} if "secretKeyRef" in node else set()
        return refs.union(*(_secret_refs(v) for v in node.values()))
    if isinstance(node, list):
        return set().union(*(_secret_refs(v) for v in node))
    return set()


def test_kind_generates_every_secret_it_reads(
    local: list[Manifest],
    local_s3: list[Manifest],
    local_monitoring: list[Manifest],
    iceberg_garage: list[Manifest],
) -> None:
    """Every srdp-* Secret key a pod reads is one that `just local-secrets` generates, also on Iceberg."""
    manifests = local + local_s3 + local_monitoring + iceberg_garage
    refs = {ref for ref in _secret_refs(manifests) if ref[0].startswith("srdp-")}
    assert refs <= GENERATED, refs - GENERATED


def _kind_credential_vars(node: object) -> dict[str, set[tuple[str, str]]]:
    """Map every container variable that reads a Secret key to the keys it reads, anywhere in the manifests."""
    found: dict[str, set[tuple[str, str]]] = {}
    if isinstance(node, list):
        for item in node:
            for var, refs in _kind_credential_vars(item).items():
                found.setdefault(var, set()).update(refs)
    elif isinstance(node, dict):
        if "secretKeyRef" in (node.get("valueFrom") or {}):
            ref = node["valueFrom"]["secretKeyRef"]
            found[node["name"]] = {(ref["name"], ref["key"])}
        for var, refs in _kind_credential_vars(list(node.values())).items():
            found.setdefault(var, set()).update(refs)
    return found


# Compose services that the bundled renders do not run, with the reason at COMPOSE_ONLY_IMAGES.
COMPOSE_ONLY_SERVICES = {"node-exporter", "postgres-exporter", "socket-proxy"}


def test_compose_and_kind_feed_vars_alike(
    local: list[Manifest],
    local_s3: list[Manifest],
    local_monitoring: list[Manifest],
    iceberg_garage: list[Manifest],
) -> None:
    """Each Compose container variable with a credential reads the same Secret key in the chart."""
    by_env = {s.env: (s.secret, s.key) for s in load_secrets()}
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    compose_vars: dict[str, set[tuple[str, str]]] = {}
    for service in (s for name, s in compose.items() if name not in COMPOSE_ONLY_SERVICES):
        env = service.get("environment") or {}
        pairs = env.items() if isinstance(env, dict) else (item.split("=", 1) for item in env)
        for var, value in pairs:
            # ${NAME:+text} gives the text, never the credential.
            for name in re.findall(r"\$\{(\w+)\b(?!:\+)", str(value)):
                if name in by_env:
                    compose_vars.setdefault(var, set()).add(by_env[name])
    kind_vars = _kind_credential_vars(local + local_s3 + local_monitoring + iceberg_garage)

    assert compose_vars, "no Compose variable reads a credential"
    assert {var: kind_vars.get(var) for var in compose_vars} == compose_vars


def test_every_password_env_var_comes_from_a_secret(local: list[Manifest]) -> None:
    for name, spec in pod_specs(local):
        for container in containers(spec):
            for env in container.get("env", []):
                if "PASSWORD" in env["name"] or "SECRET" in env["name"]:
                    assert "secretKeyRef" in env.get("valueFrom", {}), f"{name}/{container['name']}: {env['name']}"


def test_setup_job_and_marquez_read_the_same_marquez_password(local: list[Manifest]) -> None:
    def ref(spec: Manifest, var: str) -> Manifest:
        env = {e["name"]: e for c in spec["containers"] for e in c.get("env", [])}
        return env[var]["valueFrom"]["secretKeyRef"]

    setup = find(local, "Job", "srdp-setup")["spec"]["template"]["spec"]
    marquez = find(local, "Deployment", "marquez")["spec"]["template"]["spec"]
    assert ref(setup, "SETUP_PASSWORDS__MARQUEZ") == ref(marquez, "MARQUEZ_DB_PASSWORD")


CATALOG_APPS = ("api", "duckdb-ui", "marimo", "streamlit")
CODE_LOCATION = "srdp-dagster-user-deployments-cbs-example"


@pytest.mark.parametrize("app", CATALOG_APPS)
def test_apps_open_the_catalog_with_the_reader_role(local: list[Manifest], app: str) -> None:
    """A SQL console must not hold the writer role, so each app reads the catalog as the read-only role."""
    env = pod_env(local, "Deployment", app)
    assert env["DUCKLAKE_PG_USER"]["value"] == "ducklake_reader"
    assert secret_ref(env, "DUCKLAKE_PG_PASSWORD") == ("srdp-ducklake-pg-reader", "password")
    assert env["DUCKLAKE_READ_ONLY"]["value"] == "true"


def test_api_reads_read_write_dagster(local: list[Manifest]) -> None:
    """The local render keeps the read-write Dagster webserver for the API."""
    env = pod_env(local, "Deployment", "api")
    assert env["DAGSTER_GRAPHQL_URL"]["value"] == "http://srdp-dagster-webserver.srdp.svc.cluster.local:80/graphql"


def test_api_gets_the_domain() -> None:
    """The API gets the domain of its own environment, for the example on its token page."""
    manifests = render("values.yaml", "values-local.yaml", set_values=("global.domain=dev.example.test",))
    assert pod_env(manifests, "Deployment", "api")["SRDP_DOMAIN"]["value"] == "dev.example.test"


def test_padc_api_reads_read_only_dagster() -> None:
    """The pad C layer points the API at the read-only webserver."""
    manifests = render(*PADC_FILES, set_values=PADC_SCALARS)
    env = pod_env(manifests, "Deployment", "api")
    assert (
        env["DAGSTER_GRAPHQL_URL"]["value"]
        == "http://srdp-dagster-webserver-read-only.srdp.svc.cluster.local:80/graphql"
    )


def test_setup_job_gets_the_ods_passwords(local: list[Manifest]) -> None:
    """The setup Job reads the ODS role passwords from their own Secrets."""
    env = pod_env(local, "Job", "srdp-setup")
    assert secret_ref(env, "SETUP_PASSWORDS__ODS_WRITER") == ("srdp-ods-pg-writer", "password")
    assert secret_ref(env, "SETUP_PASSWORDS__ODS_READER") == ("srdp-ods-pg-reader", "password")


def test_dagster_uses_the_writer_role(local: list[Manifest]) -> None:
    """Only the Dagster code location writes the catalog, so it alone gets the writer Secret."""
    env = pod_env(local, "Deployment", CODE_LOCATION)
    assert env["DUCKLAKE_PG_USER"]["value"] == "ducklake_writer"
    assert secret_ref(env, "DUCKLAKE_PG_PASSWORD") == ("srdp-ducklake-pg-writer", "password")


def test_no_app_gets_writer_or_superuser(local: list[Manifest]) -> None:
    """The apps read neither the writer Secret nor the Postgres superuser Secret."""
    for app in CATALOG_APPS:
        spec = find(local, "Deployment", app)["spec"]["template"]["spec"]
        names = {
            e["valueFrom"]["secretKeyRef"]["name"]
            for c in containers(spec)
            for e in c.get("env", [])
            if "secretKeyRef" in e.get("valueFrom", {})
        }
        assert not names & {"srdp-ducklake-pg-writer", "srdp-postgres"}, app


@pytest.mark.parametrize(
    "values_files",
    [("values-local.yaml",), ("values-prod.example.yaml",), EXTERNAL_POSTGRES_FILES],
    ids=["local", "prod-example", "external-postgres"],
)
def test_only_setup_gets_the_superuser(values_files: tuple[str, ...]) -> None:
    """In kind, the prod example and the external overlay, no Deployment or Job but srdp-setup reads srdp-postgres."""
    manifests = render("values.yaml", *values_files)
    users = {name for name, spec in pod_specs(manifests) if "srdp-postgres" in json.dumps(spec)}
    assert users == {"srdp-setup"}


def test_setup_job_sets_the_consumer_passwords(local: list[Manifest]) -> None:
    """Setup resets each role to the password in the Secret that its consumer reads, as it does for Marquez."""
    setup = pod_env(local, "Job", "srdp-setup")
    code_location = pod_env(local, "Deployment", CODE_LOCATION)
    marimo = pod_env(local, "Deployment", "marimo")
    assert secret_ref(setup, "SETUP_PASSWORDS__DUCKLAKE_WRITER") == secret_ref(code_location, "DUCKLAKE_PG_PASSWORD")
    assert secret_ref(setup, "SETUP_PASSWORDS__DUCKLAKE_READER") == secret_ref(marimo, "DUCKLAKE_PG_PASSWORD")


def test_setup_job_uses_the_apps_data_path(local: list[Manifest]) -> None:
    """The catalog keeps its data path, so setup gets the storage settings and the path of the consumers."""
    job = find(local, "Job", "srdp-setup")["spec"]["template"]["spec"]
    [container] = job["containers"]
    assert {"configMapRef": {"name": "srdp-ducklake-storage"}} in container["envFrom"]
    app_env = pod_env(local, "Deployment", "marimo")
    setup_env = pod_env(local, "Job", "srdp-setup")
    assert setup_env["DUCKLAKE_DATA_PATH"]["value"] == app_env["DUCKLAKE_DATA_PATH"]["value"]


def test_apps_wait_for_the_catalog_tables(local: list[Manifest]) -> None:
    """A read-only role cannot create the catalog, so an app waits until setup has, as the reader."""
    spec = find(local, "Deployment", "marimo")["spec"]["template"]["spec"]
    [wait] = [c for c in spec["initContainers"] if c["name"] == "wait-for-ducklake-db"]
    assert "ducklake_metadata" in wait["command"][-1]
    env = {e["name"]: e for e in wait["env"]}
    assert env["PGUSER"]["value"] == "ducklake_reader"
    assert secret_ref(env, "PGPASSWORD") == ("srdp-ducklake-pg-reader", "password")


PROJECT_IMAGES = {"marimo", "cbs-example", "srdp-api", "streamlit"}


def image_name(image: str) -> str:
    """Return the repository name of an image, without registry, tag or digest."""
    return image.rsplit("/", 1)[-1].split("@", maxsplit=1)[0].split(":", maxsplit=1)[0]


def project_images(manifests: list[Manifest]) -> list[str]:
    """Return every image of the example project in the manifests."""
    return [
        c["image"]
        for _, spec in pod_specs(manifests)
        for c in containers(spec)
        if image_name(c["image"]) in PROJECT_IMAGES
    ]


def just_evaluate(variable: str, *overrides: str) -> list[str]:
    """Return a Justfile `--set`/`--set-string` args variable as `--set` values, with `--set` overrides."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [just, *overrides, "--evaluate", variable], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    args = shlex.split(result.stdout)
    assert set(args[::2]) <= {"--set", "--set-string"}, args
    return args[1::2]


def test_the_justfile_registry_moves_every_srdp_image() -> None:
    registry = "registry.example.com/acme"
    manifests = render(
        "values.yaml",
        "values-local.yaml",
        # The Dagster code location image is a subchart value the chart cannot
        # template, so registry_args also sets its repository.
        set_values=(
            *just_evaluate("registry_args", "--set", "registry", registry),
            "global.imagePullSecrets[0].name=registry-key",
        ),
    )
    images = project_images(manifests)
    assert {image_name(image) for image in images} == PROJECT_IMAGES
    assert all(image.startswith(f"{registry}/") for image in images), images
    # The platform images SRDP publishes stay on their own registry.
    platform = {i for i in manifest_images(manifests) if i.startswith(f"{PLATFORM_REGISTRY}/")}
    assert {i.rsplit("/", 1)[1].split(":")[0] for i in platform} >= {
        "duckdb-ui",
        "dagster-webserver",
    }
    for name in ("marimo", "api", "streamlit", "srdp-setup"):
        spec = next(s for n, s in pod_specs(manifests) if n == name)
        assert spec["imagePullSecrets"] == [{"name": "registry-key"}]


@pytest.mark.parametrize("values_file", ["values.yaml", "values-local.yaml", "values-prod.example.yaml"])
def test_chart_registry_defaults_match_srdp_toml(values_file: str) -> None:
    """Rendering without the Justfile must not land on a registry other than srdp.toml's."""
    registry = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["registry"]
    # The Justfile puts it inside single-quoted shell args and Helm --set values,
    # so a quote, comma or space would break or split them.
    assert re.fullmatch(r"[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)*", registry), registry
    values = yaml.safe_load((CHART_DIR / values_file).read_text())
    if "srdpRegistry" in values.get("global", {}):
        assert values["global"]["srdpRegistry"] == registry
    deployments = values["dagster"]["dagster-user-deployments"]["deployments"]
    assert [d["image"]["repository"] for d in deployments] == [f"{registry}/cbs-example"]


def test_default_registry_images_are_published() -> None:
    """With the default registry, a release publishes every image the chart pulls from it."""
    jobs = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "images.yml").read_text())["jobs"]
    published = {entry["name"] for entry in jobs["build"]["strategy"]["matrix"]["include"]}
    images = manifest_images(render("values.yaml", "values-prod.example.yaml"))
    pulled = {image_name(i) for i in images if i.startswith((f"{DEFAULT_REGISTRY}/", f"{PLATFORM_REGISTRY}/"))}
    assert pulled
    assert pulled <= published, pulled - published


def just_args(variable: str, *overrides: str) -> tuple[str, ...]:
    """Return a Justfile helm args variable as raw argv, with `--set` overrides."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [just, *overrides, "--evaluate", variable], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return tuple(shlex.split(result.stdout))


def test_the_justfile_domain_moves_every_hostname() -> None:
    """Zitadel and OAuth2-Proxy are subcharts that cannot template global.domain, so local_domain_args sets them."""
    domain = "example.test"
    manifests = render(
        "values.yaml",
        "values-local.yaml",
        extra_args=just_args("local_domain_args", "--set", "domain", domain),
    )
    assert "srdp.localhost" not in yaml.safe_dump_all(manifests)
    hosts = [r["host"] for r in find(manifests, "Ingress", "auth-routes-ingress")["spec"]["rules"]]
    assert hosts
    assert all(host == domain or host.endswith(f".{domain}") for host in hosts), hosts


def test_chart_domain_defaults_match_srdp_toml() -> None:
    """Rendering without the Justfile must land on srdp.toml's domain, so the Justfile args change nothing."""
    domain = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["domain"]
    # The Justfile puts it inside single-quoted shell args, Helm --set values
    # and a JSON string, so anything beyond a plain hostname would break them.
    assert re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", domain), domain
    assert render("values.yaml", "values-local.yaml") == render(
        "values.yaml", "values-local.yaml", extra_args=just_args("local_domain_args")
    )


def test_setup_job_outlives_its_success(local: list[Manifest]) -> None:
    """Its logs are the evidence the troubleshooting docs point to, so only the next hook run replaces it."""
    job = find(local, "Job", "srdp-setup")
    assert job["metadata"]["annotations"]["helm.sh/hook-delete-policy"] == "before-hook-creation"


@pytest.mark.parametrize(
    ("variable", "setup_jobs"),
    [("prod_traefik_only_args", []), ("prod_auth_only_args", ["srdp-setup"])],
)
def test_only_the_traefik_stage_leaves_the_setup_job_off(variable: str, setup_jobs: list[str]) -> None:
    """Zitadel logs in as a role the Job creates, so the auth stage needs it. The traefik stage has no Postgres."""
    manifests = render("values-prod.example.yaml", set_values=tuple(just_evaluate(variable)))
    assert [
        m["metadata"]["name"] for m in manifests if m["kind"] == "Job" and m["metadata"]["name"] == "srdp-setup"
    ] == setup_jobs


@pytest.mark.parametrize(
    ("variable", "expected"),
    [
        ("prod_traefik_only_args", {"srdp-traefik"}),
        ("prod_auth_only_args", {"srdp-traefik", "hub", "srdp-zitadel", "srdp-zitadel-login", "srdp-oauth2-proxy"}),
    ],
)
def test_staged_prod_recipes_deploy_only_what_their_name_says(variable: str, expected: set[str]) -> None:
    manifests = render("values-prod.example.yaml", set_values=tuple(just_evaluate(variable)))
    assert {m["metadata"]["name"] for m in manifests if m["kind"] == "Deployment"} == expected


def test_writers_and_readers_mount_ducklake_data_at_the_same_path(local: list[Manifest]) -> None:
    names = ["srdp-dagster-user-deployments-cbs-example", "api", "duckdb-ui", "marimo", "streamlit"]
    paths = set()
    for name in names:
        container = find(local, "Deployment", name)["spec"]["template"]["spec"]["containers"][0]
        paths |= {e["value"] for e in container["env"] if e["name"] == "DUCKLAKE_DATA_PATH"}
    assert len(paths) == 1, paths


# DuckLake on S3 (values-local-s3.yaml). The apps must only ever see the read-only key.
DUCKLAKE_WRITER = "srdp-dagster-user-deployments-cbs-example"
DUCKLAKE_READERS = ["api", "duckdb-ui", "marimo", "streamlit"]
READER_KEY = "srdp-ducklake-s3-reader"
WRITER_KEY = "srdp-ducklake-s3-writer"


@pytest.fixture(scope="module")
def local_s3() -> list[Manifest]:
    """Render the chart the way `just local-deploy -f srdp-chart/values-local-s3.yaml` does."""
    return render("values.yaml", "values-local.yaml", "values-local-s3.yaml")


def s3_key_refs(env: list[Manifest]) -> list[Manifest]:
    """Return the secretKeyRef of every DUCKLAKE_S3_* variable in an env list."""
    return [e["valueFrom"]["secretKeyRef"] for e in env if e["name"].startswith("DUCKLAKE_S3_") and "valueFrom" in e]


def run_pod_env(manifests: list[Manifest]) -> list[Manifest]:
    """Return the env the Dagster code location hands to every run pod it launches."""
    container = find(manifests, "Deployment", DUCKLAKE_WRITER)["spec"]["template"]["spec"]["containers"][0]
    context = next(e["value"] for e in container["env"] if e["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT")
    return yaml.safe_load(context)["k8s"]["env"]


@pytest.mark.parametrize("name", DUCKLAKE_READERS)
def test_s3_apps_get_only_the_read_only_key(local_s3: list[Manifest], name: str) -> None:
    spec = find(local_s3, "Deployment", name)["spec"]["template"]["spec"]
    refs = [ref for c in containers(spec) for ref in s3_key_refs(c.get("env", []))]
    assert {ref["name"] for ref in refs} == {READER_KEY}
    assert WRITER_KEY not in yaml.safe_dump(spec)


def test_s3_dagster_and_its_run_pods_get_only_the_writer_key(local_s3: list[Manifest]) -> None:
    spec = find(local_s3, "Deployment", DUCKLAKE_WRITER)["spec"]["template"]["spec"]
    refs = s3_key_refs(spec["containers"][0]["env"])
    assert {ref["name"] for ref in refs} == {WRITER_KEY}
    assert {ref["name"] for ref in s3_key_refs(run_pod_env(local_s3))} == {WRITER_KEY}
    assert READER_KEY not in yaml.safe_dump(spec)


@pytest.mark.parametrize("name", [DUCKLAKE_WRITER, *DUCKLAKE_READERS])
def test_every_ducklake_consumer_reads_one_storage_config(local_s3: list[Manifest], name: str) -> None:
    container = find(local_s3, "Deployment", name)["spec"]["template"]["spec"]["containers"][0]
    assert {"configMapRef": {"name": "srdp-ducklake-storage"}} in container["envFrom"]
    storage = find(local_s3, "ConfigMap", "srdp-ducklake-storage")["data"]
    assert storage["DUCKLAKE_STORAGE_BACKEND"] == "s3"
    assert storage["DUCKLAKE_S3_ENDPOINT"] == "garage:3900"


def test_local_storage_stays_the_default_and_needs_no_s3_key(local: list[Manifest]) -> None:
    assert find(local, "ConfigMap", "srdp-ducklake-storage")["data"]["DUCKLAKE_STORAGE_BACKEND"] == "local"
    for name in [DUCKLAKE_WRITER, *DUCKLAKE_READERS]:
        container = find(local, "Deployment", name)["spec"]["template"]["spec"]["containers"][0]
        assert all(ref["optional"] is True for ref in s3_key_refs(container["env"])), name
    assert all(ref["optional"] is True for ref in s3_key_refs(run_pod_env(local)))
    assert not [m for m in local if m["kind"] in {"Deployment", "StatefulSet"} and m["metadata"]["name"] == "garage"]


def setup_toml(manifests: list[Manifest]) -> dict[str, Any]:
    """Return the [setup] table the srdp-setup Job reads."""
    return tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])["setup"]


def test_s3_setup_job_gives_garage_exactly_the_keys_the_consumers_get(local_s3: list[Manifest]) -> None:
    assert not [m for m in local_s3 if m["kind"] == "Job" and m["metadata"]["name"] == "garage-setup"]
    env = find(local_s3, "Job", "srdp-setup")["spec"]["template"]["spec"]["containers"][0]["env"]
    refs = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in env if "valueFrom" in e}
    assert refs["SETUP_GARAGE__ADMIN_TOKEN"] == {"name": "srdp-garage", "key": "admin-token"}
    assert refs["SETUP_GARAGE__WRITER_KEY_ID"] == {"name": WRITER_KEY, "key": "key-id"}
    assert refs["SETUP_GARAGE__WRITER_SECRET"] == {"name": WRITER_KEY, "key": "secret"}
    assert refs["SETUP_GARAGE__READER_KEY_ID"] == {"name": READER_KEY, "key": "key-id"}
    assert refs["SETUP_GARAGE__READER_SECRET"] == {"name": READER_KEY, "key": "secret"}
    assert not [e["name"] for e in env if e["name"].startswith("GARAGE_")]


def test_s3_setup_job_runs_the_garage_step_on_the_consumers_bucket(local_s3: list[Manifest]) -> None:
    garage = setup_toml(local_s3)["garage"]
    storage = find(local_s3, "ConfigMap", "srdp-ducklake-storage")["data"]
    assert garage == {"enabled": True, "admin_url": "http://garage:3903", "bucket": storage["DUCKLAKE_S3_BUCKET"]}
    admin_port = next(p["port"] for p in find(local_s3, "Service", "garage")["spec"]["ports"] if p["name"] == "admin")
    assert garage["admin_url"].endswith(f":{admin_port}")


def test_setup_job_skips_the_garage_step_without_garage(local: list[Manifest]) -> None:
    assert setup_toml(local)["garage"] == {"enabled": False}
    env = find(local, "Job", "srdp-setup")["spec"]["template"]["spec"]["containers"][0]["env"]
    assert not [e["name"] for e in env if e["name"].startswith(("GARAGE_", "SETUP_GARAGE__"))]


def bucket_wait(spec: Manifest) -> Manifest:
    """Return the wait-for-ducklake-bucket init container of a pod spec."""
    [container] = [c for c in spec.get("initContainers", []) if c["name"] == "wait-for-ducklake-bucket"]
    return container


@pytest.mark.parametrize(("name", "key"), [(DUCKLAKE_WRITER, WRITER_KEY)] + [(n, READER_KEY) for n in DUCKLAKE_READERS])
def test_s3_every_consumer_waits_for_the_bucket_with_its_own_key(local_s3: list[Manifest], name: str, key: str) -> None:
    wait = bucket_wait(find(local_s3, "Deployment", name)["spec"]["template"]["spec"])
    assert {"configMapRef": {"name": "srdp-ducklake-storage"}} in wait["envFrom"]
    assert {ref["name"] for ref in s3_key_refs(wait["env"])} == {key}


def test_s3_dagster_run_pods_wait_for_the_bucket_too(local_s3: list[Manifest]) -> None:
    container = find(local_s3, "Deployment", DUCKLAKE_WRITER)["spec"]["template"]["spec"]["containers"][0]
    context = next(e["value"] for e in container["env"] if e["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT")
    init = yaml.safe_load(context)["k8s"]["run_k8s_config"]["pod_spec_config"]["init_containers"]
    [wait] = [c for c in init if c["name"] == "wait-for-ducklake-bucket"]
    assert {ref["name"] for ref in s3_key_refs(wait["env"])} == {WRITER_KEY}


def test_s3_every_wait_container_runs_hardened(local_s3: list[Manifest]) -> None:
    # Only the chart's own waits, subcharts such as Zitadel bring their own.
    own = re.compile(r"wait-for-[a-z0-9-]+-(db|bucket)")
    waits = [
        (name, c)
        for name, spec in pod_specs(local_s3)
        for c in spec.get("initContainers", [])
        if own.fullmatch(c["name"])
    ]
    assert {c["name"] for _, c in waits} >= {"wait-for-ducklake-db", "wait-for-ducklake-bucket"}
    for name, c in waits:
        context = c.get("securityContext", {})
        assert context.get("runAsNonRoot") is True, f"{name}/{c['name']}"
        assert context.get("readOnlyRootFilesystem") is True, f"{name}/{c['name']}"
        assert context.get("allowPrivilegeEscalation") is False, f"{name}/{c['name']}"
        assert context.get("capabilities") == {"drop": ["ALL"]}, f"{name}/{c['name']}"


def test_setup_job_deadline_covers_the_database_and_garage_waits(local_s3: list[Manifest]) -> None:
    # A deadline kill fails `helm install`, so the Job must outlast both waits.
    deadline = find(local_s3, "Job", "srdp-setup")["spec"]["activeDeadlineSeconds"]
    assert deadline >= DATABASE_WAIT_SECONDS + GARAGE_WAIT_SECONDS


STUB_CURL = """#!/bin/sh
# Records its arguments and answers like curl -w '%{http_code}' on a 200.
printf '%s\\n' "$@" > "$CURL_ARGS"
cat > /dev/null
printf 200
"""


def run_bucket_wait(tmp_path: Path, wait: Manifest, env: dict[str, str]) -> list[str] | None:
    """Run a bucket wait container's script with a stub curl, and return curl's arguments."""
    stub = tmp_path / "curl"
    stub.write_text(STUB_CURL)
    stub.chmod(0o755)
    args_file = tmp_path / "curl-args"
    # Fixed argv, no shell string of our own: the script under test is the rendered one.
    result = subprocess.run(  # noqa: S603
        wait["command"],
        env={**env, "PATH": f"{tmp_path}:/usr/bin:/bin", "CURL_ARGS": str(args_file)},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return args_file.read_text().splitlines() if args_file.exists() else None


S3_ENV = {
    "DUCKLAKE_STORAGE_BACKEND": "s3",
    "DUCKLAKE_S3_REGION": "nl-ams",
    "DUCKLAKE_S3_KEY_ID": "key-id",
    "DUCKLAKE_S3_SECRET": "key-secret",
}


@pytest.mark.parametrize(
    ("storage", "url"),
    [
        (
            {
                "DUCKLAKE_S3_URL_STYLE": "path",
                "DUCKLAKE_S3_ENDPOINT": "garage:3900",
                "DUCKLAKE_S3_USE_SSL": "false",
                "DUCKLAKE_S3_BUCKET": "ducklake",
                "DUCKLAKE_S3_PREFIX": "kind",
            },
            "http://garage:3900/ducklake?list-type=2&max-keys=1&prefix=kind%2F",
        ),
        (
            {
                "DUCKLAKE_S3_URL_STYLE": "vhost",
                "DUCKLAKE_S3_ENDPOINT": "s3.nl-ams.scw.cloud",
                "DUCKLAKE_S3_USE_SSL": "true",
                "DUCKLAKE_S3_BUCKET": "lake",
                "DUCKLAKE_S3_PREFIX": "/dev/team/",
            },
            "https://lake.s3.nl-ams.scw.cloud/?list-type=2&max-keys=1&prefix=dev%2Fteam%2F",
        ),
        (
            {
                "DUCKLAKE_S3_URL_STYLE": "path",
                "DUCKLAKE_S3_ENDPOINT": "s3.example.test",
                "DUCKLAKE_S3_USE_SSL": "true",
                "DUCKLAKE_S3_BUCKET": "lake",
                "DUCKLAKE_S3_PREFIX": "",
            },
            "https://s3.example.test/lake?list-type=2&max-keys=1&prefix=",
        ),
    ],
    ids=["path-style", "vhost-style", "no-prefix"],
)
def test_bucket_wait_lists_the_lake_prefix_the_way_duckdb_addresses_it(
    tmp_path: Path, local_s3: list[Manifest], storage: dict[str, str], url: str
) -> None:
    # DuckDB lists s3://<bucket>/<prefix>/, so the wait asks for exactly that,
    # in the configured URL style. A HEAD on the bucket needs more rights.
    wait = bucket_wait(find(local_s3, "Deployment", "api")["spec"]["template"]["spec"])

    args = run_bucket_wait(tmp_path, wait, {**S3_ENV, **storage})

    assert args is not None
    assert args[-1] == url
    assert "-I" not in args
    assert "--aws-sigv4" in args
    assert args[args.index("--aws-sigv4") + 1] == "aws:amz:nl-ams:s3"
    assert float(args[args.index("--connect-timeout") + 1]) > 0
    assert float(args[args.index("--max-time") + 1]) > 0


def test_bucket_wait_skips_s3_with_local_storage(tmp_path: Path, local_s3: list[Manifest]) -> None:
    wait = bucket_wait(find(local_s3, "Deployment", "api")["spec"]["template"]["spec"])

    assert run_bucket_wait(tmp_path, wait, {"DUCKLAKE_STORAGE_BACKEND": "local"}) is None


def test_every_copy_of_the_bucket_wait_runs_the_same_script(local: list[Manifest], local_s3: list[Manifest]) -> None:
    # Helm cannot share a template with the Dagster subchart's values, so
    # values.yaml, values-local.yaml, values-prod.example.yaml and
    # values-external-postgres.example.yaml each carry
    # a copy of srdp.waitForDucklakeBucket.
    helper = bucket_wait(find(local_s3, "Deployment", "api")["spec"]["template"]["spec"])
    copies = {
        values_file: bucket_wait(find(manifests, "Deployment", DUCKLAKE_WRITER)["spec"]["template"]["spec"])
        for values_file, manifests in [
            ("values.yaml", render("values.yaml")),
            ("values-local.yaml", local),
            ("values-prod.example.yaml", render("values.yaml", "values-prod.example.yaml")),
            ("values-external-postgres.example.yaml", render("values.yaml", *EXTERNAL_POSTGRES_FILES)),
        ]
    }
    for values_file, copy in copies.items():
        assert copy["command"] == helper["command"], values_file
        assert copy["image"] == helper["image"], values_file
        assert copy["securityContext"] == helper["securityContext"], values_file
        assert copy["resources"] == helper["resources"], values_file


def render_error(*values_files: str, set_values: tuple[str, ...] = ()) -> str:
    """Render the chart, expect it to fail, and return Helm's error output."""
    with pytest.raises(subprocess.CalledProcessError) as exc:
        render(*values_files, set_values=set_values)
    return exc.value.stderr


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("prefix", "dev team"),
        ("prefix", "dev?x=1"),
        ("bucket", "Lake_1"),
        ("bucket", "lake/other"),
    ],
)
def test_s3_bucket_and_prefix_must_need_no_url_encoding(setting: str, value: str) -> None:
    # The bucket wait puts both into its request URL as they are.
    error = render_error(
        "values.yaml",
        "values-local.yaml",
        "values-local-s3.yaml",
        set_values=(f"ducklakeStorage.s3.{setting}={value}",),
    )
    assert f"ducklakeStorage.s3.{setting}" in error


def run_pod_k8s_config(manifests: list[Manifest]) -> Manifest:
    """Return the k8s config the Dagster code location hands to every run pod it launches."""
    container = find(manifests, "Deployment", DUCKLAKE_WRITER)["spec"]["template"]["spec"]["containers"][0]
    context = next(e["value"] for e in container["env"] if e["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT")
    return yaml.safe_load(context)["k8s"]


def claims(volumes: list[Manifest] | None) -> set[str]:
    """Return the PersistentVolumeClaim names a list of pod volumes refers to (None renders as no volumes)."""
    return {v["persistentVolumeClaim"]["claimName"] for v in volumes or [] if "persistentVolumeClaim" in v}


def referenced_claims(manifests: list[Manifest]) -> set[str]:
    """Return every claim a Deployment, StatefulSet, Job or Dagster run pod mounts."""
    found = set()
    for m in manifests:
        if m["kind"] in {"Deployment", "StatefulSet", "Job"}:
            found |= claims(m["spec"]["template"]["spec"].get("volumes"))
    return found | claims(run_pod_k8s_config(manifests).get("volumes"))


@pytest.fixture(scope="module")
def prod_example() -> list[Manifest]:
    """Render the chart with the production example values."""
    return render("values.yaml", "values-prod.example.yaml")


@pytest.mark.parametrize("name", DUCKLAKE_READERS)
def test_s3_apps_mount_no_ducklake_volume(local_s3: list[Manifest], name: str) -> None:
    spec = find(local_s3, "Deployment", name)["spec"]["template"]["spec"]
    assert "ducklake-data" not in claims(spec.get("volumes"))
    assert not [m for m in spec["containers"][0].get("volumeMounts", []) if m["name"] == "ducklake-data"]


def test_prod_example_keeps_ducklake_on_s3_without_the_data_volume(prod_example: list[Manifest]) -> None:
    # A ReadWriteOnce volume would pin every DuckLake pod to one node.
    assert find(prod_example, "ConfigMap", "srdp-ducklake-storage")["data"]["DUCKLAKE_STORAGE_BACKEND"] == "s3"
    assert not [
        m for m in prod_example if m["kind"] == "PersistentVolumeClaim" and m["metadata"]["name"] == "ducklake-data"
    ]
    assert "ducklake-data" not in referenced_claims(prod_example)


def test_local_storage_needs_the_ducklake_volume() -> None:
    error = render_error("values.yaml", "values-local.yaml", set_values=("ducklakeData.enabled=false",))
    assert "ducklakeData.enabled" in error


@pytest.mark.parametrize(
    "values_files",
    [
        ("values.yaml",),
        ("values.yaml", "values-local.yaml"),
        ("values.yaml", "values-local.yaml", "values-local-s3.yaml"),
        ("values.yaml", "values-prod.example.yaml"),
        ("values.yaml", *EXTERNAL_POSTGRES_FILES),
        PADC_FILES,
    ],
    ids=["default", "local", "local-s3", "prod-example", "external-postgres", "padc"],
)
def test_every_claim_a_pod_mounts_exists(values_files: tuple[str, ...]) -> None:
    manifests = render(*values_files)
    pvcs = {m["metadata"]["name"] for m in manifests if m["kind"] == "PersistentVolumeClaim"}
    assert referenced_claims(manifests) <= pvcs


def test_garage_runs_hardened(local_s3: list[Manifest]) -> None:
    spec = find(local_s3, "Deployment", "garage")["spec"]["template"]["spec"]
    assert spec["automountServiceAccountToken"] is False
    pod = spec["securityContext"]
    assert pod["runAsNonRoot"] is True
    assert pod["runAsUser"] != 0
    assert pod["seccompProfile"] == {"type": "RuntimeDefault"}
    # Garage writes only to its data volume, which fsGroup makes writable.
    assert pod["fsGroup"] == pod["runAsGroup"]
    [container] = spec["containers"]
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": True,
        "capabilities": {"drop": ["ALL"]},
    }


def test_quarto_runs_hardened() -> None:
    manifests = render("values.yaml", "values-local.yaml", set_values=("quarto.enabled=true",))
    spec = find(manifests, "Deployment", "quarto")["spec"]["template"]["spec"]
    assert spec["securityContext"]["runAsNonRoot"] is True
    [container] = spec["containers"]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert container["ports"] == [{"containerPort": 8080}]
    assert find(manifests, "Service", "quarto")["spec"]["ports"][0]["targetPort"] == 8080


MONITORING_WORKLOADS = ("monitoring-prometheus", "monitoring-loki", "monitoring-alloy", "monitoring-grafana")
GRAFANA_DATASOURCES = REPO_ROOT / "config" / "grafana" / "provisioning" / "datasources"
GRAFANA_DASHBOARDS = REPO_ROOT / "config" / "grafana" / "dashboards"
# Every app of ingress-auth.yaml except Grafana, to render the login with Grafana alone.
LOGIN_APPS = ("marimo", "streamlit", "quarto", "dagster", "api", "duckdbUi", "hub", "marquez")


def scrape_targets(manifests: list[Manifest]) -> dict[str, Manifest]:
    """Return each scrape job of the chart's Prometheus by its first target."""
    config = yaml.safe_load(find(manifests, "ConfigMap", "monitoring-prometheus-config")["data"]["prometheus.yml"])
    return {job["static_configs"][0]["targets"][0]: job for job in config["scrape_configs"]}


def service_ports(manifests: list[Manifest], name: str) -> set[int]:
    """Return the ports of one Service."""
    return {port["port"] for port in find(manifests, "Service", name)["spec"]["ports"]}


def test_monitoring_off_by_default() -> None:
    """Without monitoring.enabled the chart renders no monitoring object."""
    values_files, set_values = RENDERS["default"]
    names = [m["metadata"]["name"] for m in render(*values_files, set_values=set_values)]
    assert [name for name in names if name.startswith("monitoring-")] == []


def test_monitoring_renders_four_parts(local_monitoring: list[Manifest]) -> None:
    workloads = {m["metadata"]["name"] for m in local_monitoring if m["kind"] in {"Deployment", "StatefulSet"}}
    assert set(MONITORING_WORKLOADS) <= workloads
    assert find(local_monitoring, "Role", "monitoring-alloy")
    cluster_roles = [m for m in local_monitoring if m["kind"] in {"ClusterRole", "ClusterRoleBinding"}]
    assert [m for m in cluster_roles if m["metadata"]["name"].startswith("monitoring-")] == []


@pytest.mark.parametrize("enabled", [False, True])
def test_monitoring_remote_write_is_opt_in(*, enabled: bool) -> None:
    """Prometheus accepts pushed metrics only with monitoring.prometheus.remoteWriteReceiver."""
    values_files, set_values = RENDERS["local-monitoring"]
    extra = ("monitoring.prometheus.remoteWriteReceiver=true",) if enabled else ()
    manifests = render(*values_files, set_values=(*set_values, *extra))
    [container] = find(manifests, "Deployment", "monitoring-prometheus")["spec"]["template"]["spec"]["containers"]
    assert ("--web.enable-remote-write-receiver" in container["args"]) is enabled


ALERT_GROUPS = [
    {
        "name": "example",
        "rules": [{"alert": "Example", "expr": "up == 0", "annotations": {"summary": "{{ $labels.cn }} is down"}}],
    }
]


def render_alerts(groups: list[Manifest]) -> list[Manifest]:
    """Render the local chart with monitoring on and these Prometheus rule groups."""
    values_files, set_values = RENDERS["local-monitoring"]
    set_json = (f"monitoring.prometheus.alertGroups={json.dumps(groups)}",)
    return render(*values_files, set_values=set_values, set_json=set_json)


def test_monitoring_has_no_alerts_by_default(local_monitoring: list[Manifest]) -> None:
    """Without alertGroups Prometheus reads no rule file and its pod has no checksum."""
    data = find(local_monitoring, "ConfigMap", "monitoring-prometheus-config")["data"]
    assert "rule_files" not in yaml.safe_load(data["prometheus.yml"])
    assert "alerts.yml" not in data
    template = find(local_monitoring, "Deployment", "monitoring-prometheus")["spec"]["template"]
    assert "checksum/alerts" not in template["metadata"].get("annotations", {})


def test_monitoring_renders_alert_groups() -> None:
    """The rule groups reach Prometheus as they are, also the alert templates."""
    manifests = render_alerts(ALERT_GROUPS)
    data = find(manifests, "ConfigMap", "monitoring-prometheus-config")["data"]
    assert yaml.safe_load(data["prometheus.yml"])["rule_files"] == ["/etc/prometheus/alerts.yml"]
    assert yaml.safe_load(data["alerts.yml"]) == {"groups": ALERT_GROUPS}


def test_monitoring_restarts_on_a_new_rule() -> None:
    """The checksum on the Prometheus pod changes with the rules."""
    changed = [{**ALERT_GROUPS[0], "name": "changed"}]
    first, second = (
        find(render_alerts(groups), "Deployment", "monitoring-prometheus")["spec"]["template"]["metadata"][
            "annotations"
        ]["checksum/alerts"]
        for groups in (ALERT_GROUPS, changed)
    )
    assert first != second


def test_monitoring_ships_compose_dashboards(local_monitoring: list[Manifest]) -> None:
    """Grafana gets every Compose dashboard with equal content, plus the logs per pod."""
    data = find(local_monitoring, "ConfigMap", "monitoring-grafana-dashboards")["data"]
    compose = {path.name: path.read_text() for path in GRAFANA_DASHBOARDS.glob("*.json")}
    assert {"platform.json", "api-gateway.json", "logs.json"} <= set(compose)
    assert {name: json.loads(data[name]) for name in compose} == {n: json.loads(t) for n, t in compose.items()}
    assert set(data) == {*compose, "logs-per-pod.json"}


def test_monitoring_dashboard_provider(local_monitoring: list[Manifest]) -> None:
    """The provider of the chart equals the one of Compose, and its path holds the dashboards."""
    provider = find(local_monitoring, "ConfigMap", "monitoring-grafana-dashboard-provider")["data"]["dashboards.yml"]
    source = REPO_ROOT / "config/grafana/provisioning/dashboards/dashboards.yml"
    assert yaml.safe_load(provider) == yaml.safe_load(source.read_text())
    [container] = find(local_monitoring, "Deployment", "monitoring-grafana")["spec"]["template"]["spec"]["containers"]
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    assert mounts["dashboards"] == "/var/lib/grafana/dashboards"
    assert mounts["dashboard-provider"] == "/etc/grafana/provisioning/dashboards"


def test_monitoring_logs_per_pod(local_monitoring: list[Manifest]) -> None:
    """The dashboard srdp-logs-per-pod selects on the Loki label pod, which Alloy sets."""
    data = find(local_monitoring, "ConfigMap", "monitoring-grafana-dashboards")["data"]
    dashboard = json.loads(data["logs-per-pod.json"])
    assert dashboard["uid"] == "srdp-logs-per-pod"
    assert [v["query"] for v in dashboard["templating"]["list"]] == ["label_values(pod)"]
    exprs = [t["expr"] for p in dashboard["panels"] for t in p["targets"]]
    assert exprs == ['sum by (pod) (count_over_time({pod=~"$pod"}[$__auto]))', '{pod=~"$pod"}']


def test_monitoring_alloy_reads_its_namespace(local_monitoring: list[Manifest]) -> None:
    """Alloy tails the pod logs of the release namespace only, with a namespaced Role."""
    role = find(local_monitoring, "Role", "monitoring-alloy")
    assert role["rules"] == [{"apiGroups": [""], "resources": ["pods", "pods/log"], "verbs": ["get", "list", "watch"]}]
    deployment = find(local_monitoring, "Deployment", "monitoring-alloy")
    assert deployment["spec"]["replicas"] == 1
    account = deployment["spec"]["template"]["spec"]["serviceAccountName"]
    binding = find(local_monitoring, "RoleBinding", "monitoring-alloy")
    assert binding["roleRef"] == {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "monitoring-alloy"}
    assert binding["subjects"] == [{"kind": "ServiceAccount", "name": account, "namespace": "srdp"}]
    config = find(local_monitoring, "ConfigMap", "monitoring-alloy-config")["data"]["config.alloy"]
    assert "loki.source.kubernetes" in config
    assert 'names = ["srdp"]' in config
    assert "http://monitoring-loki:3100/loki/api/v1/push" in config


def test_monitoring_alloy_redacts_as_compose(local_monitoring: list[Manifest]) -> None:
    """The pod logs pass the same redact stages as in Compose before Loki."""
    config = find(local_monitoring, "ConfigMap", "monitoring-alloy-config")["data"]["config.alloy"]
    assert re.search(
        r'loki\.source\.kubernetes "pods" \{[^}]*forward_to\s*=\s*\[loki\.process\.redact\.receiver\]', config
    )
    assert config.count("loki.write.loki.receiver") == 1
    assert redact_expressions(config) == redact_expressions(ALLOY_CONFIG.read_text())


def test_monitoring_alloy_no_usage_stats(local_monitoring: list[Manifest]) -> None:
    """Alloy runs with --disable-reporting, so it sends no usage statistics to Grafana Labs."""
    [container] = find(local_monitoring, "Deployment", "monitoring-alloy")["spec"]["template"]["spec"]["containers"]
    assert "--disable-reporting" in container["args"]


@pytest.mark.parametrize("name", MONITORING_WORKLOADS)
def test_monitoring_runs_hardened(local_monitoring: list[Manifest], name: str) -> None:
    """Only Alloy gets a service account token, because it reads the pod logs."""
    spec = find(local_monitoring, "Deployment", name)["spec"]["template"]["spec"]
    assert spec["automountServiceAccountToken"] is (name == "monitoring-alloy")
    assert_hardened(spec)


def assert_hardened(spec: Manifest) -> None:
    """Assert the pod and container security context of an SRDP workload."""
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    for container in containers(spec):
        assert container["securityContext"] == {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        }


PADC_MONITORING = (*PADC_SCALARS, "monitoring.enabled=true")
PADC_EXPORTER = (*PADC_MONITORING, "monitoring.postgresExporter.enabled=true")


@pytest.fixture(scope="module")
def padc_exporter() -> list[Manifest]:
    """Render pad C with the monitoring component and the postgres-exporter on."""
    return render(*PADC_FILES, set_values=PADC_EXPORTER)


def setup_table(manifests: list[Manifest]) -> Manifest:
    """Return the [setup] table that srdp-setup loads."""
    return tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])["setup"]


def test_postgres_exporter_reads_external_db(padc_exporter: list[Manifest]) -> None:
    """The exporter logs in as monitoring on the managed Postgres and verifies its certificate."""
    env = pod_env(padc_exporter, "Deployment", "monitoring-postgres-exporter")
    assert env["DATA_SOURCE_URI"]["value"] == (
        "pg.example.internal:25432/defaultdb?sslmode=verify-full&sslrootcert=/etc/srdp/postgres-ca/ca.crt"
    )
    assert env["DATA_SOURCE_USER"]["value"] == "monitoring"
    assert env["DATA_SOURCE_PASS"]["valueFrom"]["secretKeyRef"] == {
        "name": "srdp-postgres-monitoring",
        "key": "password",
    }
    assert scrape_targets(padc_exporter)["monitoring-postgres-exporter:9187"]["job_name"] == "postgres"
    assert 9187 in service_ports(padc_exporter, "monitoring-postgres-exporter")
    assert setup_table(padc_exporter)["monitoring_role"] == "monitoring"


def test_postgres_exporter_runs_hardened(padc_exporter: list[Manifest]) -> None:
    """The exporter runs as Compose pins it, hardened, without a token, with the CA mounted."""
    spec = find(padc_exporter, "Deployment", "monitoring-postgres-exporter")["spec"]["template"]["spec"]
    assert spec["automountServiceAccountToken"] is False
    assert_hardened(spec)
    [container] = spec["containers"]
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    assert container["image"] == compose["postgres-exporter"]["image"]
    assert [m["mountPath"] for m in container["volumeMounts"]] == ["/etc/srdp/postgres-ca"]
    assert [v["name"] for v in spec["volumes"]] == ["postgres-ca"]


@pytest.mark.parametrize("name", [*MONITORING_WORKLOADS, "monitoring-postgres-exporter"])
def test_monitoring_memory_equals_compose(padc_exporter: list[Manifest], name: str) -> None:
    """Each part has the memory limit of its service in docker-compose.yml."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    [container] = find(padc_exporter, "Deployment", name)["spec"]["template"]["spec"]["containers"]
    limit = compose[name.removeprefix("monitoring-")]["mem_limit"]
    assert container["resources"]["limits"]["memory"] == f"{limit.removesuffix('m')}Mi"


def test_postgres_exporter_uses_pg_monitor(padc_exporter: list[Manifest]) -> None:
    """By default setup grants pg_monitor and the exporter runs every default collector."""
    assert setup_table(padc_exporter)["monitoring_pg_monitor"] is True
    spec = find(padc_exporter, "Deployment", "monitoring-postgres-exporter")["spec"]["template"]["spec"]
    assert "args" not in spec["containers"][0]


def test_postgres_exporter_without_pg_monitor() -> None:
    """Without pg_monitor setup skips the grant and the exporter skips the collectors that need it."""
    manifests = render(*PADC_FILES, set_values=(*PADC_EXPORTER, "monitoring.postgresExporter.pgMonitor=false"))
    assert setup_table(manifests)["monitoring_role"] == "monitoring"
    assert setup_table(manifests)["monitoring_pg_monitor"] is False
    spec = find(manifests, "Deployment", "monitoring-postgres-exporter")["spec"]["template"]["spec"]
    assert spec["containers"][0]["args"] == ["--no-collector.database", "--no-collector.wal"]


def test_postgres_exporter_off_by_default() -> None:
    """Without the exporter the chart adds no role, no job and no workload."""
    manifests = render(*PADC_FILES, set_values=PADC_MONITORING)
    assert "monitoring-postgres-exporter" not in {m["metadata"]["name"] for m in manifests}
    assert "postgres" not in {job["job_name"] for job in scrape_targets(manifests).values()}
    assert "monitoring_role" not in setup_table(manifests)
    assert "monitoring_pg_monitor" not in setup_table(manifests)


def test_postgres_exporter_needs_external_db() -> None:
    """validate.yaml refuses the exporter next to the bundled Postgres, which has its own exporter."""
    values_files, set_values = RENDERS["local-monitoring"]
    error = render_error(*values_files, set_values=(*set_values, "monitoring.postgresExporter.enabled=true"))
    assert "monitoring.postgresExporter" in error


def test_monitoring_grafana_behind_login(local_monitoring: list[Manifest]) -> None:
    ingress = find(local_monitoring, "Ingress", "monitoring-grafana-ingress")
    middlewares = ingress["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"]
    assert middlewares == f"{NO_SLASH},srdp-oauth-errors@kubernetescrd,srdp-oauth-auth@kubernetescrd"
    [rule] = ingress["spec"]["rules"]
    assert rule["host"] == "srdp.localhost"
    [path] = rule["http"]["paths"]
    assert path["path"] == "/grafana"
    assert path["backend"]["service"] == {"name": "monitoring-grafana", "port": {"number": 80}}


def test_monitoring_login_without_other_apps() -> None:
    """With Grafana as the only app, the chart still renders the login middlewares and /oauth2 route."""
    manifests = render(
        "values.yaml",
        "values-local.yaml",
        set_values=("monitoring.enabled=true", *(f"{app}.enabled=false" for app in LOGIN_APPS)),
    )
    assert find(manifests, "Middleware", "oauth-auth")
    assert find(manifests, "Middleware", "oauth-errors")
    auth_hosts = [r["host"] for r in find(manifests, "Ingress", "auth-routes-ingress")["spec"]["rules"]]
    assert auth_hosts == ["srdp.localhost"]


def test_monitoring_services_are_cluster_ip(local_monitoring: list[Manifest]) -> None:
    services = [
        m
        for m in local_monitoring
        if m["kind"] == "Service"
        and (m["metadata"]["name"].startswith("monitoring-") or m["metadata"]["name"] == "srdp-traefik-metrics")
    ]
    assert {s["metadata"]["name"] for s in services} == {
        "monitoring-prometheus",
        "monitoring-loki",
        "monitoring-grafana",
        "srdp-traefik-metrics",
    }
    assert [s["metadata"]["name"] for s in services if s["spec"].get("type", "ClusterIP") != "ClusterIP"] == []


@pytest.mark.parametrize(
    ("case", "service"), [("local", "db-postgresql-metrics"), ("prod", "db-postgresql-primary-metrics")]
)
def test_monitoring_scrapes_bitnami_metrics(case: str, service: str) -> None:
    """Prometheus scrapes the exporter Service of the Postgres subchart, which zitadel-db.metrics.enabled adds."""
    values_files, _ = RENDERS[case]
    assert f"{service}:9187" in scrape_targets(render(*values_files, set_values=("monitoring.enabled=true",)))
    with_metrics = render(*values_files, set_values=("monitoring.enabled=true", "zitadel-db.metrics.enabled=true"))
    assert 9187 in service_ports(with_metrics, service)


def test_monitoring_scrapes_traefik_and_zitadel(local_monitoring: list[Manifest]) -> None:
    targets = scrape_targets(local_monitoring)
    assert "srdp-traefik-metrics:9100" in targets
    assert 9100 in service_ports(local_monitoring, "srdp-traefik-metrics")
    zitadel = targets["srdp-zitadel:8080"]
    assert zitadel["metrics_path"] == "/debug/metrics"
    assert zitadel.get("scheme", "http") == "http"
    assert 8080 in service_ports(local_monitoring, "srdp-zitadel")


def test_monitoring_keeps_compose_retention(local_monitoring: list[Manifest]) -> None:
    """Prometheus gets the retention flags of Compose, and Loki the whole Compose config."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    flags = [a for a in compose["prometheus"]["command"] if a.startswith("--storage.tsdb.retention.")]
    spec = find(local_monitoring, "Deployment", "monitoring-prometheus")["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert flags
    assert set(flags) <= set(container["args"])
    loki = yaml.safe_load(find(local_monitoring, "ConfigMap", "monitoring-loki-config")["data"]["loki.yml"])
    assert loki == yaml.safe_load((REPO_ROOT / "config" / "loki" / "loki.yml").read_text())


def test_monitoring_grafana_datasources(local_monitoring: list[Manifest]) -> None:
    """The datasources keep the Compose uids, so the Compose dashboards work, and point at the chart Services."""
    data = find(local_monitoring, "ConfigMap", "monitoring-grafana-datasources")["data"]
    chart = {d["uid"]: d for text in data.values() for d in yaml.safe_load(text)["datasources"]}
    compose = {
        d["uid"]: d
        for path in GRAFANA_DATASOURCES.glob("*.yml")
        for d in yaml.safe_load(path.read_text())["datasources"]
    }
    assert chart.keys() == compose.keys() == {"prometheus", "loki"}
    assert chart["prometheus"]["url"] == "http://monitoring-prometheus:9090"
    assert chart["loki"]["url"] == "http://monitoring-loki:3100"
    assert 9090 in service_ports(local_monitoring, "monitoring-prometheus")
    assert 3100 in service_ports(local_monitoring, "monitoring-loki")


def test_vhost_url_style_from_the_chart_reaches_the_bucket_wait(tmp_path: Path) -> None:
    manifests = render(
        "values.yaml", "values-local.yaml", "values-local-s3.yaml", set_values=("ducklakeStorage.s3.urlStyle=vhost",)
    )
    # The pod gets the storage ConfigMap through envFrom, so run the wait with exactly that.
    storage = find(manifests, "ConfigMap", "srdp-ducklake-storage")["data"]
    wait = bucket_wait(find(manifests, "Deployment", "api")["spec"]["template"]["spec"])

    args = run_bucket_wait(
        tmp_path, wait, {**storage, "DUCKLAKE_S3_KEY_ID": "key-id", "DUCKLAKE_S3_SECRET": "key-secret"}
    )

    assert args is not None
    assert args[-1] == "http://ducklake.garage:3900/?list-type=2&max-keys=1&prefix=kind%2F"


# A digest, or a full major.minor.patch tag. Never `latest`.
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
EXACT_TAG = re.compile(r"v?\d+\.\d+\.\d+")
PLATFORM_REGISTRY = "ghcr.io/srdp-hub"
DOCKER_HUB_PREFIXES = ("registry-1.docker.io/", "docker.io/", "library/")


def split_image(image: str) -> tuple[str, str, str]:
    """Split an image reference into (name, tag, digest), with Docker Hub prefixes removed."""
    reference, _, digest = image.partition("@")
    name, tag = reference, ""
    if ":" in reference.rsplit("/", 1)[-1]:
        name, tag = reference.rsplit(":", 1)
    for prefix in DOCKER_HUB_PREFIXES:
        name = name.removeprefix(prefix)
    return name, tag, digest


def is_pinned(image: str) -> bool:
    """Return whether the image has a digest or an exact version tag, and isn't `latest`."""
    _, tag, _ = split_image(image)
    if tag == "latest":
        return False
    return bool(DIGEST.search(image) or EXACT_TAG.fullmatch(tag))


def manifest_images(node: object) -> list[str]:
    """Return the image of every container and init container anywhere in the manifests."""
    if isinstance(node, list):
        return [image for item in node for image in manifest_images(item)]
    if not isinstance(node, dict):
        return []
    images = [c["image"] for key in ("containers", "initContainers") for c in node.get(key) or []]
    return images + [image for value in node.values() for image in manifest_images(value)]


def compose_images() -> list[str]:
    """Return the third-party image of every Compose service, with `${VAR:-default}` resolved to its default."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())
    # Services with a build are our own images, tagged by SRDP_VERSION instead of pinned.
    images = [s["image"] for s in compose["services"].values() if "image" in s and "build" not in s]
    return [re.sub(r"\$\{\w+:-(.*)\}", r"\1", image) for image in images]


def compose_profile_images() -> dict[str, str]:
    """Map the name of each image whose Compose service only starts with a profile to that profile, e.g. Garage to `s3`."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())
    return {
        split_image(s["image"])[0]: profile
        for s in compose["services"].values()
        if "image" in s
        for profile in s.get("profiles", [])
    }


FROM_LINE = re.compile(r"FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", re.IGNORECASE)


def dockerfile_bases() -> list[tuple[str, str]]:
    """Return (Dockerfile, base image) for every FROM line in the repo's Dockerfiles."""
    dockerfiles = [
        path
        for pattern in ("**/Dockerfile", "**/*.Dockerfile")
        for path in REPO_ROOT.glob(pattern)
        if not {".venv", "node_modules", ".git", ".claude"} & set(path.relative_to(REPO_ROOT).parts)
    ]
    bases = []
    for path in dockerfiles:
        stages: set[str] = set()
        for line in path.read_text().splitlines():
            match = FROM_LINE.match(line)
            if match is None:
                continue
            if match[1] not in stages and match[1] != "scratch":
                bases.append((str(path.relative_to(REPO_ROOT)), match[1]))
            if match[2]:
                stages.add(match[2])
    return bases


RENDERS = {
    "default": (("values.yaml",), ()),
    "local": (("values.yaml", "values-local.yaml"), ()),
    "local-s3": (("values.yaml", "values-local.yaml", "values-local-s3.yaml"), ()),
    "local-monitoring": (("values.yaml", "values-local.yaml"), ("monitoring.enabled=true",)),
    "prod": (("values-prod.example.yaml",), ()),
    "prod-with-metrics": (("values-prod.example.yaml",), ("zitadel-db.metrics.enabled=true",)),
    "external-postgres": (EXTERNAL_POSTGRES_FILES, ()),
    "iceberg": (ICEBERG_FILES, ICEBERG_VALUES),
}
SCHEMA_LAYERS = {
    **{case: files for case, (files, _) in RENDERS.items()},
    "platform": ("values.yaml", "values-platform.yaml"),
    "platform-hr": ("values.yaml", "values-platform.yaml", "values-hr.yaml"),
    "local-platform-hr": (
        "values.yaml",
        "values-local.yaml",
        "values-platform.yaml",
        "values-hr.yaml",
        "values-local-platform.yaml",
        "values-local-hr.yaml",
    ),
}


@pytest.fixture(scope="module")
def schema_chart(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a copy of the chart that reads the external schemas from the repo."""
    return offline_chart(CHART_DIR, tmp_path_factory.mktemp("schemas") / "srdp-chart")


def schema_error(chart: Path, *values_files: str, set_values: tuple[str, ...] = ()) -> str:
    """Render the chart with schema validation and without network, and return Helm's error, empty when the values pass."""
    args = ["helm", "template", "srdp", str(chart), "--namespace", "srdp"]
    for values_file in values_files:
        args += ["-f", str(chart / values_file)]
    for set_value in set_values:
        args += ["--set", set_value]
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(args, capture_output=True, text=True, check=False, env=offline_env())  # noqa: S603
    return result.stderr if result.returncode else ""


@pytest.mark.parametrize("case", SCHEMA_LAYERS)
def test_values_pass_the_chart_schemas(schema_chart: Path, case: str) -> None:
    """Every values layer passes the JSON schemas of the subcharts."""
    _, set_values = RENDERS.get(case, ((), ()))
    assert schema_error(schema_chart, *SCHEMA_LAYERS[case], set_values=set_values) == ""


@pytest.mark.parametrize(
    ("set_value", "error"),
    [
        ("dagster.dagsterWebserver.replicaCount=many", "'/dagsterWebserver/replicaCount': got string, want integer"),
        ("dagster.dagsterWebserver.resources=many", "'/dagsterWebserver/resources': got string, want object"),
    ],
    ids=["dagster-schema", "kubernetes-copy"],
)
def test_schema_check_finds_a_wrong_type(schema_chart: Path, set_value: str, error: str) -> None:
    """A value of the wrong type fails, both in the Dagster schema and in the copy of the Kubernetes schema."""
    assert error in schema_error(schema_chart, "values.yaml", set_values=(set_value,))


def test_external_schemas_have_a_copy(tmp_path: Path) -> None:
    """The repo holds a copy of exactly the external schemas that the subcharts refer to."""
    for archive in (CHART_DIR / "charts").glob("*.tgz"):
        unpack_chart(archive, tmp_path)
    assert external_schemas(tmp_path) == set(SCHEMA_COPIES)


def test_external_schemas_finds_a_nested_ref(tmp_path: Path) -> None:
    """A reference to another host is found in a subchart and in a list, and a local reference is not."""
    subchart = tmp_path / "chart" / "charts" / "sub"
    subchart.mkdir(parents=True)
    schema = {"properties": {"a": {"anyOf": [{"$ref": "https://example.org/a.json#/b"}]}, "c": {"$ref": "#/d"}}}
    (subchart / "values.schema.json").write_text(json.dumps(schema))
    assert external_schemas(tmp_path) == {"https://example.org/a.json"}


def test_schema_copies_match_their_checksum() -> None:
    """The README next to each schema copy names the sha256 of that copy, so the copy stays unmodified."""
    for copy in SCHEMA_COPIES.values():
        source = SCHEMA_COPIES_DIR / copy.relative_to(SCHEMA_COPIES_DIR).parts[0]
        assert hashlib.sha256(copy.read_bytes()).hexdigest() in (source / "README.md").read_text(), copy


@pytest.mark.parametrize("case", RENDERS)
def test_every_chart_image_is_pinned(case: str) -> None:
    values_files, set_values = RENDERS[case]
    images = set(manifest_images(render(*values_files, set_values=set_values)))
    # Our own images are tagged with the release (or dev locally), which the next tests check.
    own = {i for i in images if i.startswith((f"{DEFAULT_REGISTRY}/", f"{PLATFORM_REGISTRY}/", f"{PROJECT_REGISTRY}/"))}
    unpinned = {i for i in images if not is_pinned(i)} - own
    assert not unpinned, unpinned


def test_every_compose_image_is_pinned_by_digest() -> None:
    images = compose_images()
    assert images
    assert [i for i in images if not (is_pinned(i) and DIGEST.search(i))] == []


def test_every_dockerfile_base_is_pinned_by_digest() -> None:
    bases = dockerfile_bases()
    assert bases
    assert [(path, image) for path, image in bases if not DIGEST.search(image)] == []


# The render that runs the images of each Compose profile.
PROFILE_RENDERS = {"s3": "local-s3", "monitoring": "local-monitoring", "iceberg": "iceberg"}
# Compose images that no render of this test runs. Host metrics in Kubernetes are the
# operator's. The bundled Postgres has the exporter of the Bitnami subchart (zitadel-db.metrics),
# and the chart runs postgres-exporter only next to an external Postgres.
# In Kubernetes, Alloy reads the logs with loki.source.kubernetes, without a socket,
# so the chart needs no HAProxy as socket proxy.
COMPOSE_ONLY_IMAGES = {"dhi.io/haproxy", "dhi.io/node-exporter", "dhi.io/postgres-exporter"}


@pytest.mark.parametrize("case", ["local", "local-s3", "local-monitoring", "iceberg", "prod"])
def test_compose_and_chart_run_the_same_versions(case: str) -> None:
    """Every image Compose pulls runs in the chart too, at the same tag, and the same digest where both pin one."""
    values_files, set_values = RENDERS[case]
    chart = [split_image(i) for i in manifest_images(render(*values_files, set_values=set_values))]
    profiles = compose_profile_images()
    for name, tag, digest in map(split_image, compose_images()):
        if name in COMPOSE_ONLY_IMAGES:
            continue
        versions = {(t, d) for n, t, d in chart if n == name}
        # A profile-only service, such as Garage, runs in the chart only with the render of its profile.
        if not versions and name in profiles and PROFILE_RENDERS[profiles[name]] != case:
            continue
        assert versions, f"{name} is not in the chart"
        for chart_tag, chart_digest in versions:
            assert chart_tag == tag, f"{name}: chart {chart_tag}, Compose {tag}"
            assert not chart_digest or chart_digest == digest, f"{name}: chart and Compose digests differ"


def chart_app_version() -> str:
    """Return the chart's appVersion, which is the SRDP release."""
    return yaml.safe_load((CHART_DIR / "Chart.yaml").read_text())["appVersion"]


@pytest.mark.parametrize(
    "values_file",
    [
        "values.yaml",
        "values-prod.example.yaml",
        "values-hr.yaml",
        "values-ovhcloud-hr.yaml",
        "values-external-postgres.example.yaml",
        "values-padc.yaml",
        "values-iceberg.yaml",
    ],
)
def test_release_tags_follow_the_chart_app_version(values_file: str) -> None:
    """Subchart image tags cannot be templated, so the release script keeps them in step with appVersion."""
    marked = re.findall(r'tag: "([^"]+)" # release-tag', (CHART_DIR / values_file).read_text())
    assert marked
    assert set(marked) == {chart_app_version()}


def test_chart_version_is_the_release_version() -> None:
    chart = yaml.safe_load((CHART_DIR / "Chart.yaml").read_text())
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]
    assert chart["version"] == chart["appVersion"] == project["version"]


@pytest.mark.parametrize("case", ["default", "local", "prod"])
def test_dagster_runs_srdp_images_only(case: str) -> None:
    """The webserver and daemon run our dagster-webserver image, so Dagster and Python match uv.lock."""
    values_files, set_values = RENDERS[case]
    images = manifest_images(render(*values_files, set_values=set_values))
    assert [i for i in images if "dagster/" in i and PLATFORM_REGISTRY not in i] == []
    assert any(i.startswith(f"{PLATFORM_REGISTRY}/dagster-webserver:") for i in images)


def test_compose_and_chart_run_the_same_postgres_major() -> None:
    """The chart's Postgres is a Bitnami image pinned by digest, so its major comes from the subchart's appVersion."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())
    compose_major = split_image(compose["services"]["postgres"]["image"])[1].split("-")[0]
    with tarfile.open(next((CHART_DIR / "charts").glob("postgresql-*.tgz"))) as archive:
        subchart = yaml.safe_load(archive.extractfile("postgresql/Chart.yaml").read())
    assert subchart["appVersion"].split(".")[0] == compose_major


ZITADEL_PODS = [("Deployment", "srdp-zitadel"), ("Job", "srdp-zitadel-init"), ("Job", "srdp-zitadel-setup")]
ZITADEL_RENDERS = {
    "local": (("values.yaml", "values-local.yaml"), ()),
    "prod": (("values-prod.example.yaml",), ()),
    "external-postgres": (EXTERNAL_POSTGRES_FILES, ()),
}


def pod_env(manifests: list[Manifest], kind: str, name: str) -> dict[str, Manifest]:
    """Return the env of every container and init container of one workload, by variable name."""
    spec = find(manifests, kind, name)["spec"]["template"]["spec"]
    return {e["name"]: e for c in containers(spec) for e in c.get("env", [])}


def secret_ref(env: dict[str, Manifest], var: str) -> tuple[str, str]:
    """Return (Secret name, key) that one variable reads."""
    ref = env[var]["valueFrom"]["secretKeyRef"]
    return ref["name"], ref["key"]


@pytest.mark.parametrize("case", ZITADEL_RENDERS)
def test_zitadel_setup_and_login_wait_share_one_password(case: str) -> None:
    """srdp-setup sets the role's password from the same Secret key that Zitadel and its wait read."""
    values_files, set_values = ZITADEL_RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    setup = pod_env(manifests, "Job", "srdp-setup")
    expected = secret_ref(setup, "SETUP_PASSWORDS__ZITADEL")
    assert expected == ("srdp-zitadel", "db-password")
    for kind, name in ZITADEL_PODS:
        env = pod_env(manifests, kind, name)
        assert secret_ref(env, "PGPASSWORD") == expected, name
        assert secret_ref(env, "ZITADEL_DATABASE_POSTGRES_USER_PASSWORD") == expected, name
        assert env["PGUSER"]["value"] == env["PGDATABASE"]["value"] == "zitadel", name


@pytest.mark.parametrize("case", ZITADEL_RENDERS)
def test_zitadel_never_gets_the_postgres_superuser(case: str) -> None:
    values_files, set_values = ZITADEL_RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    for kind, name in ZITADEL_PODS:
        spec = find(manifests, kind, name)["spec"]["template"]["spec"]
        dump = yaml.safe_dump(spec)
        assert "srdp-postgres" not in dump, name
        assert "db-ssl-admin-crt" not in dump, name
        assert "ADMIN_PASSWORD" not in dump, name
        assert "postgres-cert" not in dump, name  # holds the server's private key
        assert "postgres-ca" in dump, name
    config = find(manifests, "ConfigMap", "srdp-zitadel-config-yaml")["data"]["zitadel-config-yaml"]
    assert "Admin" not in yaml.safe_load(config)["Database"]["Postgres"]


def test_zitadel_initialises_as_its_own_role() -> None:
    """The full `init` needs the superuser. `init zitadel` only needs the role and database srdp-setup made."""
    manifests = render("values.yaml", "values-local.yaml")
    job = find(manifests, "Job", "srdp-zitadel-init")["spec"]["template"]["spec"]
    command = next(c for c in job["containers"] if c["name"] == "zitadel-init")
    assert command["args"][:2] == ["init", "zitadel"]


@pytest.mark.parametrize(
    "set_values",
    [
        ("setup.enabled=false",),
        ("setup.databases[0].enabled=false",),
        ("setup.databases[0].name=other",),
    ],
)
def test_zitadel_needs_the_setup_job_to_create_its_role(set_values: tuple[str, ...]) -> None:
    with pytest.raises(subprocess.CalledProcessError) as error:
        render("values.yaml", "values-local.yaml", set_values=set_values)
    assert "zitadel" in error.value.stderr


def test_compose_zitadel_init_matches_the_chart() -> None:
    """Compose runs `init zitadel` as the role srdp-setup creates, never with the superuser."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    assert compose["zitadel-init"]["command"] == "init zitadel"
    assert compose["zitadel-init"]["depends_on"]["srdp-setup"]["condition"] == "service_completed_successfully"
    password = compose["srdp-setup"]["environment"]["SETUP_PASSWORDS__ZITADEL"]
    assert password == compose["zitadel-init"]["environment"]["ZITADEL_DATABASE_POSTGRES_USER_PASSWORD"]
    for name in ("zitadel-init", "zitadel"):
        env = compose[name].get("environment", {})
        assert not [var for var in env if var.startswith("ZITADEL_DATABASE_POSTGRES_ADMIN")], name


# A fake Kubernetes Secrets API for the certs job: one JSON file per Secret in $SECRET_STORE.
STUB_KUBE_CURL = """#!/usr/bin/env python3
import json, os, pathlib, sys
args, method, data, fail, url = sys.argv[1:], "GET", "", False, ""
it = iter(args)
for a in it:
    if a == "-X": method = next(it)
    elif a == "--data": data = next(it)
    elif a in ("--cacert", "--header"): next(it)
    elif a.startswith("-"): fail = fail or "f" in a
    else: url = a
store = pathlib.Path(os.environ["SECRET_STORE"])
name = url.rstrip("/").rsplit("/", 1)[-1]
if method == "POST":
    secret = json.loads(data) if data else {}
    name = secret.get("metadata", {}).get("name", "")
    target = store / f"{name}.json"
    if not name or target.exists(): sys.exit(22 if fail else 0)
    target.write_text(json.dumps(secret, indent=2))
    sys.exit(0)
target = store / f"{name}.json"
if not target.exists(): sys.exit(22 if fail else 0)
if method == "PUT": target.write_text(json.dumps(json.loads(data), indent=2))
else: print(target.read_text())
"""


def run_apply_certs(tmp_path: Path, existing: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """Run the certs job's apply-certs script against a fake API holding these Secrets, and return its Secrets."""
    job = find(render("values.yaml"), "Job", "create-certs")
    container = job["spec"]["template"]["spec"]["containers"][0]
    store = tmp_path / "secrets"
    store.mkdir()
    for name, data in existing.items():
        (store / f"{name}.json").write_text(json.dumps({"metadata": {"name": name}, "data": data}, indent=2))
    stub = tmp_path / "curl"
    stub.write_text(STUB_KUBE_CURL)
    stub.chmod(0o755)
    # Fixed argv, the script under test is the rendered one. bash instead of the image's ash.
    result = subprocess.run(  # noqa: S603
        ["bash", "-c", container["command"][-1]],  # noqa: S607
        env={"PATH": f"{tmp_path}:/usr/bin:/bin", "SECRET_STORE": str(store)},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return {path.stem: json.loads(path.read_text())["data"] for path in store.glob("*.json")}


@pytest.mark.parametrize("stale", [None, "c3RhbGUtY2E="])
def test_postgres_ca_follows_existing_server_cert(tmp_path: Path, stale: str | None) -> None:
    """An upgrade keeps postgres-cert from the earlier release, so postgres-ca must take its CA, not a new one."""
    existing = {
        "postgres-cert": {"ca.crt": "b2xkLWNh", "tls.crt": "b2xkLWNydA==", "tls.key": "b2xkLWtleQ=="},
        "zitadel-cert": {"ca.crt": "b2xkLWNh", "tls.crt": "eg==", "tls.key": "eg=="},
    }
    if stale:
        existing["postgres-ca"] = {"ca.crt": stale}

    secrets = run_apply_certs(tmp_path, existing)

    assert secrets["postgres-ca"] == {"ca.crt": "b2xkLWNh"}
    assert secrets["postgres-cert"] == existing["postgres-cert"]


def test_certs_role_only_touches_cert_secrets() -> None:
    """The hook pod must not read other Secrets, such as the Postgres superuser password."""
    role = find(render("values.yaml"), "Role", "secret-creator")
    for rule in role["rules"]:
        if set(rule["verbs"]) - {"create"}:
            assert rule["resourceNames"] == ["postgres-cert", "zitadel-cert", "postgres-ca"], rule


def test_external_db_renders_no_certs_job() -> None:
    """Without the bundled Postgres the chart makes no CA, no server cert and no Zitadel client cert."""
    manifests = render("values.yaml", set_values=("zitadel-db.enabled=false",))
    names = {(m["kind"], m["metadata"]["name"]) for m in manifests}
    assert ("Job", "create-certs") not in names
    assert ("Role", "secret-creator") not in names
    assert ("ServiceAccount", "certs-creator") not in names
    assert ("RoleBinding", "certs-creator") not in names


@pytest.mark.parametrize("case", ["local", "prod", "external-postgres"])
def test_zitadel_wait_verifies_postgres(case: str) -> None:
    """The login probe sends Zitadel's password, so it must verify the server first."""
    values_files, set_values = RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    names = [("Deployment", "srdp-zitadel"), ("Job", "srdp-zitadel-init"), ("Job", "srdp-zitadel-setup")]
    for kind, name in names:
        spec = find(manifests, kind, name)["spec"]["template"]["spec"]
        [wait] = [c for c in spec["initContainers"] if c["name"] == "wait-for-zitadel-db"]
        env = {e["name"]: e.get("value") for e in wait["env"]}
        assert env["PGSSLMODE"] == "verify-full", name
        mount = {m["name"]: m["mountPath"] for m in wait["volumeMounts"]}["db-ssl-ca-crt"]
        assert env["PGSSLROOTCERT"] == f"{mount}/ca.crt", name
        assert "db-ssl-ca-crt" in {v["name"] for v in spec["volumes"]}, name


@pytest.mark.parametrize(
    ("case", "name"),
    [("local", "db-postgresql"), ("prod", "db-postgresql-primary"), ("prod", "db-postgresql-read")],
)
def test_postgres_tls_groups_work_with_fips(case: str, name: str) -> None:
    """The pods run OpenSSL in FIPS mode, which rejects X25519 from the PostgreSQL default."""
    values_files, set_values = RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    spec = find(manifests, "StatefulSet", name)["spec"]["template"]["spec"]
    [server] = [c for c in spec["containers"] if c["name"] == "postgresql"]
    assert {"name": "OPENSSL_FIPS", "value": "yes"} in server["env"]
    mounted = {v["configMap"]["name"] for v in spec["volumes"] if "configMap" in v}
    config = "\n".join(
        text
        for m in manifests
        if m["kind"] == "ConfigMap" and m["metadata"]["name"] in mounted
        for text in m["data"].values()
    )
    assert re.findall(r"^ssl_groups\s*=\s*'([^']*)'", config, re.MULTILINE) == ["prime256v1"]


def test_postgres_replica_survives_first_backup() -> None:
    """The first base backup waits for a checkpoint of up to 270 seconds, 0.9 times the 5 minute default."""
    values_files, set_values = RENDERS["prod"]
    manifests = render(*values_files, set_values=set_values)
    spec = find(manifests, "StatefulSet", "db-postgresql-read")["spec"]["template"]["spec"]
    [server] = [c for c in spec["containers"] if c["name"] == "postgresql"]
    probe = server["startupProbe"]
    assert probe["failureThreshold"] * probe["periodSeconds"] >= 300


CERT_RESOLVER = "traefik.ingress.kubernetes.io/router.tls.certresolver"


def test_prod_ingresses_ask_for_a_certificate() -> None:
    """Without the resolver annotation, Traefik serves its self-signed default certificate."""
    values_files, set_values = RENDERS["prod"]
    ingresses = [m for m in render(*values_files, set_values=set_values) if m["kind"] == "Ingress"]
    assert {"auth-routes-ingress", "hub-ingress", "dagster-ingress"} <= {m["metadata"]["name"] for m in ingresses}
    for ingress in ingresses:
        name = ingress["metadata"]["name"]
        assert ingress["metadata"]["annotations"][CERT_RESOLVER] == "le", name
        assert all("secretName" not in tls for tls in ingress["spec"]["tls"]), name


def test_local_ingresses_use_the_local_certificate(local_monitoring: list[Manifest]) -> None:
    """The kind stack has no ACME, so every ingress uses the mkcert Secret."""
    for ingress in [m for m in local_monitoring if m["kind"] == "Ingress"]:
        name = ingress["metadata"]["name"]
        assert CERT_RESOLVER not in ingress["metadata"].get("annotations", {}), name
        assert [tls["secretName"] for tls in ingress["spec"]["tls"]] == ["custom-ingress-cert"], name


GATED = [
    "hub",
    "dagster",
    "marimo",
    "quarto",
    "streamlit",
    "api",
    "duckdbUi",
    "marquez",
    "setup",
    "monitoring",
    "lakekeeper",
]


@pytest.mark.parametrize("gate", ["zitadel", "oauth2-proxy"])
@pytest.mark.parametrize("app", GATED)
def test_login_gate_is_mandatory(gate: str, app: str) -> None:
    """Any single app behind the gate needs Zitadel and oauth2-proxy."""
    others = tuple(f"{a}.enabled=false" for a in GATED if a != app)
    error = render_error("values.yaml", set_values=(*others, f"{app}.enabled=true", f"{gate}.enabled=false"))
    assert f"mandatory while {app} runs" in error


@pytest.mark.parametrize(
    ("values_files", "required"),
    [(("values.yaml",), True), (("values-prod.example.yaml",), True), (("values.yaml", "values-local.yaml"), False)],
)
def test_first_admin_must_change_password(values_files: tuple[str, ...], *, required: bool) -> None:
    """Every install forces the change at first login, except the local dev deploy."""
    config = find(render(*values_files), "ConfigMap", "srdp-zitadel-config-yaml")["data"]["zitadel-config-yaml"]
    assert yaml.safe_load(config)["FirstInstance"]["Org"]["Human"]["PasswordChangeRequired"] is required


@pytest.mark.parametrize(
    "values_files", [("values.yaml",), ("values-prod.example.yaml",), ("values.yaml", "values-local.yaml")]
)
def test_self_registration_is_off(values_files: tuple[str, ...]) -> None:
    """Every install creates its Zitadel instance without self-registration."""
    config = find(render(*values_files), "ConfigMap", "srdp-zitadel-config-yaml")["data"]["zitadel-config-yaml"]
    assert yaml.safe_load(config)["DefaultInstance"]["LoginPolicy"]["AllowRegister"] is False


def test_one_code_location_name_everywhere(local: list[Manifest]) -> None:
    """The chart, the Compose workspace and the API default name the same Dagster code location."""
    chart_name = yaml.safe_load((CHART_DIR / "values.yaml").read_text())["dagster"]["dagster-user-deployments"][
        "deployments"
    ][0]["name"]
    workspace = yaml.safe_load((REPO_ROOT / "config" / "dagster" / "workspace.yaml").read_text())
    api_env = pod_env(local, "Deployment", "api")
    assert workspace["load_from"][0]["grpc_server"]["location_name"] == chart_name
    assert api_env["DAGSTER_REPOSITORY_LOCATION"]["value"] == chart_name
    # The API needs its extras, so only this test skips without them.
    api_main = pytest.importorskip("srdp.api.main")
    assert chart_name == api_main.DAGSTER_REPOSITORY_LOCATION


# Flags that differ for a reason: the subchart's own ports and config file, oauth2-proxy
# defaults that Compose spells out, and values that Compose and the chart each fill in.
OAUTH2_PROXY_FLAGS_PER_TARGET = {
    "config",
    "https-address",
    "metrics-address",
    "cookie-expire",
    "cookie-name",
    "pass-authorization-header",
    "pass-host-header",
    "proxy-prefix",
    "cookie-domain",
    "whitelist-domain",
    "oidc-issuer-url",
    "extra-jwt-issuers",
}


def _flags(args: list[str]) -> dict[str, str]:
    """Map each ``--flag=value`` to its value, with ``true`` for a bare ``--flag``."""
    pairs = (arg.removeprefix("--").partition("=") for arg in args)
    return {name: value or "true" for name, _, value in pairs if name not in OAUTH2_PROXY_FLAGS_PER_TARGET}


def test_oauth2_proxy_flags_match_compose(local: list[Manifest]) -> None:
    """oauth2-proxy runs with the same flags on both targets, apart from the listed ones."""
    compose = yaml.safe_load((REPO_ROOT / "deploy" / "docker" / "docker-compose.yml").read_text())["services"]
    proxy = find(local, "Deployment", "srdp-oauth2-proxy")["spec"]["template"]["spec"]["containers"][0]

    assert _flags(proxy["args"]) == _flags(compose["oauth2-proxy"]["command"])
    assert "--extra-jwt-issuers=https://auth.srdp.localhost=$(OAUTH2_PROXY_CLIENT_ID)" in proxy["args"]
    assert "OAUTH2_PROXY_CLIENT_ID" in {env["name"] for env in proxy["env"]}


def test_sign_in_returns_to_the_page(local: list[Manifest]) -> None:
    """After sign-in the user lands on the page they asked for, on both targets."""
    routes = yaml.safe_load((REPO_ROOT / "config" / "traefik" / "dynamic" / "srdp.yml").read_text())

    assert routes["http"]["middlewares"]["zitadel-errors"]["errors"]["query"] == "/oauth2/sign_in?rd={url}"
    assert find(local, "Middleware", "oauth-errors")["spec"]["errors"]["query"] == "/oauth2/sign_in?rd={url}"


@pytest.mark.parametrize(
    ("compose", "chart"), [("zitadel-auth", "oauth-auth"), ("zitadel-auth-token", "oauth-auth-token")]
)
def test_identity_headers_match_compose(local: list[Manifest], compose: str, chart: str) -> None:
    """Traefik passes the same identity headers to the apps on both targets."""
    routes = yaml.safe_load((REPO_ROOT / "config" / "traefik" / "dynamic" / "srdp.yml").read_text())
    compose_headers = routes["http"]["middlewares"][compose]["forwardAuth"]["authResponseHeaders"]
    chart_headers = find(local, "Middleware", chart)["spec"]["forwardAuth"]["authResponseHeaders"]
    assert chart_headers == compose_headers


def test_only_the_api_gets_the_token(local: list[Manifest]) -> None:
    """The user's access token reaches the API and no other app, on both targets."""
    header = "X-Auth-Request-Access-Token"
    routes = yaml.safe_load((REPO_ROOT / "config" / "traefik" / "dynamic" / "srdp.yml").read_text())["http"]
    with_token = {
        name
        for name, m in routes["middlewares"].items()
        if header in m.get("forwardAuth", {}).get("authResponseHeaders", [])
    }
    compose = {name for name, r in routes["routers"].items() if with_token & set(r.get("middlewares", []))}
    chart = {
        m["metadata"]["name"]
        for m in local
        if m["kind"] == "Ingress"
        and "oauth-auth-token@"
        in m["metadata"].get("annotations", {}).get("traefik.ingress.kubernetes.io/router.middlewares", "")
    }
    assert compose == {"api"}
    assert chart == {"api-ingress"}


def test_gated_hosts_match_compose(local: list[Manifest]) -> None:
    """The OIDC step gets the same hosts behind the login on both targets."""
    routes = (REPO_ROOT / "config" / "traefik" / "dynamic" / "srdp.yml").read_text()
    ingress = find(local, "Ingress", "auth-routes-ingress")

    chart_hosts = {rule["host"] for rule in ingress["spec"]["rules"]}
    assert chart_hosts == set(compose_gated_hosts(routes, "srdp.localhost"))


PROJECT_REGISTRY = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["project_registry"]
OWN_REGISTRY_IMAGES = {"srdp-oeapi-api", "hr", "srdp-hr-dashboard", "srdp-platform-setup", "platform-hub"}


def chart_version() -> str:
    """Return the chart's version, which a release replaces with the platform version."""
    return yaml.safe_load((CHART_DIR / "Chart.yaml").read_text())["version"]


def test_project_images_come_from_project_registry() -> None:
    """With the platform and HR layers the project images come from ghcr.io/ceferonl, all others from ghcr.io/srdp-hub."""
    images = manifest_images(render("values.yaml", "values-platform.yaml", "values-hr.yaml"))
    own = [i for i in images if image_name(i) in OWN_REGISTRY_IMAGES]
    assert {image_name(i) for i in own} == OWN_REGISTRY_IMAGES
    assert all(i.startswith(f"{PROJECT_REGISTRY}/") for i in own), own
    # The chart's own images follow the chart version, the subchart image is pinned by a release.
    assert set(own) == {
        f"{PROJECT_REGISTRY}/srdp-oeapi-api:{chart_version()}",
        f"{PROJECT_REGISTRY}/srdp-hr-dashboard:{chart_version()}",
        f"{PROJECT_REGISTRY}/srdp-platform-setup:{chart_version()}",
        f"{PROJECT_REGISTRY}/hr:{chart_version()}",
        f"{PROJECT_REGISTRY}/hr:dev",
        f"{PROJECT_REGISTRY}/platform-hub:{chart_version()}",
    }
    others = [i for i in images if image_name(i) not in OWN_REGISTRY_IMAGES]
    assert not [i for i in others if i.startswith(f"{PROJECT_REGISTRY}/")]
    srdp = {image_name(i) for i in others if i.startswith(f"{PLATFORM_REGISTRY}/")}
    assert srdp >= {"dagster-webserver", "duckdb-ui", "cbs-example", "marimo"}


def setup_image(*values_files: str, set_values: tuple[str, ...] = ()) -> str:
    """Return the image of the srdp-setup Job."""
    job = find(render(*values_files, set_values=set_values), "Job", "srdp-setup")
    return job["spec"]["template"]["spec"]["containers"][0]["image"]


@pytest.mark.parametrize(
    "values_files", [("values.yaml",), ("values-prod.example.yaml",), EXTERNAL_POSTGRES_FILES], ids=str
)
def test_setup_job_runs_the_project_image(values_files: tuple[str, ...]) -> None:
    """The chart sets keys that only the setup image of this demo reads, so every layer uses it."""
    assert setup_image(*values_files) == f"{PROJECT_REGISTRY}/srdp-platform-setup:{chart_version()}"


def test_setup_image_tag_can_be_set() -> None:
    """A deploy from a checkout picks the setup image of a published release."""
    image = setup_image("values-prod.example.yaml", set_values=("setup.image.tag=0.1.0-rc.5",))
    assert image == f"{PROJECT_REGISTRY}/srdp-platform-setup:0.1.0-rc.5"


def test_kind_builds_and_loads_the_setup_image() -> None:
    """Kind never pulls, so the image of the setup Job is built and loaded."""
    recipe = (REPO_ROOT / "Justfile").read_text().split("\nkind-load-images:", 1)[1].split("\n\n", 1)[0]
    assert (
        "docker build -t {{project_registry}}/srdp-platform-setup:dev -f deploy/docker/srdp-setup.Dockerfile ."
        in recipe
    )
    assert "{{project_registry}}/srdp-platform-setup:dev" in recipe.split("kind load docker-image", 1)[1]


def test_kind_builds_and_loads_the_hub_image() -> None:
    """Kind never pulls, so the image of the start page is built and loaded."""
    recipe = (REPO_ROOT / "Justfile").read_text().split("\nkind-load-images:", 1)[1].split("\n\n", 1)[0]
    assert "docker build -t {{project_registry}}/platform-hub:dev -f services/hub/Dockerfile ." in recipe
    assert "{{project_registry}}/platform-hub:dev" in recipe.split("kind load docker-image", 1)[1]


def test_project_registry_matches_srdp_toml() -> None:
    """The chart default global.projectRegistry equals srdp.toml [deploy] project_registry."""
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text())
    assert values["global"]["projectRegistry"] == PROJECT_REGISTRY == "ghcr.io/ceferonl"


def test_project_image_follows_global_image_tag() -> None:
    """A local deploy with imageTag dev pulls dev, not the chart version."""
    images = manifest_images(
        render("values.yaml", "values-platform.yaml", "values-hr.yaml", set_values=("global.imageTag=dev",))
    )
    assert {i for i in images if image_name(i) in OWN_REGISTRY_IMAGES} == {
        f"{PROJECT_REGISTRY}/srdp-oeapi-api:dev",
        f"{PROJECT_REGISTRY}/srdp-hr-dashboard:dev",
        f"{PROJECT_REGISTRY}/srdp-platform-setup:dev",
        f"{PROJECT_REGISTRY}/hr:dev",
        f"{PROJECT_REGISTRY}/platform-hub:dev",
    }


@pytest.mark.parametrize("deployment", ["api", "streamlit"])
@pytest.mark.parametrize(
    ("values_files", "pull_policy"),
    [
        (("values.yaml", "values-platform.yaml", "values-hr.yaml"), "IfNotPresent"),
        (("values.yaml", "values-local.yaml", "values-platform.yaml", "values-hr.yaml"), "Never"),
    ],
)
def test_platform_overlay_keeps_pull_policy(deployment: str, values_files: tuple[str, ...], pull_policy: str) -> None:
    """The platform and HR layers leave the pull policy to the base and local layers."""
    manifest = find(render(*values_files), "Deployment", deployment)
    assert [c["imagePullPolicy"] for c in manifest["spec"]["template"]["spec"]["containers"]] == [pull_policy]


def test_streamlit_is_the_hr_report() -> None:
    """values-hr.yaml runs srdp-hr-dashboard with the reader key and behind the login."""
    manifests = render(
        "values.yaml", "values-local.yaml", "values-platform.yaml", "values-hr.yaml", "values-local-s3.yaml"
    )
    spec = find(manifests, "Deployment", "streamlit")["spec"]["template"]["spec"]
    assert image_name(spec["containers"][0]["image"]) == "srdp-hr-dashboard"
    refs = [ref for c in containers(spec) for ref in s3_key_refs(c.get("env", []))]
    assert {ref["name"] for ref in refs} == {READER_KEY}
    assert WRITER_KEY not in yaml.safe_dump(spec)
    env = pod_env(manifests, "Deployment", "streamlit")
    assert env["DUCKLAKE_PG_USER"]["value"] == "ducklake_reader"
    ingress = find(manifests, "Ingress", "streamlit-ingress")
    middlewares = ingress["metadata"]["annotations"]["traefik.ingress.kubernetes.io/router.middlewares"]
    assert "srdp-oauth-auth@kubernetescrd" in [name.strip() for name in middlewares.split(",")]


def test_image_cannot_be_platform_and_project() -> None:
    """An image with both platform and project set fails the render."""
    assert "both platform and project" in render_error(
        "values.yaml", "values-platform.yaml", "values-hr.yaml", set_values=("api.image.platform=true",)
    )


def test_packaged_chart_pins_platform_version(tmp_path: Path) -> None:
    """The release pins the subchart tag, helm package --version sets the chart tags, appVersion keeps SRDP's."""
    spec = importlib.util.spec_from_file_location("platform_release", REPO_ROOT / "scripts" / "platform_release.py")
    assert spec is not None
    assert spec.loader is not None
    platform_release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(platform_release)
    chart = tmp_path / "chart"
    shutil.copytree(CHART_DIR, chart)
    platform_release.pin_chart_tags(chart / "values-hr.yaml", "0.1.0-rc.1")
    packaged = tmp_path / "packaged"
    # Fixed argv, no shell: every argument comes from this test module.
    subprocess.run(  # noqa: S603
        ["helm", "package", str(chart), "--version", "0.1.0-rc.1", "--destination", str(packaged)],  # noqa: S607
        capture_output=True,
        check=True,
    )
    with tarfile.open(packaged / "srdp-chart-0.1.0-rc.1.tgz") as archive:
        archive.extractall(packaged, filter="data")
    images = manifest_images(
        render("values.yaml", "values-platform.yaml", "values-hr.yaml", chart=packaged / "srdp-chart")
    )
    own = [i for i in images if image_name(i) in OWN_REGISTRY_IMAGES]
    assert set(own) == {
        f"{PROJECT_REGISTRY}/srdp-oeapi-api:0.1.0-rc.1",
        f"{PROJECT_REGISTRY}/srdp-hr-dashboard:0.1.0-rc.1",
        f"{PROJECT_REGISTRY}/srdp-platform-setup:0.1.0-rc.1",
        f"{PROJECT_REGISTRY}/hr:0.1.0-rc.1",
        f"{PROJECT_REGISTRY}/platform-hub:0.1.0-rc.1",
    }
    assert f"{PLATFORM_REGISTRY}/duckdb-ui:{chart_app_version()}" in images


PLATFORM = ("values.yaml", "values-platform.yaml", "values-hr.yaml")


def test_hr_source_is_off_by_default(local: list[Manifest]) -> None:
    """Without the platform layer there is no hr database, password or seed Job."""
    toml = tomllib.loads(find(local, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert "hr" not in {d["name"] for d in toml["setup"]["databases"]}
    assert not [m for m in local if m["metadata"]["name"] == "hr-source-seed"]
    env = find(local, "Job", "srdp-setup")["spec"]["template"]["spec"]["containers"][0]["env"]
    assert "SETUP_PASSWORDS__HR" not in {e["name"] for e in env}


def test_hr_source_renders_with_platform_layer() -> None:
    """values-hr.yaml adds the hr target, its password and the seed Job."""
    manifests = render(*PLATFORM)
    toml = tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    hr = next(DatabaseTarget(**d) for d in toml["setup"]["databases"] if d["name"] == "hr")
    assert (hr.role, hr.reader_role, hr.ducklake_catalog) == ("hr", None, False)
    job = find(manifests, "Job", "srdp-setup")
    env = {e["name"]: e for e in job["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["SETUP_PASSWORDS__HR"]["valueFrom"]["secretKeyRef"] == {"name": "srdp-hr-source", "key": "password"}


def test_platform_layer_alone_has_no_hr() -> None:
    """values-platform.yaml turns on the OEAPI without a database, code location, job or dashboard of HR."""
    manifests = render("values.yaml", "values-platform.yaml")
    images = {image_name(i) for i in manifest_images(manifests)}
    assert images & OWN_REGISTRY_IMAGES == {"srdp-oeapi-api", "srdp-platform-setup", "platform-hub"}
    assert "OEAPI_ISSUER" in pod_env(manifests, "Deployment", "api")
    assert not {m["metadata"]["name"] for m in manifests} & {"hr-source-seed", "srdp-dagster-user-deployments-hr"}


def test_seed_job_reads_dsn_from_secret() -> None:
    """The seed Job builds HR_SOURCE_DSN from the Secret, after the password var."""
    job = find(render(*PLATFORM), "Job", "hr-source-seed")
    container = job["spec"]["template"]["spec"]["containers"][0]
    names = [e["name"] for e in container["env"]]
    assert names.index("HR_SOURCE_PASSWORD") < names.index("HR_SOURCE_DSN")
    dsn = next(e["value"] for e in container["env"] if e["name"] == "HR_SOURCE_DSN")
    assert dsn == "postgresql://hr:$(HR_SOURCE_PASSWORD)@db-postgresql:5432/hr"
    assert container["command"] == ["python", "-m", "seed", "init-if-empty"]
    assert job["metadata"]["annotations"]["helm.sh/hook-weight"] == "-9"
    setup = find(render(*PLATFORM), "Job", "srdp-setup")
    assert job["spec"]["activeDeadlineSeconds"] == setup["spec"]["activeDeadlineSeconds"]


def test_seed_job_adds_publication_when_enabled() -> None:
    """hrSource.cdcPublication=true gives init-if-empty as init container and cdc-publication as container."""
    manifests = render(*PLATFORM, set_values=("hrSource.cdcPublication=true",))
    spec = find(manifests, "Job", "hr-source-seed")["spec"]["template"]["spec"]
    (init,) = spec["initContainers"]
    (main,) = spec["containers"]
    assert init["command"] == ["python", "-m", "seed", "init-if-empty"]
    assert main["command"] == ["python", "-m", "seed", "cdc-publication"]
    assert init["name"] != main["name"]
    shared = ("image", "env", "volumeMounts", "securityContext")
    assert {key: init[key] for key in shared} == {key: main[key] for key in shared}


def test_seed_job_default_is_unchanged() -> None:
    """Without the value the seed Job runs only init-if-empty."""
    spec = find(render(*PLATFORM), "Job", "hr-source-seed")["spec"]["template"]["spec"]
    assert "initContainers" not in spec
    assert [c["command"] for c in spec["containers"]] == [["python", "-m", "seed", "init-if-empty"]]


def test_hr_source_needs_setup_job() -> None:
    """hrSource.enabled with setup.enabled=false fails, because nothing creates the hr database."""
    error = render_error(*PLATFORM, set_values=("setup.enabled=false",))
    assert "hrSource.enabled needs setup.enabled" in error


def test_hr_target_is_not_doubled() -> None:
    """A leaf that lists hr in setup.databases keeps one hr target (C17)."""
    base = yaml.safe_load((CHART_DIR / "values.yaml").read_text())["setup"]["databases"]
    hr = {"name": "hr", "role": "hr", "ducklake_catalog": False}
    manifests = render(*PLATFORM, set_json=(f"setup.databases={json.dumps([*base, hr])}",))
    toml = tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert [d["name"] for d in toml["setup"]["databases"]].count("hr") == 1


LOCAL_PLATFORM = (
    "values.yaml",
    "values-local.yaml",
    "values-platform.yaml",
    "values-hr.yaml",
    "values-local-platform.yaml",
    "values-local-hr.yaml",
)
OVHCLOUD_PLATFORM = ("values-prod.example.yaml", "values-platform.yaml", "values-hr.yaml", "values-ovhcloud-hr.yaml")
HR_LOCATION = "srdp-dagster-user-deployments-hr"


def test_demo_hr_is_off_by_default(local: list[Manifest]) -> None:
    """Without the platform layer only cbs-example is a code location."""
    assert not [m for m in local if m["metadata"]["name"] == HR_LOCATION]


@pytest.mark.parametrize(
    ("base", "platform"),
    [(("values.yaml",), PLATFORM), (("values.yaml", "values-local.yaml"), LOCAL_PLATFORM)],
)
def test_platform_layer_keeps_cbs_example(base: tuple[str, ...], platform: tuple[str, ...]) -> None:
    """The platform layer repeats the deployments list but leaves cbs-example as it was."""
    name = "srdp-dagster-user-deployments-cbs-example"
    assert find(render(*platform), "Deployment", name)["spec"] == find(render(*base), "Deployment", name)["spec"]


@pytest.mark.parametrize("files", [PLATFORM, LOCAL_PLATFORM, OVHCLOUD_PLATFORM])
def test_demo_hr_env_contract(files: tuple[str, ...]) -> None:
    """Hr gets the DSN after its password, the ODS writer and a dlt dir."""
    deployment = find(render(*files), "Deployment", HR_LOCATION)
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    env = {e["name"]: e for e in container["env"]}
    names = [e["name"] for e in container["env"]]
    assert names.index("HR_SOURCE_PASSWORD") < names.index("HR_SOURCE_DSN")
    host = "db-postgresql-primary" if files == OVHCLOUD_PLATFORM else "db-postgresql"
    assert env["HR_SOURCE_DSN"]["value"] == f"postgresql://hr:$(HR_SOURCE_PASSWORD)@{host}:5432/hr"
    assert env["ODS_PG_USER"]["value"] == "ods_writer"
    assert env["ODS_PG_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "srdp-ods-pg-writer"
    assert env["DLT_DATA_DIR"]["value"] == "/var/lib/dlt"
    assert env["MARQUEZ_URL"]["value"] == "http://marquez:5000"
    assert "/var/lib/dlt" in {m["mountPath"] for m in container["volumeMounts"]}
    args = container["args"]
    assert args[args.index("-m") + 1] == "etl.definitions"


@pytest.mark.parametrize("files", [PLATFORM, LOCAL_PLATFORM, OVHCLOUD_PLATFORM])
@pytest.mark.parametrize(
    ("set_values", "days"), [((), "7"), (("ducklakeMaintenance.retentionDays=30",), "30")], ids=["default", "set"]
)
def test_hr_code_gets_retention(files: tuple[str, ...], set_values: tuple[str, ...], days: str) -> None:
    """The HR code location reads the retention from the DuckLake ConfigMap, 7 days unless the values set it."""
    manifests = render(*files, set_values=set_values)
    container = find(manifests, "Deployment", HR_LOCATION)["spec"]["template"]["spec"]["containers"][0]
    assert {"configMapRef": {"name": "srdp-ducklake-storage"}} in container["envFrom"]
    storage = find(manifests, "ConfigMap", "srdp-ducklake-storage")["data"]
    assert storage["LAKE_MAINTENANCE_RETENTION_DAYS"] == days


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "week", "null"])
def test_bad_retention_fails_the_render(tmp_path: Path, value: str) -> None:
    """A retention below 1 or not a whole number fails, with --set and in a values file."""
    leaf = tmp_path / "leaf.yaml"
    leaf.write_text(f"ducklakeMaintenance: {{retentionDays: {value}}}\n")
    message = "ducklakeMaintenance.retentionDays must be a whole number of at least 1"
    assert message in render_error("values.yaml", str(leaf))
    assert message in render_error("values.yaml", set_values=(f"ducklakeMaintenance.retentionDays={value}",))


def test_retention_from_a_values_file(tmp_path: Path) -> None:
    """A whole number in a values file, which Helm reads as a float, renders without a fraction."""
    leaf = tmp_path / "leaf.yaml"
    leaf.write_text("ducklakeMaintenance: {retentionDays: 30}\n")
    storage = find(render("values.yaml", str(leaf)), "ConfigMap", "srdp-ducklake-storage")["data"]
    assert storage["LAKE_MAINTENANCE_RETENTION_DAYS"] == "30"


@pytest.mark.parametrize("files", [PLATFORM, LOCAL_PLATFORM, OVHCLOUD_PLATFORM, PADC_FILES])
def test_demo_hr_reaches_dagster_graphql(files: tuple[str, ...]) -> None:
    """Hr gets the GraphQL URL of the Dagster webserver in its namespace."""
    env = pod_env(render(*files), "Deployment", HR_LOCATION)
    assert env["CHECK_GRAPHQL_URL"]["value"] == "http://srdp-dagster-webserver:80/graphql"


def test_platform_secrets_are_in_secrets_toml() -> None:
    """Every Secret the kind platform stack reads is one just local-secrets creates."""
    refs = {ref for ref in _secret_refs(render(*LOCAL_PLATFORM)) if ref[0].startswith("srdp-")}
    assert refs <= GENERATED, refs - GENERATED


@pytest.mark.parametrize("files", [PLATFORM, LOCAL_PLATFORM, OVHCLOUD_PLATFORM])
def test_demo_hr_security_matches_cbs_example(files: tuple[str, ...]) -> None:
    """The hr pod and container run with the security context of cbs-example."""
    manifests = render(*files)
    cbs = find(manifests, "Deployment", "srdp-dagster-user-deployments-cbs-example")["spec"]["template"]["spec"]
    hr = find(manifests, "Deployment", HR_LOCATION)["spec"]["template"]["spec"]
    assert hr["securityContext"] == cbs["securityContext"]
    assert hr["containers"][0]["securityContext"] == cbs["containers"][0]["securityContext"]
    assert hr["containers"][0]["securityContext"]["readOnlyRootFilesystem"] is True


def test_ovhcloud_platform_mounts_no_ducklake_volume() -> None:
    """On pad B no pod and no run pod config names the ducklake-data volume."""
    manifests = render(*OVHCLOUD_PLATFORM)
    assert not [
        m for m in manifests if m["kind"] == "PersistentVolumeClaim" and m["metadata"]["name"] == "ducklake-data"
    ]
    for name, spec in pod_specs(manifests):
        assert "ducklake-data" not in claims(spec.get("volumes")), name
        mounts = {m["name"] for c in containers(spec) for m in c.get("volumeMounts", [])}
        assert "ducklake-data" not in mounts, name
    assert "ducklake-data" not in json.dumps(run_pod_k8s_config(manifests))
    hr = find(manifests, "Deployment", HR_LOCATION)["spec"]["template"]["spec"]["containers"][0]
    context = next(e["value"] for e in hr["env"] if e["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT")
    assert "ducklake-data" not in context


def test_ovhcloud_platform_uses_primary_host() -> None:
    """Every Postgres host in the platform pods on pad B is db-postgresql-primary."""
    manifests = render(*OVHCLOUD_PLATFORM)
    host_names = {"DUCKLAKE_PG_HOST", "ODS_PG_HOST", "PGHOST"}
    for name in (HR_LOCATION, "api"):
        spec = find(manifests, "Deployment", name)["spec"]["template"]["spec"]
        hosts = {e["value"] for c in containers(spec) for e in c.get("env", []) if e["name"] in host_names}
        assert hosts == {"db-postgresql-primary"}, name
    seed = find(manifests, "Job", "hr-source-seed")["spec"]["template"]["spec"]["containers"][0]
    dsn = next(e["value"] for e in seed["env"] if e["name"] == "HR_SOURCE_DSN")
    assert "@db-postgresql-primary:5432/hr" in dsn
    assert "db-postgresql:" not in json.dumps(manifests)


def test_ovhcloud_platform_keeps_prod_cbs_example() -> None:
    """The overlay leaves the cbs-example pod spec of the prod example as it was."""
    name = "srdp-dagster-user-deployments-cbs-example"
    overlay = find(render(*OVHCLOUD_PLATFORM), "Deployment", name)["spec"]
    assert overlay == find(render("values-prod.example.yaml"), "Deployment", name)["spec"]


def test_ovhcloud_platform_overlay_has_release_tag() -> None:
    """The hr tag line carries the platform-release-tag marker."""
    text = (CHART_DIR / "values-ovhcloud-hr.yaml").read_text()
    assert text.count("# platform-release-tag") == 1


def test_oeapi_env_is_off_by_default(local: list[Manifest]) -> None:
    """Without the platform layer the API has no OEAPI or ODS settings."""
    container = find(local, "Deployment", "api")["spec"]["template"]["spec"]["containers"][0]
    names = {e["name"] for e in container["env"]}
    assert not {n for n in names if n.startswith(("OEAPI_", "ODS_PG_"))}


def test_oeapi_env_with_platform_layer() -> None:
    """The OEAPI validates tokens of auth.<domain> and reads the ODS as reader."""
    spec = find(render(*PLATFORM), "Deployment", "api")["spec"]["template"]["spec"]
    env = {e["name"]: e for e in spec["containers"][0]["env"]}
    assert env["OEAPI_ISSUER"]["value"] == "https://auth.srdp.localhost"
    assert env["OEAPI_JWKS_URL"]["value"] == "https://auth.srdp.localhost/oauth/v2/keys"
    project_id = env["OEAPI_PROJECT_ID"]["valueFrom"]["configMapKeyRef"]
    assert project_id == {"name": "srdp-oeapi", "key": "project-id"}
    assert env["ODS_PG_USER"]["value"] == "ods_reader"
    assert env["ODS_PG_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "srdp-ods-pg-reader"
    assert "OEAPI_CA_BUNDLE" not in env
    assert "hostAliases" not in spec


def test_oeapi_kind_trusts_local_issuer() -> None:
    """On kind the API gets the mkcert CA and reaches auth.<domain> through Traefik."""
    spec = find(render(*LOCAL_PLATFORM), "Deployment", "api")["spec"]["template"]["spec"]
    env = {e["name"]: e for e in spec["containers"][0]["env"]}
    assert env["OEAPI_CA_BUNDLE"]["value"] == "/etc/oeapi-ca/ca.pem"
    assert {"name": "oeapi-ca", "configMap": {"name": "srdp-oeapi-ca"}} in spec["volumes"]
    mounts = spec["containers"][0]["volumeMounts"]
    assert {"name": "oeapi-ca", "mountPath": "/etc/oeapi-ca", "readOnly": True} in mounts
    assert spec["hostAliases"][0]["hostnames"] == ["auth.srdp.localhost"]


MIDDLEWARES = "traefik.ingress.kubernetes.io/router.middlewares"


def routes_without_login(manifests: list[Manifest]) -> set[tuple[str, str, str]]:
    """Return host, path and service of each Ingress path without a login middleware, except the login itself."""
    return {
        (rule["host"], path["path"], path["backend"]["service"]["name"])
        for m in manifests
        if m["kind"] == "Ingress" and "oauth-auth" not in m["metadata"].get("annotations", {}).get(MIDDLEWARES, "")
        for rule in m["spec"]["rules"]
        for path in rule["http"]["paths"]
        if path["backend"]["service"]["name"] != "srdp-oauth2-proxy"
    }


@pytest.mark.parametrize("files", [PLATFORM, LOCAL_PLATFORM])
def test_only_oeapi_paths_skip_login(files: tuple[str, ...]) -> None:
    """With the platform layer, only /persons and /organisations reach the API without the login."""
    assert routes_without_login(render(*files)) == {
        ("api.srdp.localhost", "/persons", "api"),
        ("api.srdp.localhost", "/organisations", "api"),
    }


@pytest.mark.parametrize(
    ("files", "set_values"),
    [(("values.yaml",), ()), (PLATFORM, ("api.oeapi.enabled=false",)), (PLATFORM, ("api.enabled=false",))],
)
def test_no_path_skips_login_without_oeapi(files: tuple[str, ...], set_values: tuple[str, ...]) -> None:
    """Without the OEAPI, every app path keeps the login."""
    assert routes_without_login(render(*files, set_values=set_values)) == set()


def test_other_api_paths_keep_login() -> None:
    """The API route for all other paths keeps the login middlewares with the platform layer."""
    ingress = find(render(*PLATFORM), "Ingress", "api-ingress")
    assert ingress["spec"]["ingressClassName"] == "srdp-traefik"
    assert [p["path"] for p in ingress["spec"]["rules"][0]["http"]["paths"]] == ["/"]
    middlewares = ingress["metadata"]["annotations"][MIDDLEWARES]
    assert middlewares == f"{NO_SLASH},srdp-oauth-errors@kubernetescrd,srdp-oauth-auth-token@kubernetescrd"


def test_oeapi_route_serves_tls() -> None:
    """The OEAPI route uses srdp-traefik with the local certificate, or the ACME resolver when one is set."""
    local_ingress = find(render(*PLATFORM), "Ingress", "api-oeapi-ingress")
    assert local_ingress["spec"]["ingressClassName"] == "srdp-traefik"
    assert local_ingress["spec"]["tls"] == [{"hosts": ["api.srdp.localhost"], "secretName": "custom-ingress-cert"}]
    acme = find(render(*PLATFORM, set_values=("global.certResolver=le",)), "Ingress", "api-oeapi-ingress")
    assert acme["metadata"]["annotations"][CERT_RESOLVER] == "le"
    assert acme["spec"]["tls"] == [{"hosts": ["api.srdp.localhost"]}]


EXTERNAL_TLS = (
    "zitadel-db.enabled=false",
    "global.postgresqlSslMode=verify-full",
    "global.postgresqlHost=pg.example.internal",
)
POSTGRES_CA_DIR = "/etc/srdp/postgres-ca"
PG_HOST_VARS = {"PGHOST", "DUCKLAKE_PG_HOST", "SETUP_PG_HOST"}


def tls_env_and_mount(spec: Manifest, container: Manifest) -> tuple[dict[str, str], dict[str, str]]:
    """Return the env values of one container and its mounts by volume name, checking the volume source."""
    volumes = {v["name"]: v for v in spec.get("volumes", [])}
    assert volumes["postgres-ca"]["secret"]["secretName"] == "postgres-ca", container["name"]
    env = {e["name"]: e.get("value", "") for e in container.get("env", [])}
    mounts = {m["name"]: m["mountPath"] for m in container.get("volumeMounts", [])}
    return env, mounts


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("Job", "srdp-setup"),
        ("Deployment", "marquez"),
        ("Deployment", "api"),
        ("Deployment", "marimo"),
        ("Deployment", "streamlit"),
        ("Deployment", "duckdb-ui"),
    ],
)
def test_chart_clients_verify_external_db(kind: str, name: str) -> None:
    """Every Postgres client the chart renders verifies the server with the CA from postgres-ca."""
    spec = find(render("values-prod.example.yaml", set_values=EXTERNAL_TLS), kind, name)["spec"]["template"]["spec"]
    matched = []
    for container in containers(spec):
        names = {e["name"] for e in container.get("env", [])}
        is_marquez_main = name == "marquez" and container["name"] == "marquez"
        if not (names & PG_HOST_VARS or is_marquez_main):
            continue
        matched.append(container["name"])
        env, mounts = tls_env_and_mount(spec, container)
        assert mounts["postgres-ca"] == POSTGRES_CA_DIR, container["name"]
        if not is_marquez_main:
            assert env["PGSSLMODE"] == "verify-full", container["name"]
            assert env["PGSSLROOTCERT"] == f"{POSTGRES_CA_DIR}/ca.crt", container["name"]
    assert matched
    if name == "srdp-setup":
        assert "srdp-setup" in matched


def test_marquez_jdbc_verifies_external_db() -> None:
    """Marquez's JDBC URL asks for verify-full with the mounted CA."""
    config = find(render("values-prod.example.yaml", set_values=EXTERNAL_TLS), "ConfigMap", "marquez-config")
    assert "sslmode=verify-full&sslrootcert=/etc/srdp/postgres-ca/ca.crt" in config["data"]["marquez.yml"]


def test_default_render_sets_no_sslmode(local: list[Manifest]) -> None:
    """Without postgresqlSslMode no chart container gets PGSSLMODE, so libpq keeps its default."""
    zitadel = {"srdp-zitadel", "srdp-zitadel-init", "srdp-zitadel-setup"}
    for name, spec in pod_specs(local):
        if name in zitadel:
            continue
        for container in containers(spec):
            assert "PGSSLMODE" not in {e["name"] for e in container.get("env", [])}, (name, container["name"])
        assert "postgres-ca" not in {v["name"] for v in spec.get("volumes", [])}, name


@pytest.mark.parametrize(
    ("kind", "name", "var"),
    [
        ("Job", "srdp-setup", "SETUP_PG_PORT"),
        ("Deployment", "marquez", "POSTGRES_PORT"),
        ("Deployment", "api", "DUCKLAKE_PG_PORT"),
        ("Deployment", "marimo", "DUCKLAKE_PG_PORT"),
        ("Deployment", "streamlit", "DUCKLAKE_PG_PORT"),
        ("Deployment", "duckdb-ui", "DUCKLAKE_PG_PORT"),
    ],
)
def test_chart_clients_use_postgres_port(kind: str, name: str, var: str) -> None:
    """global.postgresqlPort reaches the port variable of each chart client and its wait containers."""
    spec = find(
        render("values-prod.example.yaml", set_values=(*EXTERNAL_TLS, "global.postgresqlPort=20184")), kind, name
    )["spec"]["template"]["spec"]
    envs = [{e["name"]: e.get("value") for e in c.get("env", [])} for c in containers(spec)]
    assert any(env.get(var) == "20184" for env in envs)
    for env in envs:
        if "PGHOST" in env:
            assert env["PGPORT"] == "20184"


def test_setup_job_gets_setup_pg_database() -> None:
    """setup.pgDatabase reaches srdp-setup as SETUP_PG_DATABASE."""
    env = pod_env(render("values.yaml", set_values=("setup.pgDatabase=defaultdb",)), "Job", "srdp-setup")
    assert env["SETUP_PG_DATABASE"]["value"] == "defaultdb"


def test_kind_setup_job_keeps_database_postgres(local: list[Manifest]) -> None:
    """The kind render still sends srdp-setup to database postgres."""
    assert pod_env(local, "Job", "srdp-setup")["SETUP_PG_DATABASE"]["value"] == "postgres"


def test_setup_job_logs_in_as_setup_pg_user() -> None:
    """setup.pgUser reaches srdp-setup as SETUP_PG_USER."""
    env = pod_env(render("values.yaml", set_values=("setup.pgUser=avnadmin",)), "Job", "srdp-setup")
    assert env["SETUP_PG_USER"]["value"] == "avnadmin"


EXTERNAL_HOST = "CHANGE_ME_POSTGRES_HOST"
EXTERNAL_PORT = "20184"
PG_PORT_VARS = {"PGPORT", "DUCKLAKE_PG_PORT", "SETUP_PG_PORT"}
TLS_ENV_VARS = {"PGSSLMODE", "PGSSLROOTCERT"}
PORT_ENV_VARS = {"PGPORT", "DUCKLAKE_PG_PORT"}
# (kind, name, containers without a Postgres host variable that reach Postgres through dagster.yaml)
EXTERNAL_COMPONENTS = [
    ("Deployment", "srdp-zitadel", set()),
    ("Job", "srdp-zitadel-init", set()),
    ("Job", "srdp-zitadel-setup", set()),
    ("Deployment", "srdp-dagster-webserver", {"dagster"}),
    ("Deployment", "srdp-dagster-webserver-read-only", {"dagster"}),
    ("Deployment", "srdp-dagster-daemon", {"dagster"}),
    ("Deployment", DUCKLAKE_WRITER, set()),
    ("Job", "srdp-setup", set()),
    ("Deployment", "marquez", set()),
]


@pytest.fixture(scope="module")
def external() -> list[Manifest]:
    """Render the chart with the external Postgres overlay on the prod example."""
    return render("values.yaml", *EXTERNAL_POSTGRES_FILES)


def test_external_overlay_uses_defaultdb(external: list[Manifest]) -> None:
    """The external Postgres overlay points srdp-setup at defaultdb."""
    assert pod_env(external, "Job", "srdp-setup")["SETUP_PG_DATABASE"]["value"] == "defaultdb"


def ca_secret_behind(spec: Manifest, container: Manifest, cert_path: str) -> str:
    """Return the Secret of the volume that the container mounts at the directory of cert_path."""
    mounts = {m["mountPath"]: m["name"] for m in container.get("volumeMounts", [])}
    mount = mounts[str(Path(cert_path).parent)]
    return next(v for v in spec["volumes"] if v["name"] == mount)["secret"]["secretName"]


@pytest.mark.parametrize(("kind", "name", "mains"), EXTERNAL_COMPONENTS)
def test_external_postgres_verifies_every_client(
    external: list[Manifest], kind: str, name: str, mains: set[str]
) -> None:
    """With the overlay, every container that reaches Postgres uses verify-full and the CA of postgres-ca."""
    spec = find(external, kind, name)["spec"]["template"]["spec"]
    assert "db-postgresql" not in yaml.safe_dump(spec)
    matched = set()
    for container in containers(spec):
        env = {e["name"]: e for e in container.get("env", [])}
        if env.keys() & PG_HOST_VARS:
            assert {env[v]["value"] for v in PG_HOST_VARS & env.keys()} == {EXTERNAL_HOST}, container["name"]
            assert env["PGSSLMODE"]["value"] == "verify-full", container["name"]
            ports = {env[v]["value"] for v in PG_PORT_VARS & env.keys()}
            assert ports == {EXTERNAL_PORT}, container["name"]
            assert ca_secret_behind(spec, container, env["PGSSLROOTCERT"]["value"]) == "postgres-ca"
        elif container["name"] in mains or (name == "marquez" and container["name"] == "marquez"):
            assert ca_secret_behind(spec, container, f"{POSTGRES_CA_DIR}/ca.crt") == "postgres-ca"
        else:
            continue
        matched.add(container["name"])
    assert mains <= matched
    assert matched


def test_external_postgres_uses_no_default_port(external: list[Manifest]) -> None:
    """No Postgres client of the overlay render keeps port 5432, and Zitadel and Dagster get the overlay port."""
    for manifest in external:
        if manifest["kind"] in {"Deployment", "Job"}:
            for container in containers(manifest["spec"]["template"]["spec"]):
                for var in container.get("env", []):
                    if var["name"] in PG_PORT_VARS | {"POSTGRES_PORT"}:
                        assert var["value"] == EXTERNAL_PORT, (manifest["metadata"]["name"], var["name"])
    zitadel = yaml.safe_load(find(external, "ConfigMap", "srdp-zitadel-config-yaml")["data"]["zitadel-config-yaml"])
    assert zitadel["Database"]["Postgres"]["Port"] == int(EXTERNAL_PORT)
    config = yaml.safe_load(find(external, "ConfigMap", "srdp-dagster-instance")["data"]["dagster.yaml"])
    dbs = [
        s["config"]["postgres_db"]
        for s in config.values()
        if isinstance(s, dict) and "postgres_db" in s.get("config", {})
    ]
    assert {db["port"] for db in dbs} == {int(EXTERNAL_PORT)}
    assert f"{EXTERNAL_HOST}:{EXTERNAL_PORT}" in yaml.safe_dump(find(external, "Deployment", "srdp-zitadel"))
    for name in ("srdp-dagster-webserver", "srdp-dagster-daemon"):
        assert f"-p {EXTERNAL_PORT} " in yaml.safe_dump(find(external, "Deployment", name))


def test_external_postgres_dagster_storage_verifies(external: list[Manifest]) -> None:
    """Dagster's instance config connects with sslmode verify-full and the mounted CA."""
    config = yaml.safe_load(find(external, "ConfigMap", "srdp-dagster-instance")["data"]["dagster.yaml"])
    dbs = [
        section["config"]["postgres_db"]
        for section in config.values()
        if isinstance(section, dict) and "postgres_db" in section.get("config", {})
    ]
    assert len(dbs) == 3
    for db in dbs:
        assert db["hostname"] == EXTERNAL_HOST
        assert db["params"] == {"sslmode": "verify-full", "sslrootcert": f"{POSTGRES_CA_DIR}/ca.crt"}


def test_external_postgres_run_pods_get_the_ca(external: list[Manifest]) -> None:
    """Run pods inherit the CA mount and the TLS env of the code location."""
    k8s = run_pod_k8s_config(external)
    env = {e["name"]: e.get("value") for e in k8s["env"]}
    assert env["PGSSLMODE"] == "verify-full"
    assert env["PGSSLROOTCERT"] == f"{POSTGRES_CA_DIR}/ca.crt"
    assert env["DUCKLAKE_PG_HOST"] == EXTERNAL_HOST
    volumes = {v["name"]: v for v in k8s["volumes"]}
    assert volumes["postgres-ca"]["secret"]["secretName"] == "postgres-ca"
    assert {m["name"]: m["mountPath"] for m in k8s["volume_mounts"]}["postgres-ca"] == POSTGRES_CA_DIR


def test_external_postgres_zitadel_verifies(external: list[Manifest]) -> None:
    """Zitadel's database config asks for verify-full, with its root CA mounted from postgres-ca."""
    config = yaml.safe_load(find(external, "ConfigMap", "srdp-zitadel-config-yaml")["data"]["zitadel-config-yaml"])
    assert config["Database"]["Postgres"]["User"]["SSL"]["Mode"] == "verify-full"
    spec = find(external, "Deployment", "srdp-zitadel")["spec"]["template"]["spec"]
    zitadel = next(c for c in spec["containers"] if c["name"] == "zitadel")
    root_cert = {e["name"]: e.get("value") for e in zitadel["env"]}["ZITADEL_DATABASE_POSTGRES_USER_SSL_ROOTCERT"]
    assert ca_secret_behind(spec, zitadel, root_cert) == "postgres-ca"


@pytest.mark.parametrize(("kind", "name"), ZITADEL_PODS)
def test_external_postgres_zitadel_has_no_client_cert(external: list[Manifest], kind: str, name: str) -> None:
    """Zitadel verifies the server but sends no client certificate."""
    spec = find(external, kind, name)["spec"]["template"]["spec"]
    assert "zitadel-cert" not in yaml.safe_dump(spec)


def strip_tls(node: object) -> object:
    """Remove the TLS env, the CA mount and the CA volume (and lists left empty) from a tree, and put the prod host and port back."""
    if isinstance(node, dict):
        stripped = {k: strip_tls(v) for k, v in node.items()}
        return {k: v for k, v in stripped.items() if v != []}
    if isinstance(node, list):
        dropped = TLS_ENV_VARS | PORT_ENV_VARS | {"postgres-ca"}
        return [strip_tls(i) for i in node if not (isinstance(i, dict) and i.get("name") in dropped)]
    if isinstance(node, str):
        return (
            node.replace(f"{EXTERNAL_HOST}:{EXTERNAL_PORT}", "db-postgresql-primary:5432")
            .replace(f"-p {EXTERNAL_PORT} ", "-p 5432 ")
            .replace(EXTERNAL_HOST, "db-postgresql-primary")
        )
    return node


def pod_spec_without_context(manifests: list[Manifest], kind: str, name: str) -> Manifest:
    """Return a pod spec without the run pod context (it has its own test) and the server id hash."""
    spec = deepcopy(find(manifests, kind, name)["spec"]["template"]["spec"])
    for container in containers(spec):
        container["env"] = [
            e for e in container.get("env", []) if e["name"] != "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT"
        ]
        args = container.get("args", [])
        if "--fixed-server-id" in args:
            del args[args.index("--fixed-server-id") + 1]  # a hash of the values, so it differs by design
    return spec


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("Deployment", "srdp-dagster-webserver"),
        ("Deployment", "srdp-dagster-webserver-read-only"),
        ("Deployment", "srdp-dagster-daemon"),
        ("Deployment", DUCKLAKE_WRITER),
    ],
)
def test_external_overlay_copies_equal_prod(
    external: list[Manifest], prod_example: list[Manifest], kind: str, name: str
) -> None:
    """A Helm overlay replaces whole lists, so each copied list equals its source except host and TLS."""
    pod = pod_spec_without_context(external, kind, name)
    assert strip_tls(pod) == strip_tls(pod_spec_without_context(prod_example, kind, name))


def test_external_overlay_run_pod_equals_prod(external: list[Manifest], prod_example: list[Manifest]) -> None:
    """The run pods get the same config as in the prod example, except host and TLS."""
    assert strip_tls(run_pod_k8s_config(external)) == strip_tls(run_pod_k8s_config(prod_example))


@pytest.mark.parametrize(("kind", "name"), ZITADEL_PODS)
def test_external_overlay_zitadel_waits_equal_prod(
    external: list[Manifest], prod_example: list[Manifest], kind: str, name: str
) -> None:
    """The copied Zitadel init containers equal those of the prod example, except host and TLS."""
    copy = find(external, kind, name)["spec"]["template"]["spec"]["initContainers"]
    source = find(prod_example, kind, name)["spec"]["template"]["spec"]["initContainers"]
    assert strip_tls(copy) == strip_tls(source)


CLASS_ANNOTATION = "kubernetes.io/ingress.class"


def test_zitadel_route_has_class_annotation(local: list[Manifest]) -> None:
    """The Zitadel IngressRoute names the srdp-traefik class, so a second Traefik ignores it."""
    route = find(local, "IngressRoute", "zitadel-ingressroute")
    assert route["metadata"]["annotations"][CLASS_ANNOTATION] == "srdp-traefik"


def test_traefik_crd_provider_filters_class(local: list[Manifest]) -> None:
    """Traefik serves only IngressRoutes of its own class, as the annotation says."""
    args = find(local, "Deployment", "srdp-traefik")["spec"]["template"]["spec"]["containers"][0]["args"]
    assert "--providers.kubernetescrd.ingressclass=srdp-traefik" in [a.lower() for a in args]


def test_zitadel_route_extra_annotations() -> None:
    """Annotations from zitadelIngressRoute.annotations sit next to the class annotation."""
    manifests = render("values.yaml", set_values=(r"zitadelIngressRoute.annotations.example\.io/a=b",))
    annotations = find(manifests, "IngressRoute", "zitadel-ingressroute")["metadata"]["annotations"]
    assert annotations == {CLASS_ANNOTATION: "srdp-traefik", "example.io/a": "b"}


def test_setup_job_extra_password() -> None:
    """Each setup.extraPasswords item becomes a SETUP_PASSWORDS__<ROLE> env from its Secret."""
    manifests = render(
        "values.yaml",
        set_json=('setup.extraPasswords=[{"role": "uc3", "secret": "srdp-uc3", "key": "db-password"}]',),
    )
    env = find(manifests, "Job", "srdp-setup")["spec"]["template"]["spec"]["containers"][0]["env"]
    entry = next(e for e in env if e["name"] == "SETUP_PASSWORDS__UC3")
    assert entry["valueFrom"]["secretKeyRef"] == {"name": "srdp-uc3", "key": "db-password"}


def test_image_tag_drops_build_metadata(tmp_path: Path) -> None:
    """source-controller adds `+<generation>` to the chart version, and an image tag cannot hold a `+`."""
    subprocess.run(  # noqa: S603
        ["helm", "package", str(CHART_DIR), "--version", "0.1.0-rc.4+1", "--destination", str(tmp_path)],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    package = next(tmp_path.glob("srdp-*.tgz"))
    with tarfile.open(package) as archive:
        archive.extractall(tmp_path / "unpacked", filter="data")
    manifests = render(
        "values.yaml", "values-platform.yaml", "values-hr.yaml", chart=tmp_path / "unpacked" / "srdp-chart"
    )
    images = manifest_images(manifests)
    assert not [i for i in images if "+" in i], images
    assert next(i for i in images if image_name(i) == "srdp-oeapi-api").endswith(":0.1.0-rc.4")


def seed_job_container(manifests: list[Manifest]) -> Manifest:
    """Return the container of the hr-source seed Job."""
    return find(manifests, "Job", "hr-source-seed")["spec"]["template"]["spec"]["containers"][0]


def test_seed_job_uses_port_and_tls() -> None:
    """The seed Job connects to the configured port with the Postgres TLS settings and CA."""
    manifests = render(
        "values.yaml",
        "values-platform.yaml",
        "values-hr.yaml",
        set_values=("global.postgresqlPort=25432", "global.postgresqlSslMode=verify-full"),
    )
    container = seed_job_container(manifests)
    env = {e["name"]: e for e in container["env"]}
    assert ":25432/hr" in env["HR_SOURCE_DSN"]["value"]
    assert env["PGSSLMODE"]["value"] == "verify-full"
    assert "postgres-ca" in {m["name"] for m in container["volumeMounts"]}
    spec = find(manifests, "Job", "hr-source-seed")["spec"]["template"]["spec"]
    assert "postgres-ca" in {v["name"] for v in spec["volumes"]}


def test_seed_job_defaults_to_port_5432() -> None:
    """Without global.postgresqlPort the seed Job keeps port 5432 and sets no TLS env."""
    env = {
        e["name"]: e for e in seed_job_container(render("values.yaml", "values-platform.yaml", "values-hr.yaml"))["env"]
    }
    assert ":5432/hr" in env["HR_SOURCE_DSN"]["value"]
    assert "PGSSLMODE" not in env


def test_api_ods_port() -> None:
    """The API reads the ODS from the configured Postgres port."""
    manifests = render(
        "values.yaml", "values-platform.yaml", "values-hr.yaml", set_values=("global.postgresqlPort=25432",)
    )
    container = find(manifests, "Deployment", "api")["spec"]["template"]["spec"]["containers"][0]
    assert {e["name"]: e.get("value") for e in container["env"]}["ODS_PG_PORT"] == "25432"


@pytest.fixture(scope="module")
def padc() -> list[Manifest]:
    """Render the five layers of path C with the scalar paths that valuesFrom sets."""
    return render(*PADC_FILES, set_values=PADC_SCALARS)


def padc_pod_env(manifests: list[Manifest]) -> list[tuple[str, Manifest]]:
    """Return (workload name, env entry) for every container of every pod template."""
    entries = []
    for manifest in manifests:
        spec = manifest.get("spec", {}).get("template", {}).get("spec")
        if spec:
            entries += [(manifest["metadata"]["name"], e) for c in containers(spec) for e in c.get("env", [])]
    return entries


def test_padc_renders_no_db_postgresql(padc: list[Manifest]) -> None:
    """The render names no in-cluster Postgres and leaves no placeholder."""
    text = json.dumps(padc)
    assert "db-postgresql" not in text
    assert "CHANGE_ME" not in text


def test_padc_hosts_come_from_secret(padc: list[Manifest]) -> None:
    """Every Postgres host env is the host that valuesFrom sets or a key of srdp-chart-values."""
    hosts = [
        (w, e)
        for w, e in padc_pod_env(padc)
        if e["name"] in {"PGHOST", "DUCKLAKE_PG_HOST", "SRDP_PG_HOST", "ODS_PG_HOST"}
    ]
    assert {e["name"] for _, e in hosts} >= {"PGHOST", "DUCKLAKE_PG_HOST", "SRDP_PG_HOST", "ODS_PG_HOST"}
    secret = {"name": CHART_VALUES_NAME, "key": "postgres-host"}
    bad = [
        (w, e["name"])
        for w, e in hosts
        if e.get("value") != "pg.example.internal" and e.get("valueFrom", {}).get("secretKeyRef") != secret
    ]
    assert not bad


def test_padc_ports_come_from_secret(padc: list[Manifest]) -> None:
    """Every Postgres port env is the port that valuesFrom sets or a key of srdp-chart-values."""
    ports = [(w, e) for w, e in padc_pod_env(padc) if e["name"].endswith("PG_PORT") or e["name"] == "PGPORT"]
    assert {e["name"] for _, e in ports} >= {"PGPORT", "DUCKLAKE_PG_PORT", "SRDP_PG_PORT", "ODS_PG_PORT"}
    secret = {"name": CHART_VALUES_NAME, "key": "postgres-port"}
    bad = [
        (w, e["name"])
        for w, e in ports
        if e.get("value") != "25432" and e.get("valueFrom", {}).get("secretKeyRef") != secret
    ]
    assert not bad
    assert not [w for w, e in padc_pod_env(padc) if ":5432" in str(e.get("value", ""))]


def test_padc_setup_has_uc3(padc: list[Manifest]) -> None:
    """Setup creates database and role uc3 and reads its password from srdp-uc3."""
    toml = tomllib.loads(find(padc, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert {"name": "uc3", "role": "uc3", "ducklake_catalog": False}.items() <= next(
        d for d in toml["setup"]["databases"] if d["name"] == "uc3"
    ).items()
    env = pod_env(padc, "Job", "srdp-setup")
    assert secret_ref(env, "SETUP_PASSWORDS__UC3") == ("srdp-uc3", "db-password")


KAFKA_PREFIXES = {"HR_CDC_": "cdc-reader", "GOLD_EVENTS_": "publisher", "UC3_EVENTS_": "lineage"}


def hr_pod_spec(manifests: list[Manifest]) -> Manifest:
    """Return the pod spec of the hr code location."""
    return find(manifests, "Deployment", HR_LOCATION)["spec"]["template"]["spec"]


def test_padc_kafka_env_is_optional(padc: list[Manifest]) -> None:
    """Every env and volume of hr that reads a kafka- Secret has optional true."""
    spec = hr_pod_spec(padc)
    refs = [
        e["valueFrom"]["secretKeyRef"]
        for c in containers(spec)
        for e in c.get("env", [])
        if "secretKeyRef" in e.get("valueFrom", {})
    ]
    refs = [r for r in refs if r["name"].startswith("kafka-")]
    volumes = [v["secret"] for v in spec["volumes"] if v.get("secret", {}).get("secretName", "").startswith("kafka-")]
    assert {(r["name"], r["key"]) for r in refs} == {(f"kafka-{u}", "bootstrap") for u in KAFKA_PREFIXES.values()}
    assert {v["secretName"] for v in volumes} == {f"kafka-{u}" for u in KAFKA_PREFIXES.values()}
    assert all(item.get("optional") is True for item in [*refs, *volumes])


def test_padc_ssl_paths_match_mounts(padc: list[Manifest]) -> None:
    """Each SSL path of hr lies under the mount of the Secret of its Kafka user."""
    spec = hr_pod_spec(padc)
    env = pod_env(padc, "Deployment", HR_LOCATION)
    secrets = {v["name"]: v["secret"]["secretName"] for v in spec["volumes"] if "secret" in v}
    mounts = {m["mountPath"]: secrets.get(m["name"]) for m in spec["containers"][0]["volumeMounts"]}
    files = {"SSL_CA_LOCATION": "ca.crt", "SSL_CERTIFICATE_LOCATION": "client.crt", "SSL_KEY_LOCATION": "client.key"}
    for prefix, user in KAFKA_PREFIXES.items():
        assert env[f"{prefix}SECURITY_PROTOCOL"]["value"] == "SSL"
        assert secret_ref(env, f"{prefix}BOOTSTRAP_SERVERS") == (f"kafka-{user}", "bootstrap")
        assert mounts[f"/etc/kafka/{user}"] == f"kafka-{user}"
        for field, file in files.items():
            assert env[f"{prefix}{field}"]["value"] == f"/etc/kafka/{user}/{file}"


def test_padc_setup_creates_gravitee_db(padc: list[Manifest]) -> None:
    """The setup ConfigMap lists gravitee with role gravitee and its password from srdp-gravitee."""
    gravitee = next(d for d in setup_toml(padc)["databases"] if d["name"] == "gravitee")
    assert gravitee == {"name": "gravitee", "role": "gravitee", "ducklake_catalog": False}
    env = pod_env(padc, "Job", "srdp-setup")
    assert secret_ref(env, "SETUP_PASSWORDS__GRAVITEE") == ("srdp-gravitee", "db-password")


def test_uc3_lineage_uses_domain() -> None:
    """With global.domain dev.example the ConfigMap sets https://api.dev.example."""
    manifests = render(*PADC_FILES, set_values=(*PADC_SCALARS, "global.domain=dev.example"))
    assert find(manifests, "ConfigMap", "srdp-uc3-lineage")["data"] == {
        "UC3_SFTP_LINEAGE_NAMESPACE": "sftp://uc3-sftp-receiver:2222",
        "UC3_OEAPI_LINEAGE_NAMESPACE": "https://api.dev.example",
    }
    env_from = hr_pod_spec(manifests)["containers"][0]["envFrom"]
    assert {"configMapRef": {"name": "srdp-uc3-lineage"}} in env_from


def test_uc3_lineage_is_off_by_default(local: list[Manifest]) -> None:
    """Without the pad C layer the chart renders no srdp-uc3-lineage ConfigMap."""
    assert not [m for m in local if m["metadata"]["name"] == "srdp-uc3-lineage"]


def test_padc_no_zitadel_db(padc: list[Manifest]) -> None:
    """No in-cluster Postgres StatefulSet and no certificate Job."""
    assert not [m for m in padc if m["kind"] == "StatefulSet" and "postgresql" in m["metadata"]["name"]]
    assert not [m for m in padc if m["kind"] == "Job" and "certs" in m["metadata"]["name"]]


def test_padc_no_secret_in_layer() -> None:
    """The layer holds no literal value under a key named password, secret or token, apart from the Secret names of extraPasswords."""
    found = []

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str) and key in {"password", "secret", "token"} and "extraPasswords" not in path:
                    found.append(f"{path}.{key}")
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{path}[{i}]")

    walk(yaml.safe_load((CHART_DIR / "values-padc.yaml").read_text()), "")
    assert not found


def _user_deployments(values_file: str) -> list[Manifest]:
    values = yaml.safe_load((CHART_DIR / values_file).read_text())
    return values["dagster"]["dagster-user-deployments"]["deployments"]


def _replace_host(node: object) -> object:
    """Rename the single-node host db-postgresql to db-postgresql-primary in every string."""
    if isinstance(node, str):
        return re.sub(r"db-postgresql(?!-primary)", "db-postgresql-primary", node)
    if isinstance(node, list):
        return [_replace_host(item) for item in node]
    if isinstance(node, dict):
        return {key: _replace_host(value) for key, value in node.items()}
    return node


def test_ovhcloud_platform_hr_item_follows_values_hr() -> None:
    """The hr copy equals values-hr.yaml with the replicated host and no ducklake-data volume."""
    source = next(d for d in _user_deployments("values-hr.yaml") if d["name"] == "hr")
    copy = next(d for d in _user_deployments("values-ovhcloud-hr.yaml") if d["name"] == "hr")
    expected = deepcopy(_replace_host(source))
    expected["volumes"] = [v for v in expected["volumes"] if v["name"] != "ducklake-data"]
    expected["volumeMounts"] = [m for m in expected["volumeMounts"] if m["name"] != "ducklake-data"]
    expected.pop("initContainers")
    actual = deepcopy(copy)
    actual.pop("initContainers")
    assert actual == expected


def test_ovhcloud_platform_keeps_cbs_example_first() -> None:
    """The Justfile registry_args sets deployments[0], so cbs-example must stay first."""
    assert _user_deployments("values-ovhcloud-hr.yaml")[0]["name"] == "cbs-example"


# Azure test run (#345): the path C layers plus values-azure.yaml, rendered as `just azure-up` does.
AZURE_FILES = (*PADC_FILES, "values-azure.yaml")
AZURE_DOMAIN = "lake.example.test"
AZURE_PIP_NAME = "pip-example"
AZURE_PIP_GROUP = "rg-example"
AZURE_PIP_ANNOTATIONS = {
    "service.beta.kubernetes.io/azure-pip-name": AZURE_PIP_NAME,
    "service.beta.kubernetes.io/azure-load-balancer-resource-group": AZURE_PIP_GROUP,
}
AZURE_EXTERNALSECRETS = REPO_ROOT / "deploy" / "kubernetes" / "azure" / "externalsecrets.yaml"
# The S3 Secrets of the code locations on path C. A cloud with one writer key delivers them as aliases of that key.
S3_WRITER_ALIASES = {"srdp-ducklake-s3-cbs-example", "srdp-ducklake-s3-hr"}
AZURE_WRITER_SECRETS = {"srdp-ducklake-s3-writer", "srdp-ducklake-pg-writer", "srdp-postgres", *S3_WRITER_ALIASES}
AZURE_WRITERS = {"srdp-setup", CODE_LOCATION, HR_LOCATION}


def just_recipe_args(recipe: str, *args: str) -> tuple[str, ...]:
    """Run a Justfile recipe that prints helm args, and return them as argv."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [just, recipe, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return tuple(shlex.split(result.stdout))


def azure_helm_args() -> tuple[str, ...]:
    """Return the helm args that `just azure-up` passes besides the values files."""
    annotations = tuple(
        arg
        for key, value in AZURE_PIP_ANNOTATIONS.items()
        for arg in ("--set-string", "traefik.service.annotations." + key.replace(".", "\\.") + f"={value}")
    )
    return (
        *just_recipe_args("_azure-postgres-args", "pg.example.internal", "5432"),
        *just_recipe_args("_azure-domain-args", AZURE_DOMAIN),
        *annotations,
    )


@pytest.fixture(scope="module")
def azure() -> list[Manifest]:
    """Render the five Azure layers with the postgres, domain and public IP args."""
    return render(*AZURE_FILES, extra_args=azure_helm_args())


def _setup_env(manifests: list[Manifest]) -> dict[str, str | None]:
    """Return the literal env values of the srdp-setup Job."""
    job = next(m for m in manifests if m["kind"] == "Job" and m["metadata"]["name"] == "srdp-setup")
    return {item["name"]: item.get("value") for item in job["spec"]["template"]["spec"]["containers"][0]["env"]}


def test_azure_setup_grants_itself_new_roles(azure: list[Manifest]) -> None:
    """The admin of a Flexible Server is no superuser, so it needs SET on the roles it creates."""
    assert _setup_env(azure)["PGOPTIONS"] == "-c createrole_self_grant=set,inherit"


def test_setup_has_no_pgoptions_by_default() -> None:
    """Without setup.pgOptions the Job sets no PGOPTIONS."""
    assert "PGOPTIONS" not in _setup_env(render())


def _setup_pod(manifests: list[Manifest]) -> dict[str, Any]:
    """Return the pod spec of the srdp-setup Job."""
    return find(manifests, "Job", "srdp-setup")["spec"]["template"]["spec"]


def test_azure_owners_can_create_in_public(azure: list[Manifest]) -> None:
    """On Azure azure_pg_admin owns schema public, so template1 gives the database owner its rights before setup."""
    [grant] = _setup_pod(azure)["initContainers"]
    env = {item["name"]: item.get("value") for item in grant["env"]}
    assert env["TEMPLATE_SQL"] == "GRANT USAGE, CREATE ON SCHEMA public TO pg_database_owner"
    assert (env["PGHOST"], env["PGPORT"], env["PGUSER"]) == ("pg.example.internal", "5432", "platformadmin")
    assert env["PGSSLMODE"] == "verify-full"
    assert "postgres-ca" in {mount["name"] for mount in grant["volumeMounts"]}
    assert grant["image"] == next(image for image in compose_images() if split_image(image)[0] == "postgres")
    assert "seq 1 60" in grant["command"][-1]


def test_setup_leaves_template1_by_default() -> None:
    """Without setup.templateSql the Job has no init container."""
    assert "initContainers" not in _setup_pod(render())


def _secret_reads(node: object) -> set[tuple[str, bool]]:
    """Return (Secret name, optional) for every Secret a manifest reads, also in the run pod context of Dagster."""
    if isinstance(node, list):
        return set().union(*(_secret_reads(item) for item in node))
    if not isinstance(node, dict):
        return set()
    reads = {
        (node[key]["name"], node[key].get("optional", False)) for key in ("secretKeyRef", "secretRef") if key in node
    }
    if isinstance(node.get("secret"), dict):
        volume = node["secret"]
        reads.add((volume.get("secretName") or volume["name"], volume.get("optional", False)))
    if node.get("name") == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT" and "value" in node:
        reads |= _secret_reads(yaml.safe_load(node["value"]))
    return reads.union(*(_secret_reads(value) for value in node.values()))


def chart_made_secrets(manifests: list[Manifest]) -> set[str]:
    """Return the Secrets the chart renders or that one of its Jobs creates with kubectl."""
    rendered = {m["metadata"]["name"] for m in manifests if m["kind"] == "Secret"}
    jobs = yaml.safe_dump_all([m for m in manifests if m["kind"] == "Job"])
    return rendered | set(re.findall(r"kubectl .*create secret generic ([a-z0-9-]+)", jobs))


def azure_delivered_secrets() -> set[str]:
    """Return the target Secret names of the Azure ExternalSecrets."""
    docs = yaml.safe_load_all(AZURE_EXTERNALSECRETS.read_text())
    return {d["spec"]["target"]["name"] for d in docs if d and d["kind"] == "ExternalSecret"}


def test_azure_layers_read_only_delivered_secrets(azure: list[Manifest]) -> None:
    """Every Secret a pod needs comes from ESO, from azure-up (srdp-oauth2-proxy) or from the chart itself."""
    required = {name for name, optional in _secret_reads(azure) if not optional}
    assert required
    missing = required - azure_delivered_secrets() - {"srdp-oauth2-proxy"} - chart_made_secrets(azure)
    assert not missing, missing


def _secret_key_reads(node: object) -> set[tuple[str, str]]:
    """Return (Secret name, key) for every required secretKeyRef and Secret volume item, also in the Dagster run pod context."""
    if isinstance(node, list):
        return set().union(*(_secret_key_reads(item) for item in node))
    if not isinstance(node, dict):
        return set()
    reads = set()
    ref = node.get("secretKeyRef")
    if isinstance(ref, dict) and not ref.get("optional", False):
        reads.add((ref["name"], ref["key"]))
    volume = node.get("secret")
    if isinstance(volume, dict) and not volume.get("optional", False):
        name = volume.get("secretName") or volume["name"]
        reads |= {(name, item["key"]) for item in volume.get("items", [])}
    if node.get("name") == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT" and "value" in node:
        reads |= _secret_key_reads(yaml.safe_load(node["value"]))
    return reads.union(*(_secret_key_reads(value) for value in node.values()))


def azure_delivered_keys() -> dict[str, set[str]]:
    """Return the keys per Secret that Key Vault, secrets.tf and `just azure-up` deliver."""
    azure_dir = REPO_ROOT / "deploy" / "opentofu" / "azure"
    keys = {name: set(spec) for name, spec in json.loads((azure_dir / "keyvault-secrets.json").read_text()).items()}
    resources = re.findall(
        r'^resource "azurerm_key_vault_secret" "\w+" \{\n\s*name\s*=\s*"([^"]+)"(.*?)^\}',
        (azure_dir / "secrets.tf").read_text(),
        re.DOTALL | re.MULTILINE,
    )
    for name, body in resources:
        encoded = re.search(r"jsonencode\(\{(.*?)\}\)", body, re.DOTALL)
        assert encoded, name
        keys[name] = set(re.findall(r'^\s*"?([\w.-]+)"?[ \t]*=', encoded.group(1), re.MULTILINE))
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    recipe = subprocess.run(  # noqa: S603
        [just, "--show", "azure-up"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    keys["srdp-oauth2-proxy"] = set(re.findall(r"--from-(?:file|literal)=([\w-]+)=", recipe))
    return keys


def test_azure_layers_read_only_delivered_keys(azure: list[Manifest]) -> None:
    """Every key a pod reads from a delivered Secret is a key that Key Vault, secrets.tf or azure-up writes."""
    reads = {(name, key) for name, key in _secret_key_reads(azure) if name not in chart_made_secrets(azure)}
    assert reads
    delivered = azure_delivered_keys()
    assert delivered["srdp-postgres"]
    assert delivered["srdp-oauth2-proxy"]
    missing = {(name, key) for name, key in reads if key not in delivered.get(name, set())}
    assert not missing, missing


def test_azure_layers_store_ducklake_in_garage(azure: list[Manifest]) -> None:
    """DuckLake stores its data on S3 at the bundled Garage, under the prefix azure."""
    storage = find(azure, "ConfigMap", "srdp-ducklake-storage")["data"]
    assert storage["DUCKLAKE_STORAGE_BACKEND"] == "s3"
    assert storage["DUCKLAKE_S3_ENDPOINT"] == "garage:3900"
    assert storage["DUCKLAKE_S3_PREFIX"] == "azure"
    garage = find(azure, "Deployment", "garage")["spec"]["template"]["spec"]
    assert claims(garage["volumes"]) == {"garage-data"}
    assert find(azure, "PersistentVolumeClaim", "garage-data")


def test_azure_render_has_no_placeholder_domain(azure: list[Manifest]) -> None:
    """With the domain args, no placeholder host of the prod example is left."""
    text = yaml.safe_dump_all(azure)
    assert "LOAD_BALANCER_IP" not in text
    assert "nip.io" not in text
    assert f"auth.{AZURE_DOMAIN}" in text


@pytest.mark.parametrize(
    ("recipe", "args"),
    [
        ("_azure-domain-args", ("x'; touch pwned; '",)),
        ("_azure-postgres-args", ("x'; touch pwned; '", "5432")),
        ("_azure-postgres-args", ("pg.example.internal", "5432; id")),
    ],
)
def test_azure_args_reject_a_bad_value(recipe: str, args: tuple[str, ...]) -> None:
    """The recipe prints nothing for a value that is not a plain hostname or port, so eval stays safe."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [just, recipe, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert not result.stdout


def test_azure_traefik_service_has_pip_annotations(azure: list[Manifest]) -> None:
    """The Traefik Service names the public IP and its resource group as flat annotation keys."""
    annotations = find(azure, "Service", "srdp-traefik")["metadata"]["annotations"]
    assert AZURE_PIP_ANNOTATIONS.items() <= annotations.items()


def test_azure_apps_get_no_writer_secret(azure: list[Manifest]) -> None:
    """Only the Dagster code locations and srdp-setup read a writer Secret or the Postgres superuser."""
    readers = {
        m["metadata"]["name"]
        for m in azure
        if m["kind"] in {"Deployment", "Job", "StatefulSet"}
        and {name for name, _ in _secret_reads(m)} & AZURE_WRITER_SECRETS
    }
    assert readers == AZURE_WRITERS


def s3_secret_names(manifests: list[Manifest]) -> set[str]:
    """Return every S3 Secret a workload names, also an optional one and one in the Dagster run pod context."""
    workloads = [m for m in manifests if m["kind"] in WORKLOAD_KINDS]
    return set(re.findall(r"srdp-ducklake-s3-[a-z-]+", json.dumps(workloads)))


def test_azure_delivers_every_s3_secret(azure: list[Manifest]) -> None:
    """ESO delivers every S3 Secret a workload names, because a missing optional Secret leaves an empty key."""
    names = s3_secret_names(azure)
    assert names >= S3_WRITER_ALIASES
    assert names <= azure_delivered_secrets(), names - azure_delivered_secrets()


RESOURCE_KEYS = [(kind, unit) for kind in ("requests", "limits") for unit in ("cpu", "memory")]
# Turns the off-site backup on, with the lake on S3.
OFFSITE = (
    "offsiteBackup.enabled=true",
    "ducklakeStorage.backend=s3",
    "ducklakeStorage.s3.bucket=lake-example",
    "ducklakeStorage.s3.endpoint=s3.example.internal",
    "ducklakeStorage.s3.region=gra",
    "offsiteBackup.s3.bucket=backup-example",
    "offsiteBackup.s3.endpoint=s3.backup.example.internal",
    "offsiteBackup.s3.region=rbx",
)
RESOURCE_RENDERS = {
    **RENDERS,
    "offsite-backup": (("values.yaml",), OFFSITE),
    "quarto": (("values.yaml",), ("quarto.enabled=true",)),
    "platform-hr": (SCHEMA_LAYERS["platform-hr"], ()),
    "platform-hr-cdc": (SCHEMA_LAYERS["platform-hr"], ("hrSource.cdcPublication=true",)),
    "local-platform-hr": (SCHEMA_LAYERS["local-platform-hr"], ()),
    "ovhcloud-hr": (
        (
            "values.yaml",
            "values-prod.example.yaml",
            "values-platform.yaml",
            "values-hr.yaml",
            "values-ovhcloud-hr.yaml",
        ),
        (),
    ),
    "padc": (PADC_FILES, PADC_SCALARS),
    "padc-monitoring": (PADC_FILES, PADC_EXPORTER),
    "azure": (AZURE_FILES, PADC_SCALARS),
}


def missing_resources(container: Manifest) -> list[str]:
    """Return the requests and limits that a container does not set, such as limits.cpu."""
    resources = container.get("resources") or {}
    return [f"{kind}.{unit}" for kind, unit in RESOURCE_KEYS if not (resources.get(kind) or {}).get(unit)]


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_every_container_has_resources(case: str) -> None:
    """Every container and init container sets CPU and memory requests and limits."""
    values_files, set_values = RESOURCE_RENDERS[case]
    specs = workload_pod_specs(render(*values_files, set_values=set_values))
    missing = {
        f"{name}/{c['name']}": gaps for name, spec in specs for c in containers(spec) if (gaps := missing_resources(c))
    }
    assert missing == {}


def is_wait(container: Manifest) -> bool:
    """Tell whether an init container retries until another service answers."""
    name = container["name"]
    return name.startswith(("wait-for-", "init-user-deployment-")) or name in {"check-db-ready", "template-sql"}


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_every_wait_has_the_same_resources(case: str) -> None:
    """Every wait container, also of a subchart or a values layer, has waitContainers.resources."""
    values_files, set_values = RESOURCE_RENDERS[case]
    specs = workload_pod_specs(render(*values_files, set_values=set_values))
    expected = yaml.safe_load((CHART_DIR / "values.yaml").read_text())["waitContainers"]["resources"]
    waits = {
        f"{name}/{c['name']}": c.get("resources")
        for name, spec in specs
        for c in spec.get("initContainers", [])
        if is_wait(c)
    }
    assert waits
    assert {name: resources for name, resources in waits.items() if resources != expected} == {}


def test_missing_resources_names_the_gap() -> None:
    """A container without a CPU limit is reported, so the check above is not empty."""
    resources = {"requests": {"cpu": "10m", "memory": "32Mi"}, "limits": {"memory": "64Mi"}}
    assert missing_resources({"resources": resources}) == ["limits.cpu"]
    assert missing_resources({}) == ["requests.cpu", "requests.memory", "limits.cpu", "limits.memory"]


OVERRIDE_TARGETS = {
    "api": ("api.resources", "Deployment", "api", "api"),
    "replica": ("zitadel-db.readReplicas.resources", "StatefulSet", "db-postgresql-read", "postgresql"),
    "backup": (
        "zitadel-db.backup.cronjob.resources",
        "CronJob",
        "db-postgresql-primary-pgdumpall",
        "db-postgresql-primary-pgdumpall",
    ),
}


@pytest.mark.parametrize("target", OVERRIDE_TARGETS)
def test_one_limit_can_be_overridden(target: str) -> None:
    """An environment changes one memory limit and keeps the other three values."""
    key, kind, workload, container = OVERRIDE_TARGETS[target]

    def resources(*set_values: str) -> Manifest:
        manifests = render("values.yaml", set_values=("zitadel-db.architecture=replication", *set_values))
        [(_, spec)] = workload_pod_specs([find(manifests, kind, workload)])
        [match] = [c for c in spec["containers"] if c["name"] == container]
        return match["resources"]

    default = resources()
    expected = {**default, "limits": {**default["limits"], "memory": "2Gi"}}
    assert resources(f"{key}.limits.memory=2Gi") == expected


def run_contexts(manifests: list[Manifest]) -> list[tuple[str, Manifest]]:
    """Return (name, k8s container context) for every Dagster code location."""
    return [
        (name, json.loads(entry["value"])["k8s"])
        for name, spec in workload_pod_specs(manifests)
        for container in containers(spec)
        for entry in container.get("env", [])
        if entry["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT"
    ]


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_untagged_runs_get_the_base_run_limits(case: str) -> None:
    """A run without a dagster-k8s/config tag takes the resources of its code location."""
    values_files, set_values = RESOURCE_RENDERS[case]
    contexts = run_contexts(render(*values_files, set_values=set_values))
    assert contexts
    for name, k8s in contexts:
        assert k8s["resources"]["limits"] == BASE_RUN_K8S_CONFIG["container_config"]["resources"]["limits"], name


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_run_pod_init_containers_have_resources(case: str) -> None:
    """A quota rejects a run pod when one of its init containers has no resources."""
    values_files, set_values = RESOURCE_RENDERS[case]
    for name, k8s in run_contexts(render(*values_files, set_values=set_values)):
        inits = k8s["run_k8s_config"]["pod_spec_config"]["init_containers"]
        assert [c["name"] for c in inits if missing_resources(c)] == [], name


def marquez_container(manifests: list[Manifest]) -> Manifest:
    """Return the marquez container of the marquez Deployment."""
    [container] = find(manifests, "Deployment", "marquez")["spec"]["template"]["spec"]["containers"]
    return container


def env_value(container: Manifest, name: str) -> str | None:
    """Return the literal value of an env variable of a container."""
    return {entry["name"]: entry.get("value") for entry in container.get("env", [])}.get(name)


def heap_mib(java_opts: str) -> int:
    """Return the -Xmx of a JAVA_OPTS string in MiB, given in m or g."""
    [(amount, unit)] = re.findall(r"-Xmx(\d+)([mg])\b", java_opts)
    return int(amount) * (1024 if unit == "g" else 1)


def test_marquez_gets_its_java_opts() -> None:
    """JAVA_OPTS of marquez is marquez.javaOpts, also when an environment overrides it."""
    default = yaml.safe_load((CHART_DIR / "values.yaml").read_text())["marquez"]["javaOpts"]
    rendered = marquez_container(render("values.yaml"))
    overridden = marquez_container(render("values.yaml", set_values=("marquez.javaOpts=-Xmx256m",)))
    assert env_value(rendered, "JAVA_OPTS") == default
    assert env_value(overridden, "JAVA_OPTS") == "-Xmx256m"


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_marquez_heap_is_half_of_limit(case: str) -> None:
    """The Java heap of Marquez is at most half of its memory limit."""
    values_files, set_values = RESOURCE_RENDERS[case]
    container = marquez_container(render(*values_files, set_values=set_values))
    heap = heap_mib(env_value(container, "JAVA_OPTS") or "")
    assert heap * 2 <= memory_mib(container["resources"]["limits"]["memory"])


def cpu_millis(quantity: str) -> int:
    """Return a CPU quantity in millicores, given as millicores (250m) or whole cores (1)."""
    if quantity.endswith("m"):
        return int(quantity.removesuffix("m"))
    return int(quantity) * 1000


def memory_mib(quantity: str) -> int:
    """Return a memory quantity in MiB, given in Mi or Gi.

    Raises:
        ValueError: The quantity has another unit.
    """
    if quantity.endswith("Mi"):
        return int(quantity.removesuffix("Mi"))
    if quantity.endswith("Gi"):
        return int(quantity.removesuffix("Gi")) * 1024
    message = f"memory quantity without Mi or Gi: {quantity}"
    raise ValueError(message)


# Twice these requests (a rollout) plus three runs of 250m and 512Mi fit on the two b3-8 nodes of dev (4 vCPU, 16 GB).
DEV_CPU_MILLIS = 1500
DEV_MEMORY_MIB = 5000


def test_padc_requests_fit_dev(padc: list[Manifest]) -> None:
    """The requests of the Deployments on dev leave room on its nodes for a rollout and three runs."""
    main = [
        c["resources"]["requests"]
        for m in padc
        if m["kind"] == "Deployment"
        for c in m["spec"]["template"]["spec"]["containers"]
    ]
    assert sum(cpu_millis(r["cpu"]) for r in main) <= DEV_CPU_MILLIS
    assert sum(memory_mib(r["memory"]) for r in main) <= DEV_MEMORY_MIB


HUB_BASE = {"dagster", "marimo", "streamlit", "api", "duckdb", "marquez", "zitadel"}


def hub_environment(manifests: list[Manifest]) -> dict[str, str]:
    """Return the environment of the start page in the render."""
    return {name: variable["value"] for name, variable in pod_env(manifests, "Deployment", "hub").items()}


def test_hub_follows_the_enabled_apps(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the default values the start page gets the domain and every app that is on."""
    manifests = render("values.yaml")
    environment = hub_environment(manifests)

    assert hub_active(environment, monkeypatch) == HUB_BASE
    assert environment["HUB_DOMAIN"] == yaml.safe_load((CHART_DIR / "values.yaml").read_text())["global"]["domain"]


@pytest.mark.parametrize(
    ("setting", "component"),
    [("quarto.enabled=true", "quarto"), ("monitoring.enabled=true", "grafana"), ("hub.portal.enabled=true", "portal")],
)
def test_hub_shows_an_app_that_is_on(setting: str, component: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An app that a value turns on is on the start page."""
    environment = hub_environment(render("values.yaml", set_values=(setting,)))

    assert hub_active(environment, monkeypatch) == HUB_BASE | {component}


@pytest.mark.parametrize(
    ("setting", "component"),
    [
        ("dagster.enabled=false", "dagster"),
        ("marimo.enabled=false", "marimo"),
        ("streamlit.enabled=false", "streamlit"),
        ("api.enabled=false", "api"),
        ("marquez.enabled=false", "marquez"),
        ("duckdbUi.enabled=false", "duckdb"),
    ],
)
def test_hub_hides_an_app_that_is_off(setting: str, component: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An app that a value turns off is not on the start page."""
    environment = hub_environment(render("values.yaml", set_values=(setting,)))

    assert hub_active(environment, monkeypatch) == HUB_BASE - {component}


def test_hub_portal_is_off_by_default() -> None:
    """The chart cannot see the portal, so it is off until the operator says that it exists."""
    assert hub_environment(render("values.yaml"))["HUB_COMPONENTS__PORTAL"] == "false"


def test_hub_name_default_matches_the_code() -> None:
    """The chart default of hub.platformName equals the default of the hub."""
    values = yaml.safe_load((CHART_DIR / "values.yaml").read_text())

    assert values["hub"]["platformName"] == HubSettings.model_fields["name"].default


def test_hub_name_comes_from_the_values() -> None:
    """hub.platformName sets the name on the page."""
    manifests = render("values.yaml", set_values=("hub.platformName=Proef",))

    assert hub_environment(manifests)["HUB_NAME"] == "Proef"


def test_hub_is_ready_when_it_serves() -> None:
    """The hub gets traffic only when it answers on the port of its Service."""
    manifests = render("values.yaml")
    container = find(manifests, "Deployment", "hub")["spec"]["template"]["spec"]["containers"][0]
    port = find(manifests, "Service", "hub")["spec"]["ports"][0]["targetPort"]

    assert container["readinessProbe"]["httpGet"] == {"path": "/", "port": port}


def test_auth_only_stage_links_zitadel_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """The auth stage of production runs no app, so the start page links the accounts only."""
    # The example domain is a placeholder that the hub refuses.
    manifests = render(
        "values-prod.example.yaml",
        set_values=("global.domain=example.test",),
        extra_args=just_args("prod_auth_only_args"),
    )

    assert hub_active(hub_environment(manifests), monkeypatch) == {"zitadel"}


PADC_KEY_SECRETS = {
    "api": "srdp-ducklake-s3-api",
    "duckdb-ui": "srdp-ducklake-s3-duckdb-ui",
    "marimo": "srdp-ducklake-s3-marimo",
    "streamlit": "srdp-ducklake-s3-streamlit",
    CODE_LOCATION: "srdp-ducklake-s3-cbs-example",
    HR_LOCATION: "srdp-ducklake-s3-hr",
}


@pytest.mark.parametrize(("name", "secret"), PADC_KEY_SECRETS.items())
def test_padc_service_reads_only_its_s3_key(padc: list[Manifest], name: str, secret: str) -> None:
    """The wait container, the app and the run pods of a service name only its own S3 Secret."""
    spec = find(padc, "Deployment", name)["spec"]["template"]["spec"]
    assert set(re.findall(r"srdp-ducklake-s3-[a-z-]+", json.dumps(spec))) == {secret}


PADC_APP_IMAGES = {
    "api": "srdp-oeapi-api",
    "duckdb-ui": "duckdb-ui",
    "marimo": "marimo",
    "streamlit": "srdp-hr-dashboard",
}


@pytest.mark.parametrize(("app", "image"), PADC_APP_IMAGES.items())
def test_padc_app_images_match_layers(padc: list[Manifest], app: str, image: str) -> None:
    """The layer rights in storage-per-service fit these apps, so another app behind a service needs other layers there."""
    spec = find(padc, "Deployment", app)["spec"]["template"]["spec"]
    assert image_name(spec["containers"][0]["image"]) == image


def test_s3_key_secret_of_one_app(local_s3: list[Manifest]) -> None:
    """keySecrets.api moves the env and the wait container of api, and no other workload."""
    changed = render(
        "values.yaml",
        "values-local.yaml",
        "values-local-s3.yaml",
        set_values=("ducklakeStorage.s3.keySecrets.api=x",),
    )
    spec = find(changed, "Deployment", "api")["spec"]["template"]["spec"]
    assert {ref["name"] for ref in s3_key_refs(bucket_wait(spec)["env"])} == {"x"}
    assert {ref["name"] for ref in s3_key_refs(spec["containers"][0]["env"])} == {"x"}
    before = dict(pod_specs(local_s3))
    assert [name for name, other in pod_specs(changed) if other != before[name]] == ["api"]


@pytest.mark.parametrize("app", ["api", "duckdbUi", "marimo", "streamlit"])
def test_empty_s3_key_secret_fails_the_render(app: str) -> None:
    """An empty keySecrets entry stops the render instead of naming an empty Secret."""
    error = render_error("values.yaml", "values-local.yaml", set_values=(f"ducklakeStorage.s3.keySecrets.{app}=",))
    assert f"ducklakeStorage.s3.keySecrets.{app}" in error


def test_iceberg_ignores_empty_s3_key_secrets() -> None:
    """On Iceberg no app reads a DuckLake key, so empty keySecrets entries change nothing."""
    empty = tuple(f"ducklakeStorage.s3.keySecrets.{app}=" for app in ("api", "duckdbUi", "marimo", "streamlit"))
    manifests = render(*ICEBERG_FILES, set_values=(*ICEBERG_VALUES, *empty))
    assert manifests == render(*ICEBERG_FILES, set_values=ICEBERG_VALUES)
    assert s3_secret_names(manifests) == set()


OFFSITE_JOB = "srdp-offsite-backup"


def offsite_cronjobs(manifests: list[Manifest]) -> list[str]:
    """Return the names of the off-site backup CronJobs in a render."""
    return [m["metadata"]["name"] for m in manifests if m["kind"] == "CronJob" and m["metadata"]["name"] == OFFSITE_JOB]


def offsite_pod(*set_values: str) -> Manifest:
    """Return the pod spec of the off-site backup CronJob, rendered with OFFSITE and these values."""
    cronjob = find(render("values.yaml", set_values=(*OFFSITE, *set_values)), "CronJob", OFFSITE_JOB)
    return cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def test_offsite_backup_is_off_by_default() -> None:
    """The default render holds no off-site backup CronJob."""
    values_files, set_values = RENDERS["default"]
    assert offsite_cronjobs(render(*values_files, set_values=set_values)) == []


def test_offsite_backup_never_overlaps() -> None:
    """One run at a time, without retries, with a deadline that ends a run whose containers hang."""
    spec = find(render("values.yaml", set_values=OFFSITE), "CronJob", OFFSITE_JOB)["spec"]
    assert spec["concurrencyPolicy"] == "Forbid"
    assert spec["failedJobsHistoryLimit"] == 3
    assert spec["startingDeadlineSeconds"] == 3600
    job = spec["jobTemplate"]["spec"]
    assert job["backoffLimit"] == 0
    assert job["activeDeadlineSeconds"] == 7200
    assert job["template"]["spec"]["restartPolicy"] == "Never"


def test_offsite_backup_uses_reader_and_own_key() -> None:
    """`backup` reads with the reader roles and writes with its own key, only `dump` is the superuser."""
    refs = {c["name"]: {name for name, _ in _secret_refs(c)} for c in containers(offsite_pod())}
    assert refs == {
        "backup": {"srdp-ducklake-pg-reader", "srdp-ducklake-s3-reader", "srdp-backup-s3-writer"},
        "dump": {"srdp-postgres"},
    }


def test_offsite_containers_share_the_work_folder() -> None:
    """Both containers run as the pod's user on one work folder, and both get the Postgres CA with TLS on."""
    spec = offsite_pod("global.postgresqlSslMode=verify-full")
    assert spec["automountServiceAccountToken"] is False
    assert {"name": "work", "emptyDir": {"sizeLimit": "10Gi"}} in spec["volumes"]
    for container in containers(spec):
        assert "runAsUser" not in container["securityContext"], container["name"]
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
        assert mounts == {"work": "/work", "postgres-ca": "/etc/srdp/postgres-ca"}, container["name"]
        assert "PGSSLMODE" in {e["name"] for e in container["env"]}, container["name"]
    env = {c["name"]: {e["name"]: e.get("value") for e in c["env"]} for c in containers(spec)}
    assert env["backup"]["TMPDIR"] == env["dump"]["WORK_DIR"] == "/work"


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ("ducklakeStorage.backend=local", "ducklakeStorage.backend: s3"),
        ("zitadel-db.enabled=false", "zitadel-db.enabled: true"),
        ("offsiteBackup.s3.bucket=", "offsiteBackup.s3.bucket"),
        ("offsiteBackup.s3.bucket=lake-example", "offsiteBackup.s3.bucket must differ from ducklakeStorage.s3.bucket"),
        ("lakekeeper.s3.bucket=backup-example", "offsiteBackup.s3.bucket must differ from lakekeeper.s3.bucket"),
        ("offsiteBackup.s3.endpoint=", "offsiteBackup.s3.endpoint"),
        ("offsiteBackup.s3.region=", "offsiteBackup.s3.region"),
    ],
)
def test_offsite_backup_refuses(override: str, message: str) -> None:
    """A setup the backup cannot serve fails the render with a message that names the value."""
    assert message in render_error("values.yaml", set_values=(*OFFSITE, override))


@pytest.mark.parametrize("variable", ["prod_traefik_only_args", "prod_auth_only_args"])
def test_staged_rollout_turns_offsite_off(variable: str) -> None:
    """A staged rollout renders with a values file that turns the backup on."""
    manifests = render("values-prod.example.yaml", set_values=(*OFFSITE, *just_evaluate(variable)))
    assert offsite_cronjobs(manifests) == []


def run_with_fake_dumpall(
    command: list[str], work: Path, env: dict[str, str], dumpall_exit: int = 0, timeout: float = 30
) -> subprocess.CompletedProcess[str]:
    """Run a rendered command with a fake pg_dumpall in `work/bin`, which records its arguments and password in `work`."""
    bin_dir = work / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "pg_dumpall"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$@" > "{work}/args"\n'
        f'echo "$PGPASSWORD" > "{work}/password"\n'
        'for arg; do case $arg in --file=*) echo dump > "${arg#--file=}" ;; esac; done\n'
        f"exit {dumpall_exit}\n"
    )
    fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", **env}
    # The script comes from the chart of this repo.
    return subprocess.run(command, env=env, capture_output=True, text=True, check=False, timeout=timeout)  # noqa: S603


def run_dump_script(work: Path, dumpall_exit: int = 0, timeout: float = 30) -> subprocess.CompletedProcess[str]:
    """Run the rendered script of `dump` with `sh` on `work`."""
    [dump] = [c for c in offsite_pod()["containers"] if c["name"] == "dump"]
    return run_with_fake_dumpall(dump["command"], work, {"WORK_DIR": str(work)}, dumpall_exit, timeout)


def test_dump_script_waits_for_the_lock(tmp_path: Path) -> None:
    """Without `locked` or `stop` the script keeps waiting and dumps nothing."""
    with pytest.raises(subprocess.TimeoutExpired):
        run_dump_script(tmp_path, timeout=2)
    assert not (tmp_path / "args").exists()


def test_dump_script_stops_without_a_lock(tmp_path: Path) -> None:
    """A backup that ends before it holds the lock gives exit 1 and no dump."""
    (tmp_path / "stop").touch()
    assert run_dump_script(tmp_path).returncode == 1
    assert not (tmp_path / "args").exists()
    assert not (tmp_path / "dump.pgdump").exists()


def test_dump_script_hands_over_the_dump(tmp_path: Path) -> None:
    """A good dump is written aside and renamed to `dump.pgdump`."""
    (tmp_path / "locked").touch()
    result = run_dump_script(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "dump.pgdump").read_text() == "dump\n"
    assert not (tmp_path / "dump.part").exists()
    assert not (tmp_path / "dump.failed").exists()
    assert (tmp_path / "args").read_text().split() == [
        "--clean",
        "--if-exists",
        "--load-via-partition-root",
        "--quote-all-identifiers",
        "--no-password",
        f"--file={tmp_path}/dump.part",
    ]


def test_dump_script_reports_a_failed_dump(tmp_path: Path) -> None:
    """A failed pg_dumpall gives `dump.failed`, exit 1 and no `dump.pgdump`."""
    (tmp_path / "locked").touch()
    assert run_dump_script(tmp_path, dumpall_exit=1).returncode == 1
    assert (tmp_path / "dump.failed").exists()
    assert not (tmp_path / "dump.pgdump").exists()


LOCAL_BACKUP_JOB = "db-postgresql-primary-pgdumpall"
LOCAL_RETENTION = "zitadel-db.backup.cronjob.retentionDays"


def local_backup_cronjob() -> Manifest:
    """Return the CronJob of the subchart that dumps to the PVC."""
    manifests = render("values.yaml", set_values=("zitadel-db.architecture=replication",))
    return find(manifests, "CronJob", LOCAL_BACKUP_JOB)


def run_local_dump(work: Path, hostname: str = "pod-a", dumpall_exit: int = 0) -> subprocess.CompletedProcess[str]:
    """Run the rendered local dump script on `work/dumps`, with the clock at 2026-12-25 02:00:07."""
    if sys.platform != "linux":
        pytest.skip("the script runs in a Linux container and needs GNU date and timeout")
    [(_, spec)] = workload_pod_specs([local_backup_cronjob()])
    (work / "bin").mkdir(exist_ok=True)
    (work / "dumps").mkdir(exist_ok=True)
    clock = work / "bin" / "date"
    clock.write_text(f"#!/bin/sh\nexec {shutil.which('date')} -d '2026-12-25 02:00:07' \"$@\"\n")
    clock.chmod(0o755)
    (work / "postgres-password").write_text("example\n")
    env = {
        "PGDUMP_DIR": str(work / "dumps"),
        "PGPASSWORD_FILE": str(work / "postgres-password"),
        "HOSTNAME": hostname,
    }
    return run_with_fake_dumpall(spec["containers"][0]["command"], work, env, dumpall_exit)


def aged_file(folder: Path, name: str, days: int) -> Path:
    """Make a file in `folder` that was last written this many days ago."""
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text("old\n")
    written = time.time() - timedelta(days=days).total_seconds()
    os.utime(path, (written, written))
    return path


def test_local_dumps_have_unique_names(tmp_path: Path) -> None:
    """Two pods that dump in the same second give two files, both ending in `.pgdump`."""
    for hostname in ("pod-a", "pod-b"):
        result = run_local_dump(tmp_path, hostname)
        assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in (tmp_path / "dumps").iterdir()) == [
        "pg_dumpall-2026-12-25-02-00-07-pod-a.pgdump",
        "pg_dumpall-2026-12-25-02-00-07-pod-b.pgdump",
    ]
    assert (tmp_path / "args").read_text().split()[:-1] == [
        "--clean",
        "--if-exists",
        "--load-via-partition-root",
        "--quote-all-identifiers",
        "--no-password",
    ]


def test_old_local_dumps_are_deleted(tmp_path: Path) -> None:
    """A dump or part file of 15 days goes, one of 13 days and another file of 30 days stay."""
    dumps = tmp_path / "dumps"
    old = [aged_file(dumps, f"pg_dumpall-old.{suffix}", 15) for suffix in ("pgdump", "part")]
    kept = [aged_file(dumps, "pg_dumpall-recent.pgdump", 13), aged_file(dumps, "notes.txt", 30)]
    result = run_local_dump(tmp_path)
    assert result.returncode == 0, result.stderr
    assert [path.name for path in old if path.exists()] == []
    assert [path.name for path in kept if not path.exists()] == []


def test_failed_dump_keeps_old_dumps(tmp_path: Path) -> None:
    """A failed pg_dumpall gives an error, deletes no old dump and leaves no new file."""
    old = aged_file(tmp_path / "dumps", "pg_dumpall-old.pgdump", 15)
    assert run_local_dump(tmp_path, dumpall_exit=1).returncode != 0
    assert list((tmp_path / "dumps").iterdir()) == [old]


def test_local_dump_has_a_time_limit(tmp_path: Path) -> None:
    """A dump that `timeout` stops gives an error, deletes no old dump and leaves no new file."""
    old = aged_file(tmp_path / "dumps", "pg_dumpall-old.pgdump", 15)
    fake = tmp_path / "bin" / "timeout"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/limited"\nexit 124\n')
    fake.chmod(0o755)
    assert run_local_dump(tmp_path).returncode == 124
    assert (tmp_path / "limited").read_text().split()[:3] == ["3600", "pg_dumpall", "--clean"]
    assert list((tmp_path / "dumps").iterdir()) == [old]


def test_local_dump_gets_the_password(tmp_path: Path) -> None:
    """The password comes from the file of the Secret, and pg_dumpall gets it under the time limit."""
    result = run_local_dump(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "password").read_text() == "example\n"


@pytest.mark.parametrize("value", ["0", "-1", "0.5", "14d", "null", "99999999999999999999"])
def test_bad_local_retention_fails(tmp_path: Path, value: str) -> None:
    """A retention below 1 or not a whole number fails and names the value, with --set and in a values file."""
    leaf = tmp_path / "leaf.yaml"
    leaf.write_text(f"zitadel-db: {{backup: {{cronjob: {{retentionDays: {value}}}}}}}\n")
    message = "zitadel-db.backup.cronjob.retentionDays must be a whole number of at least 1, not "
    # Helm removes a null, and shows a large number of a values file with an exponent.
    shown = {"null": "<nil>"}.get(value, value)
    assert f"{message}{shown}" in render_error("values.yaml", set_values=(f"{LOCAL_RETENTION}={value}",))
    assert message in render_error("values.yaml", str(leaf))


@pytest.mark.parametrize("switch", ["zitadel-db.enabled=false", "zitadel-db.backup.enabled=false"])
def test_unused_local_retention_is_not_checked(switch: str) -> None:
    """Without the local dump, its retention does not stop the render."""
    assert render("values.yaml", set_values=(switch, f"{LOCAL_RETENTION}=0"))


@pytest.mark.parametrize(
    ("setting", "age"), [(None, "+13"), ("30", "+29"), ("14", "+13"), ('"14"', "+13"), ("1", "+0")]
)
def test_local_retention_reaches_find(tmp_path: Path, setting: str | None, age: str) -> None:
    """`find` gets one day less than the retention, which is 14 days unless a values file sets it."""
    leaf = tmp_path / "leaf.yaml"
    leaf.write_text(f"zitadel-db: {{backup: {{cronjob: {{retentionDays: {setting}}}}}}}\n" if setting else "{}\n")
    [(_, spec)] = workload_pod_specs([find(render("values.yaml", str(leaf)), "CronJob", "db-postgresql-pgdumpall")])
    assert re.findall(r"-mtime (\S+) -delete", spec["containers"][0]["command"][-1]) == [age]


def test_local_backup_never_overlaps() -> None:
    """The CronJob that dumps to the PVC runs one Job at a time."""
    assert local_backup_cronjob()["spec"]["concurrencyPolicy"] == "Forbid"


def test_ingresses_refuse_encoded_slash() -> None:
    """Every Ingress and IngressRoute refuses %2F first, except the Marquez UI."""
    manifests = render(*PLATFORM, set_values=("monitoring.enabled=true", "quarto.enabled=true"))
    first = {
        m["metadata"]["name"]: m["metadata"].get("annotations", {}).get(MIDDLEWARES, "").split(",")[0]
        for m in manifests
        if m["kind"] == "Ingress"
    }
    assert {name for name, middleware in first.items() if middleware != NO_SLASH} == {"marquez-ingress"}
    routes = [
        (m["metadata"]["name"], route)
        for m in manifests
        if m["kind"] == "IngressRoute"
        for route in m["spec"]["routes"]
    ]
    assert routes, "no IngressRoute in the render"
    assert not [name for name, r in routes if r.get("middlewares", [None])[0] != {"name": "no-encoded-slash"}]
    middleware = find(manifests, "Middleware", "no-encoded-slash")
    assert middleware["spec"] == {"encodedCharacters": {"allowEncodedSlash": False}}


@pytest.mark.parametrize("entrypoint", ["web", "websecure"])
def test_chart_entrypoints_refuse_encoded(local: list[Manifest], entrypoint: str) -> None:
    """The entrypoints refuse every encoded character but the slash, which the routes refuse."""
    args = find(local, "Deployment", "srdp-traefik")["spec"]["template"]["spec"]["containers"][0]["args"]
    prefix = f"--entryPoints.{entrypoint}.http.encodedCharacters.allowEncoded"
    options = dict(a.removeprefix(prefix).split("=") for a in args if a.startswith(prefix))
    assert options.pop("Slash") == "true"
    assert options == dict.fromkeys(
        ("BackSlash", "NullCharacter", "Semicolon", "Percent", "QuestionMark", "Hash"), "false"
    )


def test_old_cert_resolver_key_fails(schema_chart: Path) -> None:
    """The subchart schema refuses traefik.certResolver, so an old values file cannot lose its certificates."""
    assert "certResolver" in schema_error(schema_chart, set_values=("traefik.certResolver=le",))


def test_traefik_crd_knows_encoded_chars() -> None:
    """The Middleware CRD of the subchart has the field, or the API server drops it."""
    args = ["helm", "show", "crds", str(CHART_DIR)]
    # Fixed argv, no shell: every argument comes from this test module.
    crds = subprocess.run(args, capture_output=True, text=True, check=True)  # noqa: S603
    assert "encodedCharacters:" in crds.stdout


def test_helm_recipes_apply_traefik_crds() -> None:
    """Helm never upgrades CRDs, so each deploy recipe applies them before the release."""
    text = (REPO_ROOT / "Justfile").read_text()
    recipes = [r for r in re.split(r"\n(?=\S)", text) if re.search(r"helm upgrade (--install )?srdp ", r)]
    assert recipes
    for recipe in recipes:
        calls = re.search(r"_traefik-crds", recipe)
        assert calls, recipe
        assert calls.start() < re.search(r"helm upgrade (--install )?srdp ", recipe).start(), recipe
