# SPDX-License-Identifier: MPL-2.0
"""Render the chart on Iceberg and check Lakekeeper, OpenFGA and the clients of the lake."""

import json
import os
import re
import shutil
import subprocess
import tomllib
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.deploy.test_chart import (
    CATALOG_APPS,
    CHART_DIR,
    CODE_LOCATION,
    HR_LOCATION,
    ICEBERG_FILES,
    ICEBERG_VALUES,
    OFFSITE,
    Manifest,
    containers,
    find,
    just_evaluate,
    pod_specs,
    render,
)
from tests.setup.test_lake_locations import OVERLAPPING, SEPARATE

from srdp.backup.__main__ import build_plan
from srdp.backup.settings import BackupSettings
from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup.lake_locations import LakeLocations, check_lake_locations
from srdp.setup.lakekeeper import LakekeeperInitSettings

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

PROJECT_ID = "405432919381773573"
ISSUER = "https://auth.srdp.localhost"
CA_FILE = "/etc/srdp/iceberg-ca/ca.pem"
PLACE = ("bucket", "prefix")
# DuckLake and the Iceberg warehouse of the test values share one bucket.
SEPARATE_PREFIX = "ducklakeStorage.s3.prefix=ducklake"
CODE_LOCATIONS = (CODE_LOCATION, HR_LOCATION)
CLIENTS = {**dict.fromkeys(CATALOG_APPS, "reader"), **dict.fromkeys(CODE_LOCATIONS, "writer")}
WAIT = "wait-for-lakekeeper-init"
APPS, DAGSTER = set(CATALOG_APPS), set(CODE_LOCATIONS)
# Every Secret key of this feature, with the only workloads that may read it.
HOLDERS = {
    ("srdp-lakekeeper", "db-password"): {"srdp-setup", "lakekeeper"},
    ("srdp-lakekeeper", "encryption-key"): {"lakekeeper"},
    ("srdp-lakekeeper", "s3-key-id"): {"lakekeeper-init"},
    ("srdp-lakekeeper", "s3-secret"): {"lakekeeper-init"},
    ("srdp-openfga", "db-password"): {"srdp-setup", "openfga"},
    ("srdp-openfga", "preshared-key"): {"openfga", "lakekeeper"},
    ("srdp-lakekeeper-admin", "client-id"): {"lakekeeper-init"},
    ("srdp-lakekeeper-admin", "client-secret"): {"lakekeeper-init"},
    ("srdp-lakekeeper-writer", "client-id"): DAGSTER,
    ("srdp-lakekeeper-writer", "client-secret"): DAGSTER,
    ("srdp-lakekeeper-writer", "user-id"): {"lakekeeper-init"},
    ("srdp-lakekeeper-reader", "client-id"): APPS,
    ("srdp-lakekeeper-reader", "client-secret"): APPS,
    ("srdp-lakekeeper-reader", "user-id"): {"lakekeeper-init"},
    ("srdp-iceberg-s3-writer", "key-id"): DAGSTER,
    ("srdp-iceberg-s3-writer", "secret"): DAGSTER,
    ("srdp-iceberg-s3-reader", "key-id"): APPS,
    ("srdp-iceberg-s3-reader", "secret"): APPS,
}
GARAGE_KEYS = {
    ("srdp-lakekeeper", "s3-key-id"),
    ("srdp-lakekeeper", "s3-secret"),
    ("srdp-iceberg-s3-writer", "key-id"),
    ("srdp-iceberg-s3-writer", "secret"),
    ("srdp-iceberg-s3-reader", "key-id"),
    ("srdp-iceberg-s3-reader", "secret"),
}


def render_iceberg(*set_values: str) -> list[Manifest]:
    """Render the chart with HR on Iceberg and an external S3."""
    return render(*ICEBERG_FILES, set_values=(*ICEBERG_VALUES, *set_values))


@pytest.fixture(scope="module")
def iceberg() -> list[Manifest]:
    """The chart with HR on Iceberg and an external S3."""
    return render_iceberg()


def pod(manifests: list[Manifest], name: str) -> Manifest:
    """Return the pod spec of one Deployment or Job."""
    [spec] = [spec for workload, spec in pod_specs(manifests) if workload == name]
    return spec


