"""Check the Strimzi profile spike (#394) OpenTofu root offline, without credentials."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_kafka_spike import home_env, write_secrets

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE_SPIKE_DIR = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "kafka-profile-spike"
TFTEST_RUNS = 6


def run_tofu(stack: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in a stack directory, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={stack}", *args], capture_output=True, text=True, check=False
    )


def test_kafka_profile_spike_tofu_tests_pass() -> None:
    """Tofu test passes for the kafka-profile-spike root with mock providers."""
    init = run_tofu(PROFILE_SPIKE_DIR, "init", "-backend=false", "-input=false")
    assert init.returncode == 0, init.stderr
    result = run_tofu(PROFILE_SPIKE_DIR, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"\b{TFTEST_RUNS} passed\b", result.stdout), result.stdout


def test_profile_spike_backend_is_local() -> None:
    """versions.tf has a local backend without a path."""
    text = (PROFILE_SPIKE_DIR / "versions.tf").read_text()
    assert re.search(r'backend\s+"local"\s*\{\s*\}', text)


def test_node_pool_waits_for_ip_restrictions() -> None:
    """OVHcloud refuses a change of the IP restrictions while a node pool installs."""
    text = (PROFILE_SPIKE_DIR / "main.tf").read_text()
    pool = re.search(r'resource "ovh_cloud_project_kube_nodepool" "spike" \{.*?^\}', text, re.DOTALL | re.MULTILINE)
    assert pool is not None
    assert re.search(r"depends_on\s*=\s*\[ovh_cloud_project_kube_iprestrictions\.spike\]", pool.group())


CFG = Path(".config") / "platform"
PROFILE_DIR = CFG / "kafka-profile-spike"
TFSTATE = CFG / "ovhcloud-kafka-profile-spike.tfstate"
CLIENT_CIDR = "192.0.2.1/32"
CANDIDATES = ("GRA11", "SBG5", "DE1", "WAW1", "UK1", "GRA9")
KUBE_REGIONS = ["WAW1", "GRA11", "SBG5", "DE1", "BHS5", "UK1", "RBX-A"]
SPIKE_LINES = (
    f"TF_VAR_service_name=demo-project\nTF_VAR_client_cidr={CLIENT_CIDR}\n"
    "KAFKA_SPIKE_CLIENT_ID=cid\nKAFKA_SPIKE_CLIENT_SECRET=csecret\n"
)
BROKER_HOSTS = ("0=192.0.2.10", "1=192.0.2.11", "2=192.0.2.12")
JUST_TIMEOUT_S = 120
PVC_UUID = "b4b75618-f360-406f-b7d5-8e8639f36b41"


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root with a timeout, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=JUST_TIMEOUT_S,
    )


def write_spike_env(home: Path) -> dict[str, str]:
    """Write dummy dev and spike secrets and a stub dir under a fake HOME, and return the environment."""
    env = write_secrets(home, "dev-project", SPIKE_LINES)
    (home / "bin").mkdir()
    env["PATH"] = f"{home / 'bin'}:{env['PATH']}"
    return env


def stub(home: Path, name: str, body: str) -> None:
    """Write an executable stub with the given shell body to the stub dir of the fake HOME."""
    path = home / "bin" / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def logging_stub(home: Path, name: str, body: str = "exit 0") -> None:
    """Write a stub that appends its name and arguments to the calls file, then runs the body."""
    stub(home, name, f'printf "%s %s\\n" {name} "$*" >> "{home / "calls"}"\n{body}')


def calls(home: Path) -> list[str]:
    """Return the logged stub calls in order."""
    path = home / "calls"
    return path.read_text().splitlines() if path.exists() else []


def quota_rows(free: set[str]) -> str:
    """Return a quota answer with room for three b3-8 nodes only in the regions of free."""
    rows = [
        {
            "region": region,
            "instance": {
                "maxCores": 6,
                "maxInstances": 3,
                "maxRam": 25000,
                "usedCores": 0 if region in free else 2,
                "usedInstances": 0,
                "usedRAM": None,
            },
        }
        for region in (*CANDIDATES, "RBX-A")
    ]
    return json.dumps(rows)


def stub_up_curl(home: Path, egress: str, free: set[str]) -> None:
    """Stub curl with a token, the egress IP, the quota and the MKS regions."""
    stub(
        home,
        "curl",
        'case "$*" in\n'
        '*oauth2*) cat >/dev/null; echo \'{"access_token":"t"}\';;\n'
        f"*ipify*) echo {egress};;\n"
        f"*/quota*) echo '{quota_rows(free)}';;\n"
        f"*/capabilities/kube/regions*) echo '{json.dumps(KUBE_REGIONS)}';;\n"
        "*) exit 22;;\n"
        "esac",
    )


def test_up_refuses_dev_project(tmp_path: Path) -> None:
    """kafka-profile-spike-up stops when the spike project is the dev project."""
    env = write_secrets(
        tmp_path, "same-project", f"TF_VAR_service_name=same-project\nTF_VAR_client_cidr={CLIENT_CIDR}\n"
    )
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr


def test_up_stops_when_quota_is_short(tmp_path: Path) -> None:
    """With a stubbed quota of 4 free cores in every region, up exits 1 before tofu and names each region."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    stub_up_curl(tmp_path, "192.0.2.1", set())
    logging_stub(tmp_path, "tofu")
    result = run_just("kafka-profile-spike-up", env=env)
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert calls(tmp_path) == []
    for region in CANDIDATES:
        assert region in out
    assert "4 of 6 cores free" in out
    assert "GRA9: no MKS" in out
    assert not (tmp_path / PROFILE_DIR / "region").exists()


