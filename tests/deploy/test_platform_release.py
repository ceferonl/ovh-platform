# SPDX-License-Identifier: MPL-2.0
"""Tests for scripts/platform_release.py and the platform-release workflow."""

import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

BASH = shutil.which("bash")

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "platform_release.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "platform-release.yml"
INTEGRATION_CHART = "deploy/kubernetes/integration-chart"
CHARTS = ("srdp-chart", "integration-chart")
INTEGRATION_IMAGE_CONTEXTS = {
    "kafka-connect": "deploy/docker/kafka-connect",
    "uc3": "integration",
    "camel": "integration",
    "soap-stub": "integration",
    "uc3-sftp-receiver": "deploy/docker/uc3-sftp-receiver",
    "gravitee-setup": ".",
}


@pytest.fixture(scope="module")
def platform_release() -> ModuleType:
    """Load scripts/platform_release.py as a module."""
    spec = importlib.util.spec_from_file_location("platform_release", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["platform_release"] = module
    spec.loader.exec_module(module)
    return module


def workflow() -> dict:
    """Load the platform-release workflow. PyYAML reads the key `on` as True."""
    return yaml.safe_load(WORKFLOW.read_text())


def job_scripts(job: str) -> str:
    """Return every `run` script of a workflow job, joined."""
    return "\n".join(step.get("run", "") for step in workflow()["jobs"][job]["steps"])


def run_cli(tag: str) -> subprocess.CompletedProcess[str]:
    """Run `platform_release.py outputs <tag>` from the repo root."""
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "outputs", tag], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(("tag", "version"), [("platform-v0.1.0", "0.1.0"), ("platform-v1.2.3-rc.4", "1.2.3-rc.4")])
def test_release_version_strips_prefix(platform_release: ModuleType, tag: str, version: str) -> None:
    """A valid release tag gives the version without `platform-v`."""
    assert platform_release.release_version(tag) == version


@pytest.mark.parametrize(
    "tag", ["v0.1.0", "platform-v1.0", "platform-v1.0.0-beta", "platform-v1.0.0-rc.1x", "srdp-base-5512ad0"]
)
def test_release_version_rejects_bad_tag(platform_release: ModuleType, tag: str) -> None:
    """A tag outside platform-vX.Y.Z[-rc.N] raises ValueError that names the tag."""
    with pytest.raises(ValueError, match=re.escape(tag)):
        platform_release.release_version(tag)


def test_rc_is_not_stable(platform_release: ModuleType) -> None:
    """Only a version without `-rc.` is stable."""
    assert platform_release.is_stable("0.1.0")
    assert not platform_release.is_stable("0.1.0-rc.1")


def test_registry_comes_from_srdp_toml(platform_release: ModuleType) -> None:
    """The registry is srdp.toml [deploy] project_registry."""
    assert platform_release.project_registry(REPO_ROOT / "srdp.toml") == "ghcr.io/ceferonl"


def test_registry_missing_names_the_key(platform_release: ModuleType, tmp_path: Path) -> None:
    """A srdp.toml without project_registry raises KeyError that names the key."""
    srdp_toml = tmp_path / "srdp.toml"
    srdp_toml.write_text('[deploy]\nregistry = "ghcr.io/srdp-hub"\n')
    with pytest.raises(KeyError, match="project_registry"):
        platform_release.project_registry(srdp_toml)


def test_cli_writes_github_outputs() -> None:
    """The CLI output is what the version job appends to GITHUB_OUTPUT."""
    result = run_cli("platform-v0.1.0-rc.1")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["version=0.1.0-rc.1", "stable=false", "registry=ghcr.io/ceferonl"]


def test_cli_fails_on_bad_tag() -> None:
    """An invalid tag exits 1, names the tag on stderr and writes no outputs."""
    result = run_cli("platform-v1.0")
    assert result.returncode == 1
    assert "platform-v1.0" in result.stderr
    assert result.stdout == ""