def container_env(manifests: list[Manifest], container: Manifest) -> dict[str, str]:
    """Return what a container sees, with each Secret key as '<secret>/<key>'. As in Kubernetes, env wins over envFrom."""
    env: dict[str, str] = {}
    names = {m["metadata"]["name"] for m in manifests if m["kind"] == "ConfigMap"}
    for source in container.get("envFrom") or []:
        # The Dagster subchart adds an optional Secret for Celery, which the chart does not use.
        name = source.get("configMapRef", {}).get("name")
        if name in names:
            env |= find(manifests, "ConfigMap", name).get("data") or {}
    for entry in container.get("env") or []:
        ref = entry.get("valueFrom", {}).get("secretKeyRef")
        env[entry["name"]] = f"{ref['name']}/{ref['key']}" if ref else entry.get("value", "")
    return env


def main_env(manifests: list[Manifest], name: str) -> dict[str, str]:
    """Return what the main container of a workload sees."""
    return container_env(manifests, pod(manifests, name)["containers"][0])


def use_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """Give this process this environment, without any lake setting of the host."""
    for name in os.environ:
        if name.startswith(("DUCKLAKE_", "ICEBERG_", "LAKE_", "LAKEKEEPER_")):
            monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)


def render_error(set_values: tuple[str, ...], files: tuple[str, ...] = ICEBERG_FILES) -> str:
    """Render the chart, expect it to fail, and return Helm's error output."""
    with pytest.raises(subprocess.CalledProcessError) as exc:
        render(*files, set_values=set_values)
    return exc.value.stderr


def test_chart_default_renders_no_lakekeeper() -> None:
    """The default values render no Lakekeeper or OpenFGA object, and no setting of Iceberg."""
    manifests = render("values.yaml")
    names = {m["metadata"]["name"] for m in manifests}
    assert not {name for name in names if "lakekeeper" in name or "openfga" in name}
    text = json.dumps([m for m in manifests if m["metadata"]["name"] != "srdp-setup-config"])
    assert not re.findall(r"LAKE_FORMAT|ICEBERG_\w+|LAKEKEEPER_\w+", text)


def test_chart_validate_refuses_iceberg_without_lakekeeper() -> None:
    """lake.format=iceberg with lakekeeper.enabled=false fails to render."""
    error = render_error(("lake.format=iceberg",), files=("values.yaml",))
    assert "lake.format is iceberg, which needs lakekeeper.enabled: true" in error


def test_chart_refuses_an_unknown_format() -> None:
    """A typing error in lake.format does not fall back to DuckLake."""
    error = render_error(("lake.format=delta",), files=("values.yaml",))
    assert "lake.format is 'delta', use ducklake or iceberg" in error


@pytest.mark.parametrize("setting", ["bucket", "endpoint", "region"])
def test_chart_refuses_iceberg_without_s3(setting: str) -> None:
    """Each S3 setting without a value fails to render, by its own name."""
    error = render_error((*ICEBERG_VALUES, f"lakekeeper.s3.{setting}="))
    assert f"lakekeeper.enabled needs lakekeeper.s3.{setting}" in error


def shared_values(case: tuple[str, ...]) -> tuple[str, ...]:
    """Return the values of a chart with DuckLake on S3 and these places: bucket and prefix of DuckLake and Iceberg."""
    names = ("ducklakeStorage.s3.bucket", "ducklakeStorage.s3.prefix", "lakekeeper.s3.bucket", "lakekeeper.s3.prefix")
    external = ("backend=s3", "s3.endpoint=s3.example.test", "s3.region=gra", "s3.urlStyle=path")
    return (
        *(f"ducklakeStorage.{value}" for value in external),
        *(f"{name}={value}" for name, value in zip(names, case, strict=True)),
    )


@pytest.mark.parametrize("case", OVERLAPPING)
def test_chart_refuses_overlapping_places(case: tuple[str, ...]) -> None:
    """The chart refuses the same places as srdp-setup, and names the values of both."""
    error = render_error((*ICEBERG_VALUES, *shared_values(case)))
    assert "another bucket or prefix" in error
    assert all(f"{table}.{part}" in error for table in ("ducklakeStorage.s3", "lakekeeper.s3") for part in PLACE)


@pytest.mark.parametrize(
    ("files", "values"),
    [(ICEBERG_FILES, (*ICEBERG_VALUES, "lake.format=ducklake")), (("values.yaml",), ())],
    ids=["lakekeeper-on", "lakekeeper-off"],
)
def test_chart_refuses_overlap_on_ducklake(files: tuple[str, ...], values: tuple[str, ...]) -> None:
    """The clients on DuckLake can still delete the files of a configured warehouse."""
    assert "another bucket or prefix" in render_error((*values, *shared_values(OVERLAPPING[0])), files=files)