def test_up_picks_first_region_with_room(tmp_path: Path) -> None:
    """With room only in DE1, up passes region DE1 to tofu."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    stub_up_curl(tmp_path, "192.0.2.1", {"DE1"})
    logging_stub(tmp_path, "tofu", 'case "$1" in init) exit 0;; esac\nexit 1')
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode != 0
    applies = [line for line in calls(tmp_path) if line.startswith("tofu apply")]
    assert applies == ["tofu apply -auto-approve -input=false -var region=DE1"]
    assert (tmp_path / PROFILE_DIR / "region").read_text() == "DE1\n"


def test_up_keeps_candidate_order(tmp_path: Path) -> None:
    """With room in SBG5, DE1 and GRA9, up takes SBG5, the first candidate with room."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    stub_up_curl(tmp_path, "192.0.2.1", {"SBG5", "DE1", "GRA9"})
    logging_stub(tmp_path, "tofu", 'case "$1" in init) exit 0;; esac\nexit 1')
    run_just("kafka-profile-spike-up", env=env)
    assert (tmp_path / PROFILE_DIR / "region").read_text() == "SBG5\n"


def write_earlier_run(home: Path, region: str | None) -> dict[str, str]:
    """Write the state file and, with a region, the region file of an earlier up, and return the environment."""
    env = write_spike_env(home)
    (home / PROFILE_DIR).mkdir(mode=0o700)
    if region is not None:
        (home / PROFILE_DIR / "region").write_text(f"{region}\n")
    (home / TFSTATE).write_text("{}\n")
    return env


def tofu_applies(home: Path) -> list[str]:
    """Return the logged tofu apply calls."""
    return [line for line in calls(home) if line.startswith("tofu apply")]


def test_up_rechecks_quota_with_empty_state(tmp_path: Path) -> None:
    """With a region file from a failed run and an empty state, up checks the quota again."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, "DE1")
    stub_up_curl(tmp_path, "192.0.2.1", set())
    logging_stub(tmp_path, "tofu")
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 1
    assert "DE1: 4 of 6 cores free" in result.stdout + result.stderr
    assert "tofu state list" in calls(tmp_path)
    assert tofu_applies(tmp_path) == []


def test_up_reuses_region_with_state(tmp_path: Path) -> None:
    """With a region file and resources in the state, up keeps the region and skips the quota check."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, "DE1")
    stub_up_curl(tmp_path, "192.0.2.1", set())
    logging_stub(
        tmp_path, "tofu", 'case "$*" in "state list") echo ovh_cloud_project_kube.spike;; apply*) exit 1;; esac'
    )
    run_just("kafka-profile-spike-up", env=env)
    assert tofu_applies(tmp_path) == ["tofu apply -auto-approve -input=false -var region=DE1"]


def test_up_rechecks_quota_for_bad_region(tmp_path: Path) -> None:
    """With an empty state, a region file outside the candidates, such as RBX-A, does not skip the quota check."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, "RBX-A")
    stub_up_curl(tmp_path, "192.0.2.1", set())
    logging_stub(tmp_path, "tofu")
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 1
    assert "no candidate region has room" in result.stdout + result.stderr
    assert tofu_applies(tmp_path) == []


@pytest.mark.parametrize("region", [None, "RBX-A"], ids=["lost", "invalid"])
def test_up_takes_region_from_state(tmp_path: Path, region: str | None) -> None:
    """With resources in the state and no valid region file, up keeps the region of the state."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, region)
    stub_up_curl(tmp_path, "192.0.2.1", {"GRA11"})
    logging_stub(
        tmp_path,
        "tofu",
        'case "$*" in "state list") echo ovh_cloud_project_kube.spike;; "output -raw region") printf DE1;; '
        "apply*) exit 1;; esac",
    )
    run_just("kafka-profile-spike-up", env=env)
    assert tofu_applies(tmp_path) == ["tofu apply -auto-approve -input=false -var region=DE1"]
    assert (tmp_path / PROFILE_DIR / "region").read_text() == "DE1\n"


def test_up_stops_without_region_in_state(tmp_path: Path) -> None:
    """With resources in the state and a region in neither the file nor the state, up exits 1 before apply."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, None)
    stub_up_curl(tmp_path, "192.0.2.1", {"GRA11"})
    # tofu output exits 0 with a warning when the state has no outputs.
    logging_stub(
        tmp_path,
        "tofu",
        'case "$*" in "state list") echo ovh_cloud_project_kube.spike;; '
        '"output -raw region") echo "Warning: No outputs found";; esac',
    )
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 1
    assert "the state has resources but no region" in result.stdout + result.stderr
    assert tofu_applies(tmp_path) == []
    assert not (tmp_path / PROFILE_DIR / "region").exists()


@pytest.mark.parametrize("region", [None, "DE1"], ids=["no-region-file", "region-file"])
def test_up_stops_on_state_read_error(tmp_path: Path, region: str | None) -> None:
    """When tofu cannot read an existing state file, up exits 1 before apply, also with room in a region."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_earlier_run(tmp_path, region)
    stub_up_curl(tmp_path, "192.0.2.1", {"GRA11"})
    logging_stub(tmp_path, "tofu", 'case "$*" in "state list") exit 1;; esac')
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 1
    assert "cannot read the state" in result.stdout + result.stderr
    assert tofu_applies(tmp_path) == []