def test_workflow_runs_only_on_release_tags() -> None:
    """Only a pushed platform-v* tag starts the workflow."""
    assert workflow()[True] == {"push": {"tags": ["platform-v*"]}}


def test_workflow_builds_the_project_images() -> None:
    """The build matrix holds the eleven project images and their Dockerfiles exist."""
    matrix = workflow()["jobs"]["build"]["strategy"]["matrix"]["include"]
    assert {(m["name"], m["dockerfile"]) for m in matrix} == {
        ("hr", "projects/hr/Dockerfile"),
        ("srdp-oeapi-api", "projects/oeapi/Dockerfile"),
        ("srdp-hr-dashboard", "projects/hr/report/Dockerfile"),
        ("srdp-platform-setup", "deploy/docker/srdp-setup.Dockerfile"),
        ("kafka-connect", "deploy/docker/kafka-connect/Dockerfile"),
        ("uc3", "integration/uc3/Dockerfile"),
        ("camel", "integration/camel/Dockerfile"),
        ("soap-stub", "integration/soap-stub/Dockerfile"),
        ("uc3-sftp-receiver", "deploy/docker/uc3-sftp-receiver/Dockerfile"),
        ("gravitee-setup", "deploy/docker/gravitee-setup.Dockerfile"),
        ("platform-hub", "services/hub/Dockerfile"),
    }
    assert all((REPO_ROOT / m["dockerfile"]).is_file() for m in matrix)
    contexts = {m["name"]: m["context"] for m in matrix}
    assert {name: contexts[name] for name in INTEGRATION_IMAGE_CONTEXTS} == INTEGRATION_IMAGE_CONTEXTS


def test_release_publishes_the_hr_report() -> None:
    """PROJECT_IMAGES names srdp-hr-dashboard, so tag and verify handle it."""
    assert "srdp-hr-dashboard" in workflow()["env"]["PROJECT_IMAGES"].split()


def test_release_publishes_integration_chart(platform_release: ModuleType, tmp_path: Path) -> None:
    """The chart job pins the integration values before packaging, and the matrix builds every image of the chart."""
    steps = workflow()["jobs"]["chart"]["steps"]
    pin = next(
        i for i, s in enumerate(steps) if f'pin-chart {INTEGRATION_CHART}/values.yaml "$VERSION"' in s.get("run", "")
    )
    package = next(i for i, s in enumerate(steps) if "helm package" in s.get("run", ""))
    assert pin < package
    values = tmp_path / "values.yaml"
    values.write_text((REPO_ROOT / INTEGRATION_CHART / "values.yaml").read_text())
    assert platform_release.pin_chart_tags(values, "0.1.0") == 1
    assert yaml.safe_load(values.read_text())["global"]["tag"] == "0.1.0"
    templates = "".join(p.read_text() for p in (REPO_ROOT / INTEGRATION_CHART / "templates").iterdir())
    images = set(re.findall(r'include "integration\.image" \(list \S+ "([^"{}]+)"\)', templates))
    assert images == set(INTEGRATION_IMAGE_CONTEXTS)
    assert images <= set(matrix_images())


def test_workflow_signs_images_and_chart() -> None:
    """Build signs the images, chart signs the chart, verify checks both."""
    assert "cosign sign --yes --recursive" in job_scripts("build")
    assert "cosign sign --yes" in job_scripts("chart")
    assert "cosign verify" in job_scripts("verify")


def test_stable_release_must_be_on_main() -> None:
    """The main check sits in the run script, guarded by stable=true, and build needs version."""
    jobs = workflow()["jobs"]
    step = next(s for s in jobs["version"]["steps"] if "merge-base --is-ancestor" in s.get("run", ""))
    assert "if" not in step
    assert "grep -qx 'stable=true'" in step["run"]
    assert "exit 1" in step["run"]
    assert "version" in jobs["build"]["needs"]