@pytest.mark.parametrize("case", SEPARATE)
def test_chart_allows_separate_places(monkeypatch: pytest.MonkeyPatch, case: tuple[str, ...]) -> None:
    """Separate places render, and srdp-setup in the chart sees both and agrees."""
    use_env(monkeypatch, main_env(render_iceberg(*shared_values(case)), "srdp-setup"))

    locations = LakeLocations()
    check_lake_locations(locations)

    assert locations.ducklake == case[:2]
    assert locations.iceberg == case[2:]


def test_chart_refuses_offsite_backup() -> None:
    """The off-site backup does not render on Iceberg, and the message names both values."""
    error = render_error((*ICEBERG_VALUES, *OFFSITE, SEPARATE_PREFIX))
    assert "offsiteBackup.enabled needs lake.format: ducklake" in error


def test_offsite_backup_beside_lakekeeper(monkeypatch: pytest.MonkeyPatch) -> None:
    """With Lakekeeper on and `lake.format: ducklake`, the env of the job gives a plan for DuckLake."""
    manifests = render_iceberg(*OFFSITE, SEPARATE_PREFIX, "lake.format=ducklake")
    cronjob = find(manifests, "CronJob", "srdp-offsite-backup")
    [backup, _dump] = containers(cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"])
    env = container_env(manifests, backup)
    assert env["LAKE_FORMAT"] == "ducklake"
    use_env(monkeypatch, env)
    plan = build_plan(BackupSettings())
    assert plan.catalog.format == "ducklake"
    assert plan.data_path == "s3://lake-example/ducklake/"


@pytest.mark.parametrize("prefixes", [("2024", "2024"), ("null", "2024"), ("2024", "null"), ("null", "null")])
def test_chart_refuses_overlap_of_odd_prefixes(prefixes: tuple[str, str]) -> None:
    """A number counts as its text and null as the whole bucket, so the message is the one for an overlap."""
    ducklake, iceberg = prefixes
    error = render_error((*ICEBERG_VALUES, *shared_values(("lake", ducklake, "lake", iceberg))))
    assert "another bucket or prefix" in error


@pytest.mark.parametrize(
    ("case", "seen"),
    [
        (("lake", "2024", "lake", "2025"), (("lake", "2024"), ("lake", "2025"))),
        (("lake", "0", "lake", "1"), (("lake", "0"), ("lake", "1"))),
        (("lake", "null", "other", "null"), (("lake", ""), ("other", ""))),
        (("lake", "a", "2024", "a"), (("lake", "a"), ("2024", "a"))),
    ],
)
def test_setup_reads_odd_prefixes_like_the_chart(
    monkeypatch: pytest.MonkeyPatch, case: tuple[str, ...], seen: tuple[tuple[str, str], ...]
) -> None:
    """A prefix that is a number or null renders, and srdp-setup gets the place that the chart compared."""
    use_env(monkeypatch, main_env(render_iceberg(*shared_values(case)), "srdp-setup"))

    locations = LakeLocations()
    check_lake_locations(locations)

    assert (locations.ducklake, locations.iceberg) == seen


def test_setup_sees_a_warehouse_without_lakekeeper(monkeypatch: pytest.MonkeyPatch) -> None:
    """The place of a warehouse reaches srdp-setup too when Lakekeeper is off."""
    use_env(monkeypatch, main_env(render("values.yaml", set_values=shared_values(SEPARATE[0])), "srdp-setup"))
    assert LakeLocations().iceberg == SEPARATE[0][2:]


@pytest.mark.parametrize("prefix", ["", "dev"])
def test_chart_allows_ducklake_without_iceberg(prefix: str) -> None:
    """DuckLake on S3 renders without a warehouse, also on a whole bucket."""
    assert render("values.yaml", set_values=shared_values(("lake", prefix, "", "")))


@pytest.mark.parametrize("value", ["", "4.05432919381773573e+17"])
def test_chart_refuses_a_wrong_project_id(value: str) -> None:
    """Without its project ID Lakekeeper checks no audience, and an unquoted ID turns into a float."""
    error = render_error((*ICEBERG_VALUES, f"lakekeeper.projectId={value}"))
    assert "lakekeeper.projectId must be the ID of the project in Zitadel, digits between quotes" in error


@pytest.mark.parametrize("name", CLIENTS)
def test_chart_iceberg_wires_consumers(iceberg: list[Manifest], monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The code reads complete settings from the environment of each client, with the login of its role."""
    role = CLIENTS[name]
    use_env(monkeypatch, main_env(iceberg, name))

    settings, s3 = IcebergSettings(), IcebergS3Settings()

    assert LakeSettings().format == "iceberg"
    assert (settings.catalog_url, settings.warehouse) == ("http://lakekeeper:8181/catalog", "lake")
    assert settings.authorization is True
    assert settings.client_id == f"srdp-lakekeeper-{role}/client-id"
    assert settings.client_secret is not None
    assert settings.client_secret.get_secret_value() == f"srdp-lakekeeper-{role}/client-secret"
    assert settings.oauth2_token_url == f"{ISSUER}/oauth/v2/token"
    assert settings.oauth2_scope == f"openid urn:zitadel:iam:org:project:id:{PROJECT_ID}:aud"
    assert settings.ca_cert_file is None
    assert (s3.bucket, s3.prefix, s3.endpoint, s3.region) == ("lake-example", "dev", "s3.example.test", "gra")
    assert (s3.url_style, s3.use_ssl) == ("path", True)
    assert (s3.key_id, s3.secret.get_secret_value()) == (
        f"srdp-iceberg-s3-{role}/key-id",
        f"srdp-iceberg-s3-{role}/secret",
    )


@pytest.mark.parametrize("name", CLIENTS)
def test_clients_leave_ducklake(iceberg: list[Manifest], name: str) -> None:
    """A client on Iceberg waits for lakekeeper-init, and needs no login, wait or volume of DuckLake."""
    spec = pod(iceberg, name)
    assert [c["name"] for c in spec["initContainers"]] == [WAIT]
    assert "srdp-ducklake-pg" not in json.dumps(spec)
    assert "srdp-ducklake-s3" not in json.dumps(spec)
    assert "ducklake-data" not in {v["name"] for v in spec["volumes"]}


def test_setup_seeds_no_ducklake_catalog(iceberg: list[Manifest]) -> None:
    """The setup Job sees the format, so it leaves the DuckLake catalog alone."""
    assert main_env(iceberg, "srdp-setup")["LAKE_FORMAT"] == "iceberg"


def secret_holders(manifests: list[Manifest]) -> dict[tuple[str, str], set[str]]:
    """Map each Secret key to the workloads that read it."""
    holders: dict[tuple[str, str], set[str]] = {}
    for name, spec in pod_specs(manifests):
        for container in containers(spec):
            for entry in container.get("env") or []:
                if ref := entry.get("valueFrom", {}).get("secretKeyRef"):
                    holders.setdefault((ref["name"], ref["key"]), set()).add(name)
    return holders


def test_chart_secret_reaches_only_its_holders(iceberg: list[Manifest]) -> None:
    """Dagster gets the writer, the apps the reader, and the admin account goes only to lakekeeper-init."""
    holders = secret_holders(iceberg)
    assert {ref: holders.get(ref) for ref in HOLDERS} == HOLDERS


def test_setup_gives_garage_the_iceberg_keys() -> None:
    """With the bundled Garage, the setup Job makes the bucket and the keys that the clients and Lakekeeper use."""
    values = ("garage.enabled=true", "ducklakeStorage.s3.bucket=ducklake", "lakekeeper.s3.endpoint=garage:3900")
    manifests = render_iceberg(*values)
    holders = secret_holders(manifests)
    assert {ref: holders[ref] for ref in GARAGE_KEYS} == {ref: HOLDERS[ref] | {"srdp-setup"} for ref in GARAGE_KEYS}
    env = main_env(manifests, "srdp-setup")
    for field, ref in {
        "ICEBERG_WRITER_KEY_ID": "srdp-iceberg-s3-writer/key-id",
        "ICEBERG_WRITER_SECRET": "srdp-iceberg-s3-writer/secret",
        "ICEBERG_READER_KEY_ID": "srdp-iceberg-s3-reader/key-id",
        "ICEBERG_READER_SECRET": "srdp-iceberg-s3-reader/secret",
        "LAKEKEEPER_KEY_ID": "srdp-lakekeeper/s3-key-id",
        "LAKEKEEPER_SECRET": "srdp-lakekeeper/s3-secret",
    }.items():
        assert env[f"SETUP_GARAGE__{field}"] == ref
    toml = tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert toml["setup"]["garage"]["iceberg_bucket"] == "lake-example"


def test_every_credential_comes_from_a_secret(iceberg: list[Manifest]) -> None:
    """No variable with a password, key or secret has its value in the manifest or in a ConfigMap."""
    secret_name = re.compile(r"PASSWORD|SECRET|API_KEY|ENCRYPTION_KEY|PRESHARED_KEYS|KEY_ID|CLIENT_ID")
    for name in (*CLIENTS, "openfga", "lakekeeper", "lakekeeper-init"):
        for container in containers(pod(iceberg, name)):
            for entry in container.get("env") or []:
                if secret_name.search(entry["name"]):
                    assert "secretKeyRef" in entry.get("valueFrom", {}), (name, entry["name"])
    for config in (m for m in iceberg if m["kind"] == "ConfigMap"):
        assert not [key for key in config.get("data") or {} if secret_name.search(key)], config["metadata"]["name"]


@pytest.mark.parametrize("name", CODE_LOCATIONS)
def test_run_pods_get_the_code_server_config(name: str) -> None:
    """A run pod gets the lake settings, Secrets, wait and CA of the code server that launches it."""
    manifests = render_iceberg("lakekeeper.caConfigMap=srdp-iceberg-ca")
    spec = pod(manifests, name)
    [server] = spec["containers"]
    context = next(e["value"] for e in server["env"] if e["name"] == "DAGSTER_CLI_API_GRPC_CONTAINER_CONTEXT")
    k8s = yaml.safe_load(context)["k8s"]
    lake = [e for e in server["env"] if e["name"].startswith(("ICEBERG_", "AWS_"))]
    assert len(lake) == 5
    assert [e for e in k8s["env"] if e["name"].startswith(("ICEBERG_", "AWS_"))] == lake
    assert "srdp-ducklake-storage" in k8s["env_config_maps"]
    assert "iceberg-ca" in {v["name"] for v in k8s["volumes"]}
    [wait] = k8s["run_k8s_config"]["pod_spec_config"]["init_containers"]
    assert wait["name"] == WAIT


@pytest.mark.parametrize(("value", "backend"), [("true", "openfga"), ("false", "allowall")])
def test_one_value_sets_authorization(value: str, backend: str) -> None:
    """lakekeeper.authorization reaches the config that setup checks and every process of Lakekeeper."""
    manifests = render_iceberg(f"lakekeeper.authorization={value}")
    toml = tomllib.loads(find(manifests, "ConfigMap", "srdp-setup-config")["data"]["srdp.toml"])
    assert toml["setup"]["lakekeeper"] == {
        "enabled": True,
        "authorization": value == "true",
        "url": "http://lakekeeper:8181",
        "warehouse": "lake",
    }
    for name in ("srdp-setup", "lakekeeper-init"):
        assert main_env(manifests, name)["LAKEKEEPER_AUTHZ_BACKEND"] == backend, name
    processes = [c for c in containers(pod(manifests, "lakekeeper")) if c["name"] in {"migrate", "lakekeeper"}]
    assert [container_env(manifests, c)["LAKEKEEPER__AUTHZ_BACKEND"] for c in processes] == [backend, backend]


def test_init_job_settings_load(iceberg: list[Manifest], monkeypatch: pytest.MonkeyPatch) -> None:
    """Lakekeeper-init gets the admin account, both user IDs, and the S3 key of Lakekeeper."""
    use_env(monkeypatch, main_env(iceberg, "lakekeeper-init"))

    settings, s3 = LakekeeperInitSettings(), IcebergS3Settings()

    assert IcebergSettings().client_id == "srdp-lakekeeper-admin/client-id"
    assert settings.writer_user_id == "srdp-lakekeeper-writer/user-id"
    assert settings.reader_user_id == "srdp-lakekeeper-reader/user-id"
    assert (s3.bucket, s3.key_id) == ("lake-example", "srdp-lakekeeper/s3-key-id")
    [container] = pod(iceberg, "lakekeeper-init")["containers"]
    assert container["command"] == ["python", "-m", "srdp.setup.lakekeeper"]
    assert container["image"] == pod(iceberg, "srdp-setup")["containers"][0]["image"]


def test_init_job_runs_after_setup_and_zitadel(iceberg: list[Manifest]) -> None:
    """The Job runs on each install and upgrade, after the Jobs that make its databases and its issuer."""

    def weight(name: str) -> int:
        annotations = find(iceberg, "Job", name)["metadata"]["annotations"]
        assert annotations["helm.sh/hook"] == "post-install,post-upgrade"
        assert annotations["helm.sh/hook-delete-policy"] == "before-hook-creation"
        return int(annotations["helm.sh/hook-weight"])

    assert weight("srdp-setup") < weight("srdp-zitadel-setup") < weight("lakekeeper-init")


def test_openfga_and_lakekeeper_migrate_first(iceberg: list[Manifest]) -> None:
    """Each server migrates its database after the login works, and Lakekeeper also waits for its issuer."""
    openfga, lakekeeper = pod(iceberg, "openfga"), pod(iceberg, "lakekeeper")
    assert [c["name"] for c in openfga["initContainers"]] == ["wait-for-openfga-db", "migrate"]
    waits = ["check-encryption-key", "wait-for-lakekeeper-db", "wait-for-issuer"]
    assert [c["name"] for c in lakekeeper["initContainers"]] == [*waits, "migrate"]
    for spec, server in ((openfga, "run"), (lakekeeper, "serve")):
        migrate, main = spec["initContainers"][-1], spec["containers"][0]
        assert (migrate["args"], main["args"]) == (["migrate"], [server])
        assert migrate["image"] == main["image"]
        assert "readinessProbe" in main


def test_chart_refuses_another_ca_name() -> None:
    """The code locations mount a fixed name, so another ConfigMap would leave Dagster without the CA."""
    error = render_error((*ICEBERG_VALUES, "lakekeeper.caConfigMap=other-ca"))
    assert "lakekeeper.caConfigMap" in error
    assert "srdp-iceberg-ca" in error


@pytest.mark.parametrize(("key", "code"), [("", 1), ("synthetic", 0)])
def test_lakekeeper_pod_refuses_an_empty_key(iceberg: list[Manifest], key: str, code: int) -> None:
    """Lakekeeper accepts an empty encryption key, so the pod checks it before the first other container."""
    check = pod(iceberg, "lakekeeper")["initContainers"][0]
    [entry] = check["env"]
    assert entry["valueFrom"]["secretKeyRef"] == {"name": "srdp-lakekeeper", "key": "encryption-key"}

    done = subprocess.run(  # noqa: S603  # the command of the chart
        check["command"],
        env={"PATH": os.environ["PATH"], entry["name"]: key},
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == code
    assert ("encryption-key" in done.stderr) is (code == 1)


def test_lakekeeper_checks_tokens_of_the_issuer(iceberg: list[Manifest]) -> None:
    """Lakekeeper takes only tokens of the chart's Zitadel for its own project."""
    env = main_env(iceberg, "lakekeeper")
    assert env["LAKEKEEPER__OPENID_PROVIDER_URI"] == ISSUER
    assert (env["LAKEKEEPER__OPENID_AUDIENCE"], env["LAKEKEEPER__OPENID_SUBJECT_CLAIM"]) == (PROJECT_ID, "sub")


@pytest.mark.parametrize("name", ["openfga", "lakekeeper", "lakekeeper-init"])
def test_iceberg_workloads_run_hardened(iceberg: list[Manifest], name: str) -> None:
    """Each new pod runs as a normal user, read-only, without capabilities or a token of the cluster."""
    spec = pod(iceberg, name)
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    assert spec["automountServiceAccountToken"] is False
    for container in containers(spec):
        context = container["securityContext"]
        assert context["readOnlyRootFilesystem"] is True, container["name"]
        assert context["allowPrivilegeEscalation"] is False, container["name"]
        assert context["capabilities"] == {"drop": ["ALL"]}, container["name"]


@pytest.mark.parametrize(
    ("key", "workload", "names"),
    [
        ("lakekeeper.resources", "lakekeeper", {"migrate", "lakekeeper"}),
        ("lakekeeper.openfga.resources", "openfga", {"migrate", "openfga"}),
        ("setup.resources", "lakekeeper-init", {"lakekeeper-init"}),
        (
            "waitContainers.resources",
            "lakekeeper",
            {"check-encryption-key", "wait-for-lakekeeper-db", "wait-for-issuer"},
        ),
        ("waitContainers.resources", "api", {WAIT}),
    ],
)
def test_one_memory_limit_reaches_its_containers(
    iceberg: list[Manifest], key: str, workload: str, names: set[str]
) -> None:
    """An environment changes one memory limit, and the other values and containers keep theirs."""
    default = {c["name"]: c["resources"] for c in containers(pod(iceberg, workload))}
    manifests = render_iceberg(f"{key}.limits.memory=2Gi")
    changed = {c["name"]: c["resources"] for c in containers(pod(manifests, workload))}
    raised = {n: {**default[n], "limits": {**default[n]["limits"], "memory": "2Gi"}} for n in names}
    assert changed == default | raised


def test_lakekeeper_stays_inside_the_cluster(iceberg: list[Manifest]) -> None:
    """Lakekeeper and OpenFGA have a cluster Service, and no Ingress or IngressRoute points at them."""
    for name in ("lakekeeper", "openfga"):
        assert find(iceberg, "Service", name)["spec"].get("type", "ClusterIP") == "ClusterIP"
    for route in (m for m in iceberg if m["kind"] in {"Ingress", "IngressRoute"}):
        assert not re.search("lakekeeper|openfga", json.dumps(route)), route["metadata"]["name"]


def test_private_ca_reaches_every_client() -> None:
    """CaConfigMap gives Lakekeeper, lakekeeper-init and each client the CA of the issuer, also in their waits."""
    manifests = render_iceberg("lakekeeper.caConfigMap=srdp-iceberg-ca")
    for name in (*CLIENTS, "lakekeeper-init", "lakekeeper"):
        spec = pod(manifests, name)
        [volume] = [v for v in spec["volumes"] if v["name"] == "iceberg-ca"]
        assert volume["configMap"]["name"] == "srdp-iceberg-ca", name
        no_issuer = {"check-encryption-key", "migrate", "wait-for-lakekeeper-db"}
        trusting = [c for c in containers(spec) if c["name"] not in no_issuer]
        for container in trusting:
            env = container_env(manifests, container)
            # The curl image sets CURL_CA_BUNDLE, which wins over SSL_CERT_FILE, so its waits pass the file themselves.
            variable = "SSL_CERT_FILE" if container["name"] == "lakekeeper" else "ICEBERG_CA_CERT_FILE"
            assert env[variable] == CA_FILE, (name, container["name"])
            if container["name"].startswith("wait-for-"):
                assert '--cacert "$ICEBERG_CA_CERT_FILE"' in container["command"][-1], (name, container["name"])
            mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
            assert mounts["iceberg-ca"] == str(Path(CA_FILE).parent), (name, container["name"])


def test_apps_mount_no_ca_without_a_private_ca(iceberg: list[Manifest]) -> None:
    """Without caConfigMap each program keeps the public CAs. Dagster mounts the ConfigMap only when it exists."""
    for name in (*CATALOG_APPS, "lakekeeper-init", "lakekeeper"):
        assert "iceberg-ca" not in json.dumps(pod(iceberg, name)), name
    for name in CODE_LOCATIONS:
        [volume] = [v for v in pod(iceberg, name)["volumes"] if v["name"] == "iceberg-ca"]
        assert volume["configMap"]["optional"] is True, name


def test_lakekeeper_verifies_external_db() -> None:
    """Both servers and their waits use the TLS mode, CA and port of global."""
    manifests = render_iceberg(
        "global.postgresqlHost=pg.example.internal",
        "global.postgresqlPort=25432",
        "global.postgresqlSslMode=verify-full",
    )
    ca = "/etc/srdp/postgres-ca/ca.crt"
    lakekeeper, openfga = pod(manifests, "lakekeeper"), pod(manifests, "openfga")
    for container in (lakekeeper["initContainers"][-1], lakekeeper["containers"][0]):
        env = container_env(manifests, container)
        assert (env["LAKEKEEPER__PG_HOST_W"], env["LAKEKEEPER__PG_PORT"]) == ("pg.example.internal", "25432")
        assert (env["LAKEKEEPER__PG_SSL_MODE"], env["LAKEKEEPER__PG_SSL_ROOT_CERT"]) == ("verify-full", ca)
    for container in (openfga["initContainers"][-1], openfga["containers"][0]):
        uri = container_env(manifests, container)["OPENFGA_DATASTORE_URI"]
        assert uri == f"postgres://pg.example.internal:25432/openfga?sslmode=verify-full&sslrootcert={ca}"
    for spec in (lakekeeper, openfga):
        [volume] = [v for v in spec["volumes"] if v["name"] == "postgres-ca"]
        assert volume["secret"]["secretName"] == "postgres-ca"
        mounting = {
            c["name"] for c in containers(spec) if "postgres-ca" in {m["name"] for m in c.get("volumeMounts", [])}
        }
        server = spec["containers"][0]["name"]
        assert mounting == {f"wait-for-{server}-db", "migrate", server}


def test_api_keeps_tls_to_its_ods() -> None:
    """The OEAPI routes of the API still read Postgres on Iceberg, so the TLS settings stay."""
    env = main_env(render_iceberg("global.postgresqlSslMode=verify-full"), "api")
    assert (env["PGSSLMODE"], env["PGSSLROOTCERT"]) == ("verify-full", "/etc/srdp/postgres-ca/ca.crt")


def test_only_dagster_relaxes_the_s3_checksum(iceberg: list[Manifest]) -> None:
    """Dlt on OVHcloud needs the setting (P18), so only the code locations that run dlt get it."""
    variable = "AWS_RESPONSE_CHECKSUM_VALIDATION"
    holders = {name for name, spec in pod_specs(iceberg) if variable in json.dumps(spec)}
    assert holders == set(CODE_LOCATIONS)
    assert main_env(iceberg, HR_LOCATION)[variable] == "when_required"


def code_location(values_file: str, name: str) -> Manifest:
    """Return one item of the list with code locations in a values file."""
    values = yaml.safe_load((CHART_DIR / values_file).read_text())
    [item] = [d for d in values["dagster"]["dagster-user-deployments"]["deployments"] if d["name"] == name]
    return item


@pytest.mark.parametrize("name", ["cbs-example", "hr"])
def test_iceberg_code_location_follows_values_hr(name: str) -> None:
    """The copy in values-iceberg.yaml differs from values-hr.yaml only in the lake."""

    def without_lake(item: Manifest) -> dict[str, Any]:
        item = deepcopy(item)
        item.pop("initContainers")
        item["env"] = [e for e in item.get("env", []) if not e["name"].startswith(("DUCKLAKE_", "ICEBERG_", "AWS_"))]
        for key in ("volumes", "volumeMounts"):
            item[key] = [v for v in item[key] if v["name"] not in {"ducklake-data", "iceberg-ca"}]
        return item

    assert without_lake(code_location("values-iceberg.yaml", name)) == without_lake(
        code_location("values-hr.yaml", name)
    )


def test_every_copy_of_the_lakekeeper_wait_is_the_same(iceberg: list[Manifest]) -> None:
    """values-iceberg.yaml carries a copy of the template, because the subchart cannot call it."""
    waits = {name: pod(iceberg, name)["initContainers"][0] for name in CLIENTS}
    for name, wait in waits.items():
        for key in ("image", "command", "securityContext", "resources"):
            assert wait[key] == waits["api"][key], (name, key)


STUB_CURL = """#!/bin/sh
# Answers like Zitadel and Lakekeeper, and records the arguments and the config on stdin of each call.
printf '%s\\n' "$@" >> "$CALLS/args"
cat >> "$CALLS/stdin"
case "$*" in
  *oauth/v2/token*) printf '%s' "$TOKEN_ANSWER" ;;
  *) printf '%s' "$CONFIG_STATUS" ;;
esac
"""


def run_wait(tmp_path: Path, manifests: list[Manifest], answer: str, status: str) -> tuple[int, str, str]:
    """Run the wait of the API with a stub curl, which gives this token answer and this status for the warehouse.

    Returns:
        The exit code, and the arguments and the input of curl.
    """
    wait = pod(manifests, "api")["initContainers"][0]
    for name, script in {"curl": STUB_CURL, "sleep": "#!/bin/sh\n"}.items():
        (tmp_path / name).write_text(script)
        (tmp_path / name).chmod(0o755)
    env = container_env(manifests, wait) | {"PATH": f"{tmp_path}:/usr/bin:/bin", "CALLS": str(tmp_path)}
    env |= {"TOKEN_ANSWER": answer, "CONFIG_STATUS": status}
    # Fixed argv, no shell string of our own: the script under test is the rendered one.
    result = subprocess.run(wait["command"], env=env, capture_output=True, timeout=30, check=False)  # noqa: S603
    return result.returncode, (tmp_path / "args").read_text(), (tmp_path / "stdin").read_text()


def test_wait_ends_when_the_client_can_use_the_warehouse(tmp_path: Path, iceberg: list[Manifest]) -> None:
    """The wait logs in as the client itself, and neither its secret nor its token is an argument of a process."""
    answer = '{"access_token":"synthetic-token","expires_in":43199}'
    code, args, stdin = run_wait(tmp_path, iceberg, answer, "200")
    assert code == 0
    assert f"{ISSUER}/oauth/v2/token" in args
    assert "http://lakekeeper:8181/catalog/v1/config" in args
    assert "warehouse=lake" in args
    assert "client_secret=srdp-lakekeeper-reader/client-secret" in stdin
    assert "Authorization: Bearer synthetic-token" in stdin
    assert "client-secret" not in args
    assert "synthetic-token" not in args


@pytest.mark.parametrize(
    ("token", "status"),
    [('{"error":"invalid_client"}', "200"), ('{"access_token":"synthetic-token"}', "404")],
    ids=["no-token", "no-warehouse"],
)
def test_wait_fails_without_access(tmp_path: Path, iceberg: list[Manifest], token: str, status: str) -> None:
    """Without a token, or before lakekeeper-init gave the client its privileges, the pod does not start."""
    code, _, _ = run_wait(tmp_path, iceberg, token, status)
    assert code == 1


@pytest.mark.parametrize("variable", ["prod_traefik_only_args", "prod_auth_only_args"])
def test_staged_prod_recipes_leave_iceberg_off(variable: str) -> None:
    """The first stages also run with values on Iceberg, because Zitadel makes the accounts before Lakekeeper starts."""
    iceberg_values = ("lake.format=iceberg", "lakekeeper.enabled=true")
    manifests = render("values-prod.example.yaml", set_values=(*iceberg_values, *just_evaluate(variable)))
    assert not {"lakekeeper", "openfga"} & {m["metadata"]["name"] for m in manifests}