def test_up_first_run_reads_no_state(tmp_path: Path) -> None:
    """Without a state file, for which tofu state list exits 1, up picks a region and applies."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    stub_up_curl(tmp_path, "192.0.2.1", {"SBG5"})
    logging_stub(tmp_path, "tofu", 'case "$*" in "state list") exit 1;; apply*) exit 1;; esac')
    run_just("kafka-profile-spike-up", env=env)
    assert tofu_applies(tmp_path) == ["tofu apply -auto-approve -input=false -var region=SBG5"]


def test_up_stops_on_stale_client_cidr(tmp_path: Path) -> None:
    """With a stubbed egress IP that differs from TF_VAR_client_cidr, up exits 1 before tofu."""
    env = write_spike_env(tmp_path)
    stub_up_curl(tmp_path, "198.51.100.7", set(CANDIDATES))
    logging_stub(tmp_path, "tofu")
    result = run_just("kafka-profile-spike-up", env=env)
    out = result.stdout + result.stderr
    assert result.returncode == 1
    assert "TF_VAR_client_cidr is not the current egress IP" in out
    assert calls(tmp_path) == []
    assert "198.51.100.7" not in out
    assert "192.0.2.1" not in out


def test_down_order_namespace_pv_tofu() -> None:
    """In kafka-profile-spike-down, namespace delete comes before the PV wait, and that before tofu destroy."""
    shown = run_just("--show", "kafka-profile-spike-down").stdout
    namespace = shown.index('kubectl delete namespace "$ns"')
    pv_wait = shown.index('grep -Fxf "$pdir/pv-volumes.txt"')
    destroy = shown.index("_kafka-profile-spike-tofu destroy")
    assert namespace < pv_wait < destroy


def test_down_deletes_custom_resources_first() -> None:
    """In down, the KafkaTopic and Kafka deletes come before helm uninstall and the namespace delete."""
    shown = run_just("--show", "kafka-profile-spike-down").stdout
    topics = shown.index("delete_all kafkatopic,kafkauser")
    kafka = shown.index("delete_all kafka,kafkanodepool")
    helm = shown.index("helm uninstall strimzi")
    namespace = shown.index('kubectl delete namespace "$ns"')
    assert topics < kafka < helm < namespace


def stub_down(
    home: Path, volumes: list[dict[str, str]], *, pv_ids: str = "vol-1\n", reachable: bool = True
) -> dict[str, str]:
    """Stub the tools of down; the namespace delete fails and the API lists the given volumes."""
    env = write_spike_env(home)
    pdir = home / PROFILE_DIR
    pdir.mkdir(mode=0o700)
    (pdir / "kubeconfig").write_text("dummy\n")
    (pdir / "region").write_text("DE1\n")
    (pdir / "pv-volumes.txt").write_text(pv_ids)
    (home / TFSTATE).write_text("{}\n")
    readyz = "exit 0" if reachable else "exit 1"
    logging_stub(
        home,
        "kubectl",
        'case "$*" in\n"get pv"*) echo \'{"items":[]}\';;\n"delete namespace"*) exit 1;;\n'
        f'"get --raw"*) {readyz};;\nesac',
    )
    logging_stub(home, "helm")
    logging_stub(home, "tofu")
    logging_stub(home, "sleep")
    stub(home, "docker", "exit 0")
    stub(
        home,
        "curl",
        'case "$*" in\n'
        '*oauth2*) cat >/dev/null; echo \'{"access_token":"t"}\';;\n'
        "*/volume*) echo '" + json.dumps(volumes) + "';;\n"
        "*) echo '[]';;\n"
        "esac",
    )
    return env


def test_down_keeps_files_when_left(tmp_path: Path) -> None:
    """When the API still lists a spike volume, down exits 1 and keeps the state files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [{"id": "vol-1", "name": "pvc-1"}])
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "no spike resource left" not in result.stdout
    assert (tmp_path / PROFILE_DIR / "pv-volumes.txt").exists()
    assert (tmp_path / TFSTATE).exists()
    log = calls(tmp_path)
    order = [
        next(i for i, line in enumerate(log) if line.startswith(prefix))
        for prefix in (
            "kubectl delete kafkatopic,kafkauser",
            "kubectl delete kafka,kafkanodepool",
            "helm uninstall strimzi",
            "kubectl delete namespace",
            "tofu destroy",
        )
    ]
    assert order == sorted(order)


