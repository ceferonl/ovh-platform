# SPDX-License-Identifier: MPL-2.0
"""Check that every asset is a job in Marquez and every materializable asset a dataset."""

import logging
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping

import dagster as dg
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetNode
from pydantic import BaseModel, ValidationError

from srdp.lineage.openlineage_bridge import dataset_identity
from srdp.lineage.sensor import LineageSettings
from srdp.ods.assets import ODS_IO_MANAGER_KEY

logger = logging.getLogger(__name__)

# Must equal the namespaces in srdp.lineage.openlineage_bridge.
JOB_NAMESPACE = "srdp"
LIST_LIMIT = 1000
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_CHARS = 200


class LineageCheckError(Exception):
    """Marquez returned an error or an unexpected response."""


class MarquezNames(BaseModel):
    """The names of the jobs or datasets that Marquez lists in one namespace."""

    names: set[str]


_NO_NAMES = MarquezNames(names=set())


class _MarquezItem(BaseModel):
    name: str


class _ListBody(BaseModel):
    jobs: list[_MarquezItem] | None = None
    datasets: list[_MarquezItem] | None = None


def ods_asset_keys(assets: Iterable[dg.AssetsDefinition]) -> set[dg.AssetKey]:
    """Select the assets that write to the ODS, which is not a DuckLake table.

    Args:
        assets: The asset definitions of the code location.

    Returns:
        The keys of the assets with the ODS IO manager key.
    """
    return {
        key
        for definition in assets
        for key in definition.keys
        if definition.get_io_manager_key_for_asset_key(key) == ODS_IO_MANAGER_KEY
    }


def expected_names(nodes: Iterable[BaseAssetNode], namespace: str) -> tuple[set[str], set[tuple[str, str]]]:
    """Derive the job names and datasets that the materializable assets must have in Marquez.

    Args:
        nodes: The asset nodes of the code location. A node that is not materializable is skipped.
        namespace: The lineage namespace of the lake tables.

    Returns:
        The job names and the datasets as (namespace, name).
    """
    materializable = [node for node in nodes if node.is_materializable]
    return (
        {node.key.to_user_string() for node in materializable},
        {dataset_identity(node, namespace=namespace) for node in materializable},
    )


def missing_lines(
    expected: tuple[set[str], set[tuple[str, str]]], jobs: MarquezNames, datasets: Mapping[str, MarquezNames]
) -> list[str]:
    """Describe each expected job and dataset that Marquez lacks.

    Args:
        expected: The expected job names and datasets as (namespace, name).
        jobs: The jobs that Marquez lists.
        datasets: The datasets that Marquez lists, by namespace.

    Returns:
        One sorted line per missing job and dataset.
    """
    expected_jobs, expected_datasets = expected
    lines = [f"job {JOB_NAMESPACE}:{name}" for name in expected_jobs - jobs.names]
    lines += [
        f"dataset {namespace}:{name}"
        for namespace, name in expected_datasets
        if name not in datasets.get(namespace, _NO_NAMES).names
    ]
    return sorted(lines)


def parse_names(raw: bytes, key: str, url: str) -> MarquezNames:
    """Parse a Marquez list response into the names of its items.

    Args:
        raw: The response body.
        key: The key that holds the items, `jobs` or `datasets`.
        url: The requested URL, for the error message.

    Returns:
        The `name` of each item.

    Raises:
        LineageCheckError: The body is not JSON or lacks a list under `key`.
    """
    try:
        body = _ListBody.model_validate_json(raw)
    except (ValidationError, ValueError) as err:
        preview = raw[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"Response from {url} has no list `{key}`: {preview}"
        raise LineageCheckError(msg) from err
    items = getattr(body, key)
    if items is None:
        preview = raw[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"Response from {url} has no list `{key}`: {preview}"
        raise LineageCheckError(msg)
    return MarquezNames(names={item.name for item in items})


def _get_names(base_url: str, namespace: str, key: str) -> MarquezNames:
    url = f"{base_url.rstrip('/')}/api/v1/namespaces/{urllib.parse.quote(namespace, safe='')}/{key}?limit={LIST_LIMIT}"
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            raw = response.read()
    except urllib.error.HTTPError as err:
        preview = err.read()[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"HTTP {err.code} from {url}: {preview}"
        raise LineageCheckError(msg) from err
    return parse_names(raw, key, url)


def check_lineage(settings: LineageSettings, defs: dg.Definitions, namespace: str) -> None:
    """Query Marquez, write the counts and exit 1 when a job or dataset is missing.

    Args:
        settings: The Marquez endpoint.
        defs: The definitions of the code location.
        namespace: The lineage namespace of the lake tables.

    Raises:
        SystemExit: Code 1 when a request fails or a job or dataset is missing.
    """
    expected = expected_names(defs.resolve_asset_graph().asset_nodes, namespace)
    try:
        jobs = _get_names(settings.url, JOB_NAMESPACE, "jobs")
        datasets = {
            namespace: _get_names(settings.url, namespace, "datasets") for namespace in {n for n, _ in expected[1]}
        }
    except (OSError, LineageCheckError) as err:
        logger.exception("Lineage check failed")
        raise SystemExit(1) from err
    lines = missing_lines(expected, jobs, datasets)
    sys.stdout.write(f"jobs found: {len(expected[0] & jobs.names)} of {len(expected[0])}\n")
    found = sum(1 for namespace, name in expected[1] if name in datasets[namespace].names)
    sys.stdout.write(f"datasets found: {found} of {len(expected[1])}\n")
    for line in lines:
        sys.stdout.write(f"MISSING: {line}\n")
    if lines:
        raise SystemExit(1)