def test_main_check_uses_full_remote_ref() -> None:
    """The main check fetches and compares refs/remotes/origin/main, which no tag can shadow."""
    step = next(s for s in workflow()["jobs"]["version"]["steps"] if "merge-base --is-ancestor" in s.get("run", ""))
    assert "+refs/heads/main:refs/remotes/origin/main" in step["run"]
    assert '--is-ancestor "$GITHUB_SHA" refs/remotes/origin/main' in step["run"]


def test_workflow_never_moves_a_version() -> None:
    """Tag refuses a moved image tag, chart refuses an existing version and reads only known errors as free."""
    assert "refusing to move a version tag" in job_scripts("tag")
    assert "manifest unknown" in job_scripts("tag")
    assert "already exists" in job_scripts("chart")
    assert "manifest unknown" in job_scripts("chart")
    assert "name unknown" in job_scripts("chart")
    assert "docker/login-action" in str(workflow()["jobs"]["chart"])


def test_chart_runs_repo_code_before_login() -> None:
    """In the chart job, just chart-deps, the three pin steps and helm package run before the ghcr login."""
    steps = workflow()["jobs"]["chart"]["steps"]
    login = next(i for i, s in enumerate(steps) if "docker/login-action" in s.get("uses", ""))
    markers = ("just ", "platform_release.py", "helm package")
    repo_code = [i for i, s in enumerate(steps) if any(marker in s.get("run", "") for marker in markers)]
    assert len(repo_code) == 5
    assert max(repo_code) < login


def test_pin_chart_sets_marked_tags(platform_release: ModuleType, tmp_path: Path) -> None:
    """Only lines with the platform-release-tag marker get the version."""
    values = tmp_path / "values-hr.yaml"
    values.write_text('a:\n  tag: "dev" # platform-release-tag\nb:\n  tag: "1.2.3"\n')
    assert platform_release.pin_chart_tags(values, "0.1.0") == 1
    assert values.read_text() == 'a:\n  tag: "0.1.0" # platform-release-tag\nb:\n  tag: "1.2.3"\n'


def test_pin_chart_fails_without_marker(platform_release: ModuleType, tmp_path: Path) -> None:
    """A values file without the marker raises ValueError with its path."""
    values = tmp_path / "values-hr.yaml"
    values.write_text('a:\n  tag: "dev"\n')
    with pytest.raises(ValueError, match=re.escape(str(values))):
        platform_release.pin_chart_tags(values, "0.1.0")


def test_pin_chart_cli_pins_file(tmp_path: Path) -> None:
    """`pin-chart <file> <version>` rewrites the file and exits 0."""
    values = tmp_path / "values-hr.yaml"
    values.write_text('a:\n  tag: "dev" # platform-release-tag\n')
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "pin-chart", str(values), "0.1.0"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert 'tag: "0.1.0" # platform-release-tag' in values.read_text()


def test_chart_is_pinned_before_package() -> None:
    """The chart job pins values-hr.yaml and values-padc.yaml before helm package."""
    steps = workflow()["jobs"]["chart"]["steps"]
    pin = next(i for i, s in enumerate(steps) if "platform_release.py pin-chart" in s.get("run", ""))
    package = next(i for i, s in enumerate(steps) if "helm package" in s.get("run", ""))
    assert pin < package
    assert 'values-hr.yaml "$VERSION"' in steps[pin]["run"]
    padc = next(i for i, s in enumerate(steps) if 'values-padc.yaml "$VERSION"' in s.get("run", ""))
    assert "platform_release.py pin-chart" in steps[padc]["run"]
    assert padc < package


def test_workflow_pins_ovhcloud_overlay() -> None:
    """The chart job pins values-hr.yaml and values-ovhcloud-hr.yaml before helm package."""
    steps = workflow()["jobs"]["chart"]["steps"]
    package = next(i for i, s in enumerate(steps) if "helm package" in s.get("run", ""))
    before = "\n".join(s.get("run", "") for s in steps[:package])
    for name in ("values-hr.yaml", "values-ovhcloud-hr.yaml"):
        assert f'pin-chart deploy/kubernetes/srdp-chart/{name} "$VERSION"' in before


