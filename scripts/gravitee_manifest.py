# SPDX-License-Identifier: MPL-2.0
"""Derive the files to install Gravitee without Flux from its HelmRelease and HelmRepository.

``uv run python scripts/gravitee_manifest.py <out_dir>`` writes ``values.yaml`` and ``kustomization.yaml``
in ``<out_dir>`` and prints one line, ``<repo-url> <chart> <version>``. The kustomization takes the
rendered chart from ``<out_dir>/gravitee.yaml`` and sets the images of the post renderers.
"""

import sys
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

BASE = Path(__file__).resolve().parents[1] / "deploy" / "gitops" / "integration" / "base"
HELMRELEASE = BASE / "helmrelease-gravitee.yaml"
HELMREPOSITORY = BASE / "helmrepository-gravitee.yaml"
RENDERED = "gravitee.yaml"


class Image(BaseModel):
    """An image override of Kustomize."""

    model_config = ConfigDict(extra="forbid")

    name: str
    newTag: str  # noqa: N815  # key of Kustomize
    digest: str


class Kustomize(BaseModel):
    """The Kustomize post renderer. Only ``images`` is supported."""

    model_config = ConfigDict(extra="forbid")

    images: list[Image]


class PostRenderer(BaseModel):
    """A post renderer of a HelmRelease."""

    model_config = ConfigDict(extra="forbid")

    kustomize: Kustomize


class ChartSpec(BaseModel):
    """The chart of a HelmRelease."""

    chart: str
    version: str


class Chart(BaseModel):
    """The chart template of a HelmRelease."""

    spec: ChartSpec


class ReleaseSpec(BaseModel):
    """The parts of a HelmRelease spec that an install without Flux needs."""

    chart: Chart
    postRenderers: list[PostRenderer]  # noqa: N815  # key of Flux
    values: dict[str, object]


class Metadata(BaseModel):
    """The metadata of a HelmRelease."""

    namespace: str


class HelmRelease(BaseModel):
    """A Flux HelmRelease."""

    metadata: Metadata
    spec: ReleaseSpec


class RepositorySpec(BaseModel):
    """The spec of a HelmRepository."""

    url: str


class HelmRepository(BaseModel):
    """A Flux HelmRepository."""

    spec: RepositorySpec


def kustomization(release: HelmRelease) -> dict[str, object]:
    """Return the kustomization that sets the namespace and the images on the rendered chart."""
    return {
        "apiVersion": "kustomize.config.k8s.io/v1beta1",
        "kind": "Kustomization",
        "namespace": release.metadata.namespace,
        "resources": [RENDERED],
        "images": [
            image.model_dump() for renderer in release.spec.postRenderers for image in renderer.kustomize.images
        ],
    }


def main(argv: list[str]) -> None:
    """Write the values and the kustomization, and print the chart reference.

    Args:
        argv: The path of an existing output directory.

    Raises:
        ValueError: If a source lacks a key, or has a post renderer other than Kustomize images.
    """
    if len(argv) != 1:
        msg = "usage: gravitee_manifest.py <out_dir>"
        raise SystemExit(msg)
    out_dir = Path(argv[0])
    release = HelmRelease.model_validate(yaml.safe_load(HELMRELEASE.read_text()))
    repository = HelmRepository.model_validate(yaml.safe_load(HELMREPOSITORY.read_text()))
    for name, document in (("values.yaml", release.spec.values), ("kustomization.yaml", kustomization(release))):
        (out_dir / name).write_text(yaml.safe_dump(document, sort_keys=False))
    chart = release.spec.chart.spec
    sys.stdout.write(f"{repository.spec.url} {chart.chart} {chart.version}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