def test_down_removes_files_when_clean(tmp_path: Path) -> None:
    """When the API lists no spike resource, down removes the state files and says so."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(
        tmp_path,
        [
            {"id": "vol-dev", "name": "pvc-2", "region": "RBX-A"},
            {"id": "vol-dev-mks", "name": f"ovh-managed-kubernetes-dev123-pvc-{PVC_UUID}", "region": "RBX-A"},
        ],
    )
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no spike resource left" in result.stdout
    assert not (tmp_path / PROFILE_DIR).exists()
    assert not (tmp_path / TFSTATE).exists()
    assert not (tmp_path / CFG / "kafka-spike").exists()


def test_down_keeps_files_on_destroy_error(tmp_path: Path) -> None:
    """When tofu destroy fails and the API lists nothing, down still exits 1 and keeps the state files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    logging_stub(tmp_path, "tofu", 'case "$1" in destroy) exit 1;; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "no spike resource left" not in result.stdout
    assert (tmp_path / TFSTATE).exists()
    assert (tmp_path / PROFILE_DIR / "region").exists()


def test_down_keeps_files_on_compose_error(tmp_path: Path) -> None:
    """When docker compose down fails, down still destroys the cluster, then exits 1 and keeps the files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    secrets_dir = tmp_path / CFG / "kafka-spike"
    secrets_dir.mkdir()
    (secrets_dir / "spike.env").write_text("KAFKA_SPIKE_BOOTSTRAP='x'\n")
    logging_stub(tmp_path, "docker", 'case "$1" in compose) exit 17;; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "docker compose down failed (rc 17), files kept" in result.stdout
    assert "no spike resource left" not in result.stdout
    assert [line for line in calls(tmp_path) if line.startswith("kubectl delete namespace")]
    assert [line for line in calls(tmp_path) if line.startswith("tofu destroy")]
    assert (secrets_dir / "spike.env").exists()
    assert (tmp_path / PROFILE_DIR / "region").exists()
    assert (tmp_path / TFSTATE).exists()


UV_CACHE = "kafka-profile-spike-uv-cache"


def volume_removals(home: Path) -> list[str]:
    """Return the logged docker volume rm calls."""
    return [line for line in calls(home) if line.startswith("docker volume rm")]


def test_down_removes_only_uv_cache_volume(tmp_path: Path) -> None:
    """Down removes the uv cache volume of the access check and no other volume."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    names = f"kafka-spike_uv-cache\\n{UV_CACHE}\\n{UV_CACHE}-2\\nsrdp_postgres\\n"
    logging_stub(tmp_path, "docker", f'case "$*" in "volume ls"*) printf "{names}";; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert volume_removals(tmp_path) == [f"docker volume rm {UV_CACHE}"]


def test_down_accepts_absent_uv_cache(tmp_path: Path) -> None:
    """Without the uv cache volume, down removes no volume and exits 0."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    logging_stub(tmp_path, "docker", 'case "$*" in "volume ls"*) echo srdp_postgres;; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert volume_removals(tmp_path) == []


def test_down_keeps_files_on_volume_error(tmp_path: Path) -> None:
    """When the uv cache volume cannot be removed, down exits 1, names it and keeps the files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    logging_stub(tmp_path, "docker", f'case "$*" in "volume ls"*) echo {UV_CACHE};; "volume rm"*) exit 1;; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert f"docker volume {UV_CACHE} not removed, files kept" in result.stdout
    assert (tmp_path / TFSTATE).exists()


def stub_kube(home: Path, listed_reads: int, get_cluster: str) -> dict[str, str]:
    """Stub down so that the API lists cluster c1 in the first listed_reads reads of the kube list."""
    env = stub_down(home, [])
    reads = home / "kube-reads"
    stub(
        home,
        "curl",
        'case "$*" in\n'
        '*oauth2*) cat >/dev/null; echo \'{"access_token":"t"}\';;\n'
        f"*/kube/c1) {get_cluster};;\n"
        f'*/kube) echo >>"{reads}"; if [ "$(wc -l <"{reads}")" -le {listed_reads} ]; '
        "then echo '[\"c1\"]'; else echo '[]'; fi;;\n"
        "*) echo '[]';;\n"
        "esac",
    )
    return env


SPIKE_CLUSTER = 'echo \'{"id":"c1","name":"platform-kafka-profile-spike-kube"}\''
NOT_FOUND = 'echo \'{"class":"Client::NotFound"}\'; exit 22'


@pytest.mark.parametrize("get_cluster", [SPIKE_CLUSTER, NOT_FOUND], ids=["listed", "get-404"])
def test_down_waits_for_the_lists(tmp_path: Path, get_cluster: str) -> None:
    """A deleted cluster that leaves the list on a later read gives exit 0 and removes the files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_kube(tmp_path, 2, get_cluster)
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no spike resource left" in result.stdout
    assert calls(tmp_path).count("sleep 10") == 2
    assert not (tmp_path / PROFILE_DIR).exists()
    assert not (tmp_path / TFSTATE).exists()


def test_down_gives_up_after_300_s(tmp_path: Path) -> None:
    """A cluster that stays listed gives exit 1 after 30 waits of 10 s and keeps the files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_kube(tmp_path, 1000, SPIKE_CLUSTER)
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert '"path":"kube","id":"c1"' in result.stdout
    assert calls(tmp_path).count("sleep 10") == 30
    assert (tmp_path / TFSTATE).exists()


def test_down_does_not_wait_after_tofu_error(tmp_path: Path) -> None:
    """When tofu destroy fails, down reads the lists one time and exits 1."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_kube(tmp_path, 1000, SPIKE_CLUSTER)
    logging_stub(tmp_path, "tofu", 'case "$1" in destroy) exit 1;; esac')
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "sleep 10" not in calls(tmp_path)
    assert (tmp_path / TFSTATE).exists()


def test_down_fails_on_list_error(tmp_path: Path) -> None:
    """An API error on a list read fails down and keeps the files."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [])
    stub(
        tmp_path,
        "curl",
        'case "$*" in\n*oauth2*) cat >/dev/null; echo \'{"access_token":"t"}\';;\n'
        "*/instance) exit 22;;\n*) echo '[]';;\nesac",
    )
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode != 0
    assert "no spike resource left" not in result.stdout
    assert (tmp_path / TFSTATE).exists()


def test_down_flags_orphan_pvc_volume(tmp_path: Path) -> None:
    """With an unreachable cluster and no recorded PV, a pvc- volume in the spike region keeps down at exit 1."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = stub_down(tmp_path, [{"id": "vol-9", "name": "pvc-x", "region": "DE1"}], pv_ids="", reachable=False)
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "no spike resource left" not in result.stdout
    assert "vol-9" in result.stdout
    assert not [line for line in calls(tmp_path) if line.startswith("kubectl delete")]
    assert (tmp_path / TFSTATE).exists()


def test_down_flags_orphan_mks_volume(tmp_path: Path) -> None:
    """A volume named ovh-managed-kubernetes-<id>-pvc-<uuid> in the spike region keeps down at exit 1."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    name = f"ovh-managed-kubernetes-9y4ese-pvc-{PVC_UUID}"
    env = stub_down(tmp_path, [{"id": "vol-8", "name": name, "region": "DE1"}], pv_ids="", reachable=False)
    result = run_just("kafka-profile-spike-down", env=env)
    assert result.returncode == 1
    assert "no spike resource left" not in result.stdout
    assert "vol-8" in result.stdout
    assert not [line for line in calls(tmp_path) if line.startswith("kubectl delete")]
    assert (tmp_path / TFSTATE).exists()


def render_runtime(home: Path, *hosts: str) -> list[dict[str, object]]:
    """Write the runtime kustomization under a fake HOME and render it with kubectl kustomize."""
    if shutil.which("kubectl") is None:
        pytest.skip("needs kubectl")
    env = write_secrets(home, "dev-project", SPIKE_LINES)
    result = run_just("_kafka-profile-spike-kustomization", *hosts, env=env)
    assert result.returncode == 0, result.stderr
    # Fixed argv, no shell: the path comes from this test.
    rendered = subprocess.run(  # noqa: S603
        ["kubectl", "kustomize", str(home / PROFILE_DIR)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    return [doc for doc in yaml.safe_load_all(rendered.stdout) if isinstance(doc, dict)]


def external_listener(docs: list[dict[str, object]]) -> dict[str, object]:
    """Return the external listener of the rendered Kafka resource."""
    kafka = next(doc for doc in docs if doc["kind"] == "Kafka")
    return next(item for item in kafka["spec"]["kafka"]["listeners"] if item["name"] == "external")


def test_runtime_kustomization_sets_cidr(tmp_path: Path) -> None:
    """The runtime kustomization replaces CHANGE_ME_CLIENT_CIDR with TF_VAR_client_cidr and stays mode 600."""
    docs = render_runtime(tmp_path)
    path = tmp_path / PROFILE_DIR / "kustomization.yaml"
    assert path.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / PROFILE_DIR).stat().st_mode & 0o777 == 0o700
    assert external_listener(docs)["networkPolicyPeers"] == [{"ipBlock": {"cidr": CLIENT_CIDR}}]
    assert "CHANGE_ME_CLIENT_CIDR" not in yaml.safe_dump_all(docs)


def test_runtime_kustomization_stops_connect(tmp_path: Path) -> None:
    """The rendered runtime kustomization has srdp-kafka-connect with replicas 0."""
    docs = render_runtime(tmp_path)
    connect = next(
        doc for doc in docs if doc["kind"] == "Deployment" and doc["metadata"]["name"] == "srdp-kafka-connect"
    )
    assert connect["spec"]["replicas"] == 0
    assert {doc["metadata"]["name"] for doc in docs if doc["kind"] == "KafkaUser"} >= {"spike-probe", "subscriber"}


def test_runtime_kustomization_sets_hosts(tmp_path: Path) -> None:
    """With broker hosts, the external listener advertises each node IP and the bootstrap names all three."""
    configuration = external_listener(render_runtime(tmp_path, *BROKER_HOSTS))["configuration"]
    assert configuration["brokers"] == [
        {"broker": int(item.split("=")[0]), "advertisedHost": item.split("=")[1]} for item in BROKER_HOSTS
    ]
    assert configuration["bootstrap"] == {"alternativeNames": [item.split("=")[1] for item in BROKER_HOSTS]}
    assert configuration["externalTrafficPolicy"] == "Local"


def test_runtime_kustomization_bad_host(tmp_path: Path) -> None:
    """A broker host that is not ID=IPv4 exits 1 and writes no kustomization."""
    env = write_secrets(tmp_path, "dev-project", SPIKE_LINES)
    result = run_just("_kafka-profile-spike-kustomization", "0=host.example", env=env)
    assert result.returncode == 1
    assert "0=host.example" in result.stderr
    assert not (tmp_path / PROFILE_DIR / "kustomization.yaml").exists()


PROFILE_BG_RECIPES = (
    "kafka-profile-spike-up",
    "kafka-profile-spike-down",
    "kafka-profile-spike-upgrade",
    "kafka-profile-spike-fault",
)


def test_bg_runs_profile_spike_recipes(tmp_path: Path) -> None:
    """kafka-spike-bg accepts the profile up, down, upgrade and fault and refuses others."""
    env = write_spike_env(tmp_path)
    logging_stub(tmp_path, "systemd-run")
    for recipe in PROFILE_BG_RECIPES:
        result = run_just("kafka-spike-bg", recipe, env=env)
        assert result.returncode == 0, result.stderr
        assert f"started {recipe}" in result.stdout
    assert len(calls(tmp_path)) == len(PROFILE_BG_RECIPES)
    for recipe in ("kafka-profile-spike-usage", "netproef-destroy"):
        result = run_just("kafka-spike-bg", recipe, env=env)
        assert result.returncode == 1
        assert "is not a spike recipe" in result.stderr
    assert len(calls(tmp_path)) == len(PROFILE_BG_RECIPES)


@pytest.mark.parametrize("docker_host", ["unix:///run/user/1/podman.sock", None], ids=["set", "unset"])
def test_bg_passes_docker_host(tmp_path: Path, docker_host: str | None) -> None:
    """kafka-spike-bg gives the unit DOCKER_HOST when it is set, and leaves it out when it is not."""
    env = write_spike_env(tmp_path)
    env.pop("DOCKER_HOST", None)
    if docker_host is not None:
        env["DOCKER_HOST"] = docker_host
    logging_stub(tmp_path, "systemd-run")
    result = run_just("kafka-spike-bg", "kafka-profile-spike-down", env=env)
    assert result.returncode == 0, result.stderr
    call = calls(tmp_path)[0]
    assert f"--setenv=HOME={tmp_path} " in call
    if docker_host is None:
        assert "DOCKER_HOST" not in call
    else:
        assert f"--setenv=DOCKER_HOST={docker_host} " in call


def test_bg_wait_accepts_profile_recipes(tmp_path: Path) -> None:
    """kafka-spike-bg-wait accepts kafka-profile-spike-up and still refuses bad names."""
    logs = tmp_path / CFG / "kafka-spike-logs"
    logs.mkdir(parents=True)
    for suffix, text in (("start", "1000\n"), ("end", "1010\n"), ("rc", "0\n"), ("log", "x\n")):
        (logs / f"kafka-profile-spike-up.{suffix}").write_text(text)
    env = home_env(tmp_path)
    result = run_just("kafka-spike-bg-wait", "kafka-profile-spike-up", "1", env=env)
    assert result.returncode == 0, result.stderr
    assert "duration: 10 s" in result.stdout
    for name in ("kafka-profile-x", "kafka-profile-spike-up;id", "profile-spike-up"):
        result = run_just("kafka-spike-bg-wait", name, "1", env=env)
        assert result.returncode == 1
        assert "bad recipe" in result.stderr


def test_fault_accepts_only_broker_or_node(tmp_path: Path) -> None:
    """kafka-profile-spike-fault exits 1 for a kind other than broker or node."""
    env = home_env(tmp_path)
    result = run_just("kafka-profile-spike-fault", "zone", env=env)
    assert result.returncode == 1
    assert "zone" in result.stderr
    for kind in ("broker", "node"):
        result = run_just("kafka-profile-spike-fault", kind, env=env)
        assert result.returncode == 1
        assert "unknown kind" not in result.stderr
        assert "not found" in result.stderr


def test_fault_node_fails_when_pod_stays_ready(tmp_path: Path) -> None:
    """When the broker pod never goes unready after the reboot, the node fault exits 1 and logs only that."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    pdir = tmp_path / PROFILE_DIR
    pdir.mkdir(mode=0o700)
    (pdir / "kubeconfig").write_text("dummy\n")
    ready = [{"type": "Ready", "status": "True"}]
    pod = {"status": {"conditions": ready}}
    kafka = {"metadata": {"generation": 1}, "status": {"observedGeneration": 1, "conditions": ready}}
    logging_stub(
        tmp_path,
        "kubectl",
        'case "$*" in\n'
        '"get pods "*) printf srdp-kafka-brokers-0;;\n'
        '"get pod "*nodeName*) printf node-0;;\n'
        f"\"get pod \"*) echo '{json.dumps(pod)}';;\n"
        f"\"get kafka \"*) echo '{json.dumps(kafka)}';;\n"
        "esac",
    )
    logging_stub(tmp_path, "tofu", 'case "$*" in "output -raw cluster_id") printf c1;; esac')
    logging_stub(tmp_path, "sleep")
    logging_stub(
        tmp_path,
        "curl",
        'case "$*" in\n'
        '*oauth2*) cat >/dev/null; echo \'{"access_token":"t"}\';;\n'
        '*/nodepool) echo \'[{"id":"p1","name":"platform-kafka-profile-spike-pool"}]\';;\n'
        '*/nodes) echo \'[{"name":"node-0","instanceId":"i1"}]\';;\n'
        "esac",
    )
    result = run_just("kafka-profile-spike-fault", "node", env=env)
    assert [line for line in calls(tmp_path) if line.startswith("curl") and "/instance/i1/reboot" in line]
    assert result.returncode == 1
    assert calls(tmp_path).count("sleep 5") == 60
    after_reboot = result.stdout[result.stdout.index("hard reboot") :].splitlines()[1:]
    assert len(after_reboot) == 1, result.stdout
    assert after_reboot[0].endswith("pod srdp-kafka-brokers-0 stayed Ready for 300 s")


def test_upgrade_refuses_unknown_version(tmp_path: Path) -> None:
    """kafka-profile-spike-upgrade exits 1 for a Kafka version outside the table."""
    result = run_just("kafka-profile-spike-upgrade", "4.2.0", env=home_env(tmp_path))
    assert result.returncode == 1
    assert "4.2.0" in result.stderr


def test_upgrade_patches_both_versions(tmp_path: Path) -> None:
    """Upgrade to 4.4.0 patches version and metadataVersion 4.4-IV2 and ends when the brokers run 4.4.0."""
    if shutil.which("jq") is None:
        pytest.skip("needs jq")
    env = write_spike_env(tmp_path)
    pdir = tmp_path / PROFILE_DIR
    pdir.mkdir(mode=0o700)
    (pdir / "kubeconfig").write_text("dummy\n")
    ready = [{"type": "Ready", "status": "True"}]
    kafka = {
        "metadata": {"generation": 2},
        "status": {
            "observedGeneration": 2,
            "kafkaVersion": "4.4.0",
            "kafkaMetadataVersion": "4.4-IV2",
            "conditions": ready,
        },
    }
    pod = {"metadata": {"annotations": {"strimzi.io/kafka-version": "4.4.0"}}, "status": {"conditions": ready}}
    logging_stub(
        tmp_path,
        "kubectl",
        'case "$*" in\n'
        f"\"get kafka \"*) echo '{json.dumps(kafka)}';;\n"
        f"\"get pods \"*) echo '{json.dumps({'items': [pod, pod, pod]})}';;\n"
        "esac",
    )
    result = run_just("kafka-profile-spike-upgrade", "4.4.0", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    patch = next(line for line in calls(tmp_path) if line.startswith("kubectl patch kafka srdp-kafka"))
    assert patch.endswith('-p {"spec":{"kafka":{"version":"4.4.0","metadataVersion":"4.4-IV2"}}}')
    assert "upgrade to 4.4.0 done" in result.stdout


SPIKE_USERS = ("spike-connect", "spike-dagster", "spike-camel", "spike-probe", "subscriber")
NODE_IPS = ("192.0.2.10", "192.0.2.11", "192.0.2.12")
NODE_PORT = 31000


def write_cluster_data(home: Path) -> Path:
    """Write the kubectl answers of a Ready spike cluster with a self-signed cert and key, and return their dir."""
    data = home / "data"
    data.mkdir()
    # Fixed argv, no shell: every argument comes from this test module.
    subprocess.run(  # noqa: S603
        [
            *["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=spike", "-days", "1"],
            *["-keyout", str(data / "user.key"), "-out", str(data / "user.crt")],
        ],
        capture_output=True,
        check=True,
    )
    ready = [{"type": "Ready", "status": "True"}]
    nodes = [
        {"metadata": {"name": f"node-{i}"}, "status": {"addresses": [{"type": "InternalIP", "address": ip}]}}
        for i, ip in enumerate(NODE_IPS)
    ]
    pods = [{"metadata": {"name": f"srdp-kafka-brokers-{i}"}, "spec": {"nodeName": f"node-{i}"}} for i in range(3)]
    kafka = {
        "metadata": {"generation": 1},
        "status": {
            "observedGeneration": 1,
            "conditions": ready,
            "listeners": [{"name": "external", "addresses": [{"host": ip, "port": NODE_PORT} for ip in NODE_IPS]}],
        },
    }
    pvs = [
        {"spec": {"claimRef": {"namespace": "kafka-profile"}, "csi": {"volumeHandle": f"vol-{i}"}}} for i in range(3)
    ]
    for name, doc in (("nodes", {"items": nodes}), ("pods", {"items": pods}), ("kafka", kafka), ("pv", {"items": pvs})):
        (data / f"{name}.json").write_text(json.dumps(doc))
    return data


def stub_up_cluster(home: Path, *, tls_ok: bool) -> dict[str, str]:
    """Stub the API, tofu, helm and a Ready cluster for up; the TLS check passes when tls_ok is set."""
    if shutil.which("jq") is None or shutil.which("openssl") is None:
        pytest.skip("needs jq and openssl")
    env = write_spike_env(home)
    data = write_cluster_data(home)
    stub_up_curl(home, "192.0.2.1", {"GRA11"})
    logging_stub(home, "tofu", 'case "$*" in "output -raw kubeconfig") echo dummy;; esac')
    logging_stub(home, "helm")
    logging_stub(
        home,
        "kubectl",
        'case "$*" in\n'
        f'"get nodes"*) cat {data}/nodes.json;;\n'
        f'"get pods"*) cat {data}/pods.json;;\n'
        f'"get kafka"*) cat {data}/kafka.json;;\n'
        f'"get pv"*) cat {data}/pv.json;;\n'
        f'"get service"*) echo {NODE_PORT};;\n'
        f"*cluster-ca-cert*) base64 < {data}/user.crt;;\n"
        f"*user*crt*) base64 < {data}/user.crt;;\n"
        f"*user*key*) base64 < {data}/user.key;;\n"
        "esac",
    )
    # openssl s_client runs under perl of _limit, so a perl stub decides the TLS check.
    stub(home, "perl", "exit 0" if tls_ok else "exit 1")
    return env


def test_up_writes_client_files(tmp_path: Path) -> None:
    """With a Ready cluster and a passing TLS check, up writes the client files and the PV IDs."""
    env = stub_up_cluster(tmp_path, tls_ok=True)
    result = run_just("kafka-profile-spike-up", env=env)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    pdir = tmp_path / PROFILE_DIR
    secrets_dir = tmp_path / CFG / "kafka-spike"
    for user in SPIKE_USERS:
        for suffix in ("cert", "key", "p12"):
            assert (secrets_dir / f"{user}.{suffix}").stat().st_mode & 0o777 == 0o600
    assert (secrets_dir / "ca.pem").exists()
    env_text = (secrets_dir / "spike.env").read_text()
    assert f"KAFKA_SPIKE_BOOTSTRAP='{NODE_IPS[0]}:{NODE_PORT}'" in env_text
    assert "KAFKA_SPIKE_KEYSTORE_PASSWORD='" in env_text
    assert "KAFKA_SPIKE_LOCAL_PG_PASSWORD='" in env_text
    assert "SSL_ENDPOINT" not in env_text
    assert f"bootstrap.servers={NODE_IPS[0]}:{NODE_PORT}" in (secrets_dir / "connect-worker.properties").read_text()
    assert (pdir / "pv-volumes.txt").read_text() == "vol-0\nvol-1\nvol-2\n"
    assert (pdir / "kubeconfig").stat().st_mode & 0o777 == 0o600
    tls = (pdir / "tls-check.txt").read_text()
    assert tls.splitlines() == [
        "step default",
        "bootstrap ok",
        "broker 0 ok",
        "broker 1 ok",
        "broker 2 ok",
        "result default",
    ]
    assert [line for line in calls(tmp_path) if line.startswith("kubectl apply")] == [f"kubectl apply -k {pdir}"]
    assert not [ip for ip in (*NODE_IPS, "192.0.2.1") if ip in out]


def test_up_falls_back_to_no_hostname_check(tmp_path: Path) -> None:
    """When the TLS check fails twice, up advertises the node IPs, then turns the client hostname check off."""
    env = stub_up_cluster(tmp_path, tls_ok=False)
    result = run_just("kafka-profile-spike-up", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    pdir = tmp_path / PROFILE_DIR
    secrets_dir = tmp_path / CFG / "kafka-spike"
    assert len([line for line in calls(tmp_path) if line.startswith("kubectl apply")]) == 2
    assert f"advertisedHost: {NODE_IPS[2]}" in (pdir / "kustomization.yaml").read_text()
    tls = (pdir / "tls-check.txt").read_text().splitlines()
    assert tls[0] == "step default"
    assert "step advertised-host" in tls
    assert tls[-1] == "result no-hostname-check"
    assert "KAFKA_SPIKE_SSL_ENDPOINT_ALGORITHM='none'" in (secrets_dir / "spike.env").read_text()
    worker = (secrets_dir / "connect-worker.properties").read_text().splitlines()
    for prefix in ("", "producer.", "consumer.", "admin."):
        assert f"{prefix}ssl.endpoint.identification.algorithm=" in worker


def test_access_check_needs_spike_env(tmp_path: Path) -> None:
    """kafka-profile-spike-access-check exits 1 and names spike.env when the client files are missing."""
    result = run_just("kafka-profile-spike-access-check", env=write_spike_env(tmp_path))
    assert result.returncode == 1
    assert "spike.env not found" in result.stderr


def test_access_check_runs_runner_with_stranger(tmp_path: Path) -> None:
    """The recipe makes private stranger files and runs the script in a container with the secrets read-only."""
    if shutil.which("openssl") is None:
        pytest.skip("needs openssl")
    env = write_spike_env(tmp_path)
    secrets_dir = tmp_path / CFG / "kafka-spike"
    secrets_dir.mkdir(parents=True)
    (secrets_dir / "keystore.password").write_text("keystore-password-1\n")
    (secrets_dir / "spike.env").write_text(
        "KAFKA_SPIKE_BOOTSTRAP='192.0.2.9:32100'\nKAFKA_SPIKE_KEYSTORE_PASSWORD='keystore-password-1'\n"
    )
    logging_stub(tmp_path, "docker")
    result = run_just("kafka-profile-spike-access-check", env=env)
    assert result.returncode == 0, result.stderr
    for name in ("stranger.p12", "stranger.key", "stranger-ca.key"):
        assert (secrets_dir / name).stat().st_mode & 0o777 == 0o600
    (call,) = calls(tmp_path)
    assert call.startswith("docker run ")
    assert f"{secrets_dir}:/secrets:ro" in call
    assert "access_check_mtls.py" in call
    assert "--entrypoint uv" in call
    assert "run --no-project --python=3.13 --with=confluent-kafka==2.16.2" in call
    assert "-w /spike" in call
    assert "keystore-password-1" not in call
    assert "192.0.2.9" not in result.stdout + result.stderr
