"""Check that every image reference and every GitHub Action is pinned by digest or commit SHA."""

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SKIPPED_DIRS = {".venv", "node_modules", ".git", ".claude", "site", "charts"}
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}")
CHART_VERSION = re.compile(r"\d+\.\d+\.\d+")
GITOPS_OPENMETADATA = REPO_ROOT / "deploy/gitops/openmetadata"
# The images SRDP builds are tagged with the release version or dev, never by digest.
OWN_IMAGE = re.compile(
    r"\$\{SRDP_(PLATFORM_)?REGISTRY|^local-|^ghcr\.io/srdp-hub/|^srdp-(camel|flink|registry)-spike/|^kafka-spike/"
)


# Structured chart images that SRDP builds, which follow the release version.
PROJECT_REGISTRY = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["deploy"]["project_registry"]
OWN_CHART_IMAGE = re.compile(rf"^ghcr\.io/srdp-hub/|/cbs-example:|^{re.escape(PROJECT_REGISTRY)}/")
# The scalar values that YAML reads as null.
YAML_NULL_FORMS = {"", "~", "null", "Null", "NULL"}


class ComposeLoader(yaml.SafeLoader):
    """A safe YAML loader that also reads the Compose merge tags !override and !reset."""


def construct_merge_tag(loader: yaml.SafeLoader, node: yaml.Node) -> object:
    """Return the plain value of a node that carries a Compose merge tag."""
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if node.value in YAML_NULL_FORMS:
        return None
    return loader.construct_scalar(node)


ComposeLoader.add_constructor("!override", construct_merge_tag)
ComposeLoader.add_constructor("!reset", construct_merge_tag)


GIT_CHECK_IGNORE_OK = {0, 1}


