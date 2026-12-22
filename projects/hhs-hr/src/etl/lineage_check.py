# SPDX-License-Identifier: MPL-2.0
"""Check that every hhs-hr asset is a job in Marquez and every DuckLake asset a dataset."""

import importlib
import logging
import sys
import urllib.error
import urllib.request
from collections.abc import Collection, Iterable

import dagster as dg
from pydantic import BaseModel, ValidationError

from etl.gold_ods import ODS_IO_MANAGER_KEY
from etl.lineage import LineageSettings
from srdp.io.ducklake import asset_key_path_to_table_ref

logger = logging.getLogger(__name__)

# Must equal the namespaces in srdp.lineage.openlineage_bridge.
JOB_NAMESPACE = "srdp"
DATASET_NAMESPACE = "ducklake"
LIST_LIMIT = 1000
REQUEST_TIMEOUT_SECONDS = 30
ERROR_BODY_PREVIEW_CHARS = 200


class LineageCheckError(Exception):
    """Marquez returned an error or an unexpected response."""


class MarquezNames(BaseModel):
    """The names of the jobs or datasets that Marquez lists in one namespace."""

    names: set[str]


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


def expected_names(
    asset_keys: Iterable[dg.AssetKey], ods_keys: Collection[dg.AssetKey] = ()
) -> tuple[set[str], set[str]]:
    """Derive the job names and dataset names that the assets must have in Marquez.

    Args:
        asset_keys: The asset keys of the code location.
        ods_keys: The keys that need a job but no DuckLake dataset.

    Returns:
        The job names and the dataset names.
    """
    keys = list(asset_keys)
    return (
        {key.to_user_string() for key in keys},
        {asset_key_path_to_table_ref(list(key.path)) for key in keys if key not in ods_keys},
    )


def missing_lines(expected: tuple[set[str], set[str]], jobs: MarquezNames, datasets: MarquezNames) -> list[str]:
    """Describe each expected job and dataset that Marquez lacks.

    Args:
        expected: The expected job names and dataset names.
        jobs: The jobs that Marquez lists.
        datasets: The datasets that Marquez lists.

    Returns:
        One sorted line per missing job and dataset.
    """
    expected_jobs, expected_datasets = expected
    lines = [f"job {JOB_NAMESPACE}:{name}" for name in expected_jobs - jobs.names]
    lines += [f"dataset {DATASET_NAMESPACE}:{name}" for name in expected_datasets - datasets.names]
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
    url = f"{base_url.rstrip('/')}/api/v1/namespaces/{namespace}/{key}?limit={LIST_LIMIT}"
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            raw = response.read()
    except urllib.error.HTTPError as err:
        preview = err.read()[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"HTTP {err.code} from {url}: {preview}"
        raise LineageCheckError(msg) from err
    return parse_names(raw, key, url)


def main() -> None:
    """Query Marquez, write the counts and exit 1 when a job or dataset is missing."""
    settings = LineageSettings()
    defs = importlib.import_module("etl.definitions").defs
    assets = [asset for asset in defs.assets or [] if isinstance(asset, dg.AssetsDefinition)]
    expected = expected_names(defs.resolve_asset_graph().get_all_asset_keys(), ods_asset_keys(assets))
    try:
        jobs = _get_names(settings.url, JOB_NAMESPACE, "jobs")
        datasets = _get_names(settings.url, DATASET_NAMESPACE, "datasets")
    except (OSError, LineageCheckError) as err:
        logger.exception("Lineage check failed")
        raise SystemExit(1) from err
    lines = missing_lines(expected, jobs, datasets)
    sys.stdout.write(f"jobs found: {len(expected[0] & jobs.names)} of {len(expected[0])}\n")
    sys.stdout.write(f"datasets found: {len(expected[1] & datasets.names)} of {len(expected[1])}\n")
    for line in lines:
        sys.stdout.write(f"MISSING: {line}\n")
    if lines:
        raise SystemExit(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