def test_verify_pulls_without_login() -> None:
    """Verify has no login and inspects every ref with --no-creds."""
    verify = workflow()["jobs"]["verify"]
    assert "docker/login-action" not in str(verify)
    assert "--no-creds" in job_scripts("verify")


# A fake skopeo for the tag and verify steps. `inspect` answers per image from
# the file $FAKE_MODES/<image>: "free" (manifest unknown), "free-name" (name
# unknown), "same" (the tag holds the recorded digest), "other" (another digest)
# or "error" (any other registry error). The mode "missing" writes no digest
# file for the image. The fake regctl only appends its arguments to $COPY_LOG.
FAKE_SKOPEO = """#!/usr/bin/env bash
if [ "$1" != inspect ]; then
  echo "unexpected skopeo $1" >&2
  exit 2
fi
ref="${!#}"
image="${ref##*/}"
image="${image%%:*}"
case "$(cat "$FAKE_MODES/$image")" in
  free) echo "manifest unknown: manifest unknown" >&2; exit 1 ;;
  free-name) echo "name unknown: repository name not known to registry" >&2; exit 1 ;;
  same) echo "manifest-$image" ;;
  other) echo "another manifest" ;;
  error) echo "unauthorized: authentication required" >&2; exit 1 ;;
esac
"""
FAKE_REGCTL = """#!/usr/bin/env bash
echo "$*" >> "$COPY_LOG"
"""
FAKE_COSIGN = """#!/usr/bin/env bash
echo "$*" >> "$COSIGN_LOG"
"""
# The fake helm logs each call. `helm push` prints a digest that ends in the length of the chart name.
FAKE_HELM = """#!/usr/bin/env bash
echo "$*" >> "$HELM_LOG"
if [ "$1" = push ]; then
  name="${2##*/}"
  name="${name%-*-*}"
  printf 'Digest: sha256:%064d\\n' "${#name}" >&2
fi
"""
FAKE_REGISTRY = "ghcr.io/example"
FAKE_VERSION = "0.1.0-rc.1"


def matrix_images() -> list[str]:
    """Return the image names of the build matrix, sorted like a glob of digests/."""
    return sorted(m["name"] for m in workflow()["jobs"]["build"]["strategy"]["matrix"]["include"])


def fake_digest(image: str) -> str:
    """Return the digest of the manifest that the fake skopeo prints for `same`."""
    return "sha256:" + hashlib.sha256(f"manifest-{image}\n".encode()).hexdigest()