def ignored_by_git(paths: list[Path], root: Path) -> set[Path]:
    """Return the paths that .gitignore excludes and that git does not track.

    Args:
        paths: Paths below root.
        root: Directory in which git runs.

    Returns:
        The subset of paths that git ignores.

    Raises:
        RuntimeError: When git cannot tell, for example outside a git repo.
    """
    relative = [path.relative_to(root).as_posix() for path in paths]
    result = subprocess.run(
        ["git", "check-ignore", "--stdin", "-z"],  # noqa: S607
        cwd=root,
        input="\0".join(relative),
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in GIT_CHECK_IGNORE_OK:
        message = f"git check-ignore failed in {root} with exit {result.returncode}: {result.stderr.strip()}"
        raise RuntimeError(message)
    return {root / part for part in result.stdout.split("\0") if part}


def repo_files(*patterns: str, root: Path = REPO_ROOT) -> list[Path]:
    """Return the repo files matching the patterns, without vendored directories and gitignored files."""
    candidates = [
        path
        for pattern in patterns
        for path in root.glob(pattern)
        if not SKIPPED_DIRS & set(path.relative_to(root).parts)
    ]
    if not candidates:
        return []
    ignored = ignored_by_git(candidates, root)
    return [path for path in candidates if path not in ignored]


def test_every_dockerfile_base_image_has_a_digest() -> None:
    """A tag can move to another image, a digest cannot."""
    unpinned = []
    for path in repo_files("**/Dockerfile", "**/*.Dockerfile"):
        stages = set()
        for line in path.read_text().splitlines():
            match = re.match(r"^FROM\s+(\S+)(?:\s+AS\s+(\S+))?", line, re.IGNORECASE)
            if match:
                if match[1] not in stages and not DIGEST.search(match[1]):
                    unpinned.append(f"{path.relative_to(REPO_ROOT)}: {match[1]}")
                if match[2]:
                    stages.add(match[2])
            copy = re.match(r"^COPY\s+--from=(\S+)", line)
            if copy and "/" in copy[1] and copy[1] not in stages and not DIGEST.search(copy[1]):
                unpinned.append(f"{path.relative_to(REPO_ROOT)}: {copy[1]}")
    assert not unpinned, unpinned


def test_every_remote_add_has_a_checksum() -> None:
    """A download in a Dockerfile can change on the server, a checksum fails the build then."""
    unchecked = [
        f"{path.relative_to(REPO_ROOT)}: {line}"
        for path in repo_files("**/Dockerfile", "**/*.Dockerfile")
        for line in path.read_text().splitlines()
        if re.match(r"^ADD\s.*https?://", line) and not re.search(r"--checksum=sha256:[0-9a-f]{64}\s", line)
    ]
    assert not unchecked, unchecked


def test_every_compose_image_has_a_digest() -> None:
    """Third-party images in the Compose files are pinned, the images SRDP builds follow the release version."""
    unpinned = []
    for path in [*repo_files("deploy/docker/docker-compose*.yml"), *repo_files("spikes/*/compose.yml")]:
        # ComposeLoader subclasses SafeLoader and only adds the two Compose merge tags.
        services = yaml.load(path.read_text(), Loader=ComposeLoader).get("services", {})  # noqa: S506
        for name, service in services.items():
            image = service.get("image")
            if image and not OWN_IMAGE.search(image) and not DIGEST.search(image):
                unpinned.append(f"{path.name} {name}: {image}")
    assert not unpinned, unpinned


def chart_images(node: object, trail: str = "") -> list[tuple[str, str]]:
    """Collect the image references in a chart values tree as (path, reference)."""
    found: list[tuple[str, str]] = []
    if isinstance(node, dict):
        image = node.get("image")
        if isinstance(image, dict) and "tag" in image and "repository" not in image and "registry" not in image:
            found.append((f"{trail}.image", f"tag={image['tag']}"))
        elif isinstance(image, dict) and "repository" in image and ("tag" in image or "digest" in image):
            digest = f"@{image['digest']}" if "digest" in image else ""
            found.append((f"{trail}.image", f"{image['repository']}:{image.get('tag', '')}{digest}"))
        for key, value in node.items():
            if key == "image" and isinstance(value, str):
                found.append((f"{trail}.image", value))
            else:
                found += chart_images(value, f"{trail}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found += chart_images(value, f"{trail}[{index}]")
    return found


def unpinned_images(values: object) -> list[str]:
    """Return the images of a values tree without a digest that SRDP does not build."""
    return [
        f"{where}: {reference}"
        for where, reference in chart_images(values)
        if not (
            "release-tag" in reference
            or reference == "tag=dev"
            or DIGEST.search(reference)
            or OWN_CHART_IMAGE.search(reference)
        )
    ]


def test_every_chart_image_has_a_digest() -> None:
    """Images with a literal reference in a values file carry a digest, except the ones SRDP builds."""
    unpinned = [
        f"{path.relative_to(REPO_ROOT)} {image}"
        for path in repo_files("deploy/kubernetes/*-chart/values*.yaml")
        for image in unpinned_images(yaml.safe_load(path.read_text()))
    ]
    assert not unpinned, unpinned


def test_every_gitops_release_image_has_a_digest() -> None:
    """An image in spec.values of a HelmRelease carries a digest, except the ones SRDP builds."""
    releases = [
        (path, document)
        for path in repo_files("deploy/gitops/**/*.yaml")
        for document in yaml.safe_load_all(path.read_text())
        if isinstance(document, dict) and document.get("kind") == "HelmRelease"
    ]
    values = [(path, release.get("spec", {}).get("values")) for path, release in releases]
    assert [image for _, tree in values for image in chart_images(tree)], "no image found, so nothing was checked"
    unpinned = [f"{path.relative_to(REPO_ROOT)} {image}" for path, tree in values for image in unpinned_images(tree)]
    assert not unpinned, unpinned


def helm_releases(folder: Path) -> list[dict]:
    """Return the HelmRelease documents in the yaml files below a folder."""
    documents = [
        document
        for path in sorted([*folder.rglob("*.yaml"), *folder.rglob("*.yml")])
        for document in yaml.safe_load_all(path.read_text())
    ]
    return [document for document in documents if isinstance(document, dict) and document.get("kind") == "HelmRelease"]


def test_every_gitops_openmetadata_image_has_a_digest() -> None:
    """Each HelmRelease in the OpenMetadata folder has an image tag with a digest and a chart version, and there is one."""
    releases = helm_releases(GITOPS_OPENMETADATA)
    assert releases, "no HelmRelease found in deploy/gitops/openmetadata"
    unpinned = []
    for release in releases:
        name = release["metadata"]["name"]
        tag = release["spec"].get("values", {}).get("image", {}).get("tag", "")
        if not DIGEST.search(tag):
            unpinned.append(f"{name} image.tag: {tag!r}")
        version = str(release["spec"]["chart"]["spec"]["version"])
        if not CHART_VERSION.fullmatch(version):
            unpinned.append(f"{name} chart version: {version!r}")
    assert not unpinned, unpinned


def test_every_workflow_action_is_pinned_to_a_commit() -> None:
    """A tag such as v4 can move to different code, a commit SHA cannot."""
    unpinned = []
    for path in repo_files(".github/workflows/*.yml"):
        for line in path.read_text().splitlines():
            match = re.match(r"^\s*-?\s*uses:\s*(\S+)", line)
            if match and not match[1].startswith("./") and not re.search(r"@[0-9a-f]{40}$", match[1]):
                unpinned.append(f"{path.name}: {match[1]}")
    assert not unpinned, unpinned


def test_every_pre_commit_hook_is_pinned_to_a_commit() -> None:
    """The hooks run on every developer machine and in CI, so a movable tag would change that code."""
    config = yaml.safe_load((REPO_ROOT / ".pre-commit-config.yaml").read_text())
    unpinned = [
        repo["repo"]
        for repo in config["repos"]
        if repo["repo"] != "local" and not re.fullmatch(r"[0-9a-f]{40}", repo["rev"])
    ]
    assert not unpinned, unpinned


def test_every_published_image_is_also_built_and_scanned_on_pull_requests() -> None:
    """A release publishes only images that the check job builds and scans first."""
    jobs = yaml.safe_load((REPO_ROOT / ".github/workflows/images.yml").read_text())["jobs"]
    checked = {tuple(sorted(entry.items())) for entry in jobs["check"]["strategy"]["matrix"]["include"]}
    published = {tuple(sorted(entry.items())) for entry in jobs["build"]["strategy"]["matrix"]["include"]}
    assert published, "the build job publishes nothing"
    assert published <= checked, published - checked


def test_chart_images_collects_structured_references() -> None:
    """A structured image with a tag but no digest is found, so the pinning test can fail it."""
    values = {"busybox": {"image": {"repository": "docker.io/busybox", "tag": "latest"}}}
    assert chart_images(values) == [(".busybox.image", "docker.io/busybox:latest")]


def test_compose_loader_reads_null_merge_tags() -> None:
    """A null value behind !reset or !override loads as None, a list behind !override stays a list."""
    loaded = yaml.load("a: !reset null\nb: !reset\nc: !override [x]\n", Loader=ComposeLoader)  # noqa: S506
    assert loaded == {"a": None, "b": None, "c": ["x"]}


GIT_ENV_NAMES = ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")


@pytest.fixture
def git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repo with a gitignored file, a tracked file and a tracked file that .gitignore matches."""
    if shutil.which("git") is None:
        pytest.skip("needs git")
    for name in GIT_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)  # noqa: S607
    (tmp_path / ".gitignore").write_text("values-prod.yaml\nvalues-platform.yaml\n")
    for name in ("values.yaml", "values-prod.yaml", "values-platform.yaml"):
        (tmp_path / name).write_text("a: 1\n")
    subprocess.run(["git", "add", "-f", "values-platform.yaml"], cwd=tmp_path, check=True)  # noqa: S607
    return tmp_path


def test_repo_files_skips_gitignored_file(git_repo: Path) -> None:
    """A local, gitignored values-prod.yaml is not checked, a file from git still is."""
    found = {path.name for path in repo_files("values*.yaml", root=git_repo)}
    assert "values-prod.yaml" not in found
    assert "values.yaml" in found


def test_repo_files_keeps_tracked_ignored_file(git_repo: Path) -> None:
    """A tracked file that matches .gitignore stays in the check."""
    assert "values-platform.yaml" in {path.name for path in repo_files("values*.yaml", root=git_repo)}


def test_ignored_by_git_fails_outside_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a git repo the check cannot tell what is ignored, so it fails loudly."""
    if shutil.which("git") is None:
        pytest.skip("needs git")
    for name in GIT_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    with pytest.raises(RuntimeError, match="git check-ignore failed"):
        ignored_by_git([tmp_path / "values.yaml"], tmp_path)


def test_traefik_pins_are_equal() -> None:
    """Every pinned Traefik under deploy/ has one version, the mirror source included."""
    text = "\n".join(p.read_text() for p in (REPO_ROOT / "deploy").rglob("*.y*ml") if "charts" not in p.parts)
    versions = set(re.findall(r"traefik:v?(\d[\d.]*)@", text))
    versions |= {v.lstrip("v") for v in re.findall(r'tag: "?(v3\.\d+\.\d+)"?', text)}
    tofu = "\n".join(
        p.read_text() for p in (REPO_ROOT / "deploy/opentofu").rglob("*.tf") if ".terraform" not in p.parts
    )
    vm_pins = re.findall(r'traefik_version\s*=\s*"([^"]+)"', tofu)
    assert vm_pins, "no traefik_version found under deploy/opentofu"
    versions |= set(vm_pins)
    assert versions == {"3.8.3"}