def run_script(tmp_path: Path, job: str, step_name: str) -> subprocess.CompletedProcess[str]:
    """Run a step with fake registry tools, which read their mode per image or chart from tmp_path/modes."""
    step = next(s for s in workflow()["jobs"][job]["steps"] if s.get("name") == step_name)
    shell_flags = "-eo pipefail" if step.get("shell") == "bash" else "-e"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fakes = (("skopeo", FAKE_SKOPEO), ("regctl", FAKE_REGCTL), ("cosign", FAKE_COSIGN), ("helm", FAKE_HELM))
    for tool, fake in fakes:
        (bin_dir / tool).write_text(fake)
        (bin_dir / tool).chmod(0o755)
    script = tmp_path / "step.sh"
    script.write_text(step["run"])
    env = {
        **{key: str(value) for key, value in workflow().get("env", {}).items()},
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "VERSION": FAKE_VERSION,
        "REGISTRY": FAKE_REGISTRY,
        "GITHUB_REPOSITORY": "example/srdp",
        "GITHUB_REF": "refs/tags/platform-v" + FAKE_VERSION,
        "ACTOR": "example",
        "GITHUB_TOKEN": "synthetic",
        "FAKE_MODES": str(tmp_path / "modes"),
        "COPY_LOG": str(tmp_path / "copies.log"),
        "COSIGN_LOG": str(tmp_path / "cosign.log"),
        "HELM_LOG": str(tmp_path / "helm.log"),
    }
    assert set(step.get("env", {})) <= set(env)
    # Fixed argv, no shell: the script is the workflow step under test.
    return subprocess.run(  # noqa: S603
        [str(BASH), *shell_flags.split(), str(script)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def write_chart_modes(tmp_path: Path, modes: dict[str, str]) -> None:
    """Write the fake registry mode of each chart, `same` unless modes names another."""
    (tmp_path / "modes").mkdir(exist_ok=True)
    for chart in CHARTS:
        (tmp_path / "modes" / chart).write_text(modes.get(chart, "same"))


def run_step(
    tmp_path: Path, job: str, step_name: str, modes: list[str]
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a step with one fake registry mode per matrix image; return the result and the copies."""
    write_chart_modes(tmp_path, {})
    digests = tmp_path / "digests"
    digests.mkdir()
    for image, mode in zip(matrix_images(), modes, strict=True):
        if mode != "missing":
            (digests / image).write_text(fake_digest(image) + "\n")
        (tmp_path / "modes" / image).write_text(mode)
    result = run_script(tmp_path, job, step_name)
    copy_log = tmp_path / "copies.log"
    copies = copy_log.read_text().splitlines() if copy_log.exists() else []
    return result, copies


IMAGE_COUNT = len(matrix_images())


def one_off(rest: str, mode: str, at: int) -> list[str]:
    """Return the mode `rest` for every image, except `mode` for the image at index `at`."""
    modes = [rest] * IMAGE_COUNT
    modes[at] = mode
    return modes


needs_bash = pytest.mark.skipif(BASH is None, reason="bash is not installed")


@needs_bash
@pytest.mark.parametrize(
    "modes",
    [
        ["error"] * IMAGE_COUNT,
        one_off("free", "error", 1),
        one_off("free", "error", 0),
        one_off("free", "error", -1),
    ],
)
def test_tag_stops_on_registry_error(tmp_path: Path, modes: list[str]) -> None:
    """A registry error other than manifest or name unknown fails the step before any copy."""
    result, copies = run_step(tmp_path, "tag", "Tag", modes)
    assert result.returncode != 0
    assert copies == []


@needs_bash
@pytest.mark.parametrize(
    "modes",
    [
        ["other"] * IMAGE_COUNT,
        one_off("free", "other", 1),
        one_off("free", "other", 0),
        one_off("free", "other", -1),
    ],
)
def test_tag_refuses_to_move_a_tag(tmp_path: Path, modes: list[str]) -> None:
    """A version tag at another digest fails the step and no image gets tagged."""
    result, copies = run_step(tmp_path, "tag", "Tag", modes)
    assert result.returncode != 0
    assert copies == []
    assert "refusing to move a version tag" in result.stdout + result.stderr


@needs_bash
@pytest.mark.parametrize(
    "modes",
    [
        ["free"] * IMAGE_COUNT,
        ["free-name"] * IMAGE_COUNT,
        one_off("free", "same", 0),
        one_off("free", "same", -1),
    ],
)
def test_tag_copies_each_free_image(tmp_path: Path, modes: list[str]) -> None:
    """Each image with a free version tag gets exactly one copy from its digest."""
    result, copies = run_step(tmp_path, "tag", "Tag", modes)
    assert result.returncode == 0, result.stderr
    free = [image for image, mode in zip(matrix_images(), modes, strict=True) if mode != "same"]
    assert copies == [
        f"image copy {FAKE_REGISTRY}/{image}@{fake_digest(image)} {FAKE_REGISTRY}/{image}:{FAKE_VERSION}"
        for image in free
    ]


@needs_bash
def test_tag_skips_a_tag_at_its_digest(tmp_path: Path) -> None:
    """A re-run where every tag holds the recorded digest copies nothing and succeeds."""
    result, copies = run_step(tmp_path, "tag", "Tag", ["same"] * IMAGE_COUNT)
    assert result.returncode == 0, result.stderr
    assert copies == []


def test_project_images_match_build_matrix() -> None:
    """The workflow env PROJECT_IMAGES names exactly the images of the build matrix."""
    assert sorted(workflow()["env"]["PROJECT_IMAGES"].split()) == matrix_images()


@needs_bash
@pytest.mark.parametrize(
    "modes",
    [one_off("free", "missing", 0), one_off("free", "missing", 1), one_off("free", "missing", -1)],
)
def test_tag_fails_on_missing_digest(tmp_path: Path, modes: list[str]) -> None:
    """A missing digest file of an expected image fails the tag step before any copy."""
    result, copies = run_step(tmp_path, "tag", "Tag", modes)
    assert result.returncode != 0
    assert copies == []
    assert "is missing" in result.stdout + result.stderr


VERIFY_STEP = "Pull and verify every image and the chart without a login"
REFUSE_STEP = "Refuse an existing chart version"
PUSH_STEP = "Push and sign"


@needs_bash
def test_verify_passes_with_every_digest(tmp_path: Path) -> None:
    """Verify passes when every expected digest file is present and every pull works."""
    result, _ = run_step(tmp_path, "verify", VERIFY_STEP, ["same"] * IMAGE_COUNT)
    assert result.returncode == 0, result.stdout + result.stderr


@needs_bash
@pytest.mark.parametrize(
    "modes",
    [one_off("same", "missing", 0), one_off("same", "missing", 1), one_off("same", "missing", -1)],
)
def test_verify_fails_on_missing_digest(tmp_path: Path, modes: list[str]) -> None:
    """A missing digest file of an expected image fails the verify step."""
    result, _ = run_step(tmp_path, "verify", VERIFY_STEP, modes)
    assert result.returncode != 0
    assert "is missing" in result.stdout + result.stderr


@needs_bash
@pytest.mark.parametrize("chart", CHARTS)
def test_chart_refuses_either_version(tmp_path: Path, chart: str) -> None:
    """An existing version of either chart fails the one check that runs before the first push."""
    write_chart_modes(tmp_path, {"srdp-chart": "free", "integration-chart": "free", chart: "other"})
    result = run_script(tmp_path, "chart", REFUSE_STEP)
    assert result.returncode != 0
    assert f"charts/{chart}:{FAKE_VERSION} already exists" in result.stdout
    names = [s.get("name") for s in workflow()["jobs"]["chart"]["steps"]]
    assert names.index(REFUSE_STEP) < names.index(PUSH_STEP)


@needs_bash
def test_package_step_packages_both_charts(tmp_path: Path) -> None:
    """The Package step packages each chart with the release version into the directory that the push step reads."""
    result = run_script(tmp_path, "chart", "Package")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "helm.log").read_text().splitlines() == [
        "package deploy/kubernetes/srdp-chart --version 0.1.0-rc.1 --destination dist",
        "package deploy/kubernetes/integration-chart --version 0.1.0-rc.1 --destination dist",
    ]


@needs_bash
def test_chart_push_signs_both_charts(tmp_path: Path) -> None:
    """The push step signs each chart by the digest of its own push."""
    result = run_script(tmp_path, "chart", PUSH_STEP)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "cosign.log").read_text().splitlines() == [
        f"sign --yes {FAKE_REGISTRY}/charts/{chart}@sha256:{len(chart):064d}" for chart in CHARTS
    ]


@needs_bash
@pytest.mark.parametrize("chart", CHARTS)
def test_verify_checks_both_charts(tmp_path: Path, chart: str) -> None:
    """A chart that does not pull without a login fails the verify step."""
    (tmp_path / "digests").mkdir()
    for image in matrix_images():
        (tmp_path / "digests" / image).write_text(fake_digest(image) + "\n")
    write_chart_modes(tmp_path, {chart: "error"})
    for image in matrix_images():
        (tmp_path / "modes" / image).write_text("same")
    result = run_script(tmp_path, "verify", VERIFY_STEP)
    assert result.returncode != 0
    assert f"charts/{chart}:{FAKE_VERSION} cannot be pulled" in result.stdout
