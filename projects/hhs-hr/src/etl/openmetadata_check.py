# SPDX-License-Identifier: MPL-2.0
"""Check that OpenMetadata holds every hhs-hr table and the upstream lineage of the platinum table.

Run with ``python -m etl.openmetadata_check``. Exit code 1 means a table or the lineage is missing.
An asset table that does not exist in DuckLake is not expected: the check writes an info line for it and does not fail.
"""

import importlib
import logging
import sys
import urllib.parse
from collections.abc import Collection, Iterable

import dagster as dg
from dagster._core.definitions.assets.graph.base_asset_graph import BaseAssetNode
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from etl.lineage_check import ods_asset_keys
from etl.openmetadata import (
    ADMIN_EMAIL,
    OpenMetadataClient,
    OpenMetadataError,
    OpenMetadataSettings,
    credentials,
    login,
)
from etl.openmetadata_setup import (
    DUCKLAKE_DATABASE,
    DUCKLAKE_SERVICE,
    SOURCE_DATABASE,
    SOURCE_SCHEMA,
    SOURCE_SERVICE,
    ducklake_columns,
    table_requests,
)
from seed.source import TABLES
from srdp.io.ducklake import asset_key_path_to_table_ref

logger = logging.getLogger(__name__)

PLATINUM_FQN = "srdp_ducklake.ducklake.platinum.fte_per_ou"
VERSION_PATH = "/api/v1/system/version"
TABLE_PATH = "/api/v1/tables/name/"
LINEAGE_PATH = "/api/v1/lineage/getLineage"
NOT_FOUND = 404


class CatalogState(BaseModel):
    """What OpenMetadata holds of the expected tables and lineage."""

    version: str
    tables: set[str]
    platinum_upstream_edges: int


class _VersionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str


class _LineageBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    upstream_edges: dict[str, object] = Field(alias="upstreamEdges")


def expected_tables(nodes: Iterable[BaseAssetNode], ods_keys: Collection[dg.AssetKey] = ()) -> set[str]:
    """Derive the table FQNs that OpenMetadata must hold.

    Args:
        nodes: The asset nodes of the code location. A node that is not materializable is skipped.
        ods_keys: The keys of the assets that write to the ODS, which have no DuckLake table.

    Returns:
        The DuckLake table of each materializable asset and the three source tables.
    """
    tables = {
        f"{DUCKLAKE_SERVICE}.{asset_key_path_to_table_ref(list(node.key.path))}"
        for node in nodes
        if node.is_materializable and node.key not in ods_keys
    }
    return tables | {f"{SOURCE_SERVICE}.{SOURCE_DATABASE}.{SOURCE_SCHEMA}.{table}" for table in TABLES}


def split_absent(expected: set[str], ducklake_tables: set[str]) -> tuple[set[str], set[str]]:
    """Split the expected tables into those to check and the DuckLake tables that do not exist.

    Args:
        expected: The expected table FQNs.
        ducklake_tables: The FQNs of the tables that exist in DuckLake.

    Returns:
        The tables to check and the DuckLake tables that are absent. A source table is always checked.
    """
    absent = {fqn for fqn in expected if fqn.startswith(f"{DUCKLAKE_SERVICE}.") and fqn not in ducklake_tables}
    return expected - absent, absent


def missing_lines(expected: set[str], state: CatalogState) -> list[str]:
    """Describe each expected table and the lineage that OpenMetadata lacks.

    Args:
        expected: The expected table FQNs.
        state: What OpenMetadata holds.

    Returns:
        One sorted line per missing table, and one when the platinum table has no upstream edge.
    """
    lines = [f"table {fqn}" for fqn in expected - state.tables]
    if state.platinum_upstream_edges == 0:
        lines.append(f"lineage upstream of {PLATINUM_FQN}")
    return sorted(lines)


def fetch_state(client: OpenMetadataClient, expected: set[str]) -> CatalogState:
    """Read the version, the expected tables and the upstream lineage of the platinum table.

    Args:
        client: The OpenMetadata client.
        expected: The table FQNs to look up.

    Returns:
        What OpenMetadata holds.

    Raises:
        OpenMetadataError: If a call fails, other than a 404 for a table, or a response has an unexpected shape.
    """
    try:
        version = _VersionBody.model_validate(client.call("GET", VERSION_PATH)).version
        found: set[str] = set()
        for fqn in sorted(expected):
            try:
                client.call("GET", TABLE_PATH + urllib.parse.quote(fqn, safe=""))
            except OpenMetadataError as err:
                if err.status != NOT_FOUND:
                    raise
            else:
                found.add(fqn)
        query = urllib.parse.urlencode({"fqn": PLATINUM_FQN, "type": "table", "upstreamDepth": 1, "downstreamDepth": 0})
        lineage = _LineageBody.model_validate(client.call("GET", f"{LINEAGE_PATH}?{query}"))
    except ValidationError as err:
        message = f"Unexpected OpenMetadata response: {err}"
        raise OpenMetadataError(message) from err
    return CatalogState(version=version, tables=found, platinum_upstream_edges=len(lineage.upstream_edges))


def main() -> None:
    """Query OpenMetadata and write the counts.

    Writes ``not in DuckLake: <fqn>`` for an asset table that does not exist in DuckLake.
    Exits 1 when an existing table or the lineage is missing.
    """
    settings = OpenMetadataSettings()
    defs = importlib.import_module("etl.definitions").defs
    assets = [asset for asset in defs.assets or [] if isinstance(asset, dg.AssetsDefinition)]
    expected = expected_tables(defs.resolve_asset_graph().asset_nodes, ods_asset_keys(assets))
    try:
        base_url, password = credentials(settings)
        client = OpenMetadataClient(base_url, login(base_url, ADMIN_EMAIL, password))
        ducklake = {r.fqn for r in table_requests(DUCKLAKE_SERVICE, DUCKLAKE_DATABASE, ducklake_columns())}
        checked, absent = split_absent(expected, ducklake)
        state = fetch_state(client, checked)
    except (OSError, OpenMetadataError) as err:
        logger.exception("OpenMetadata check failed")
        raise SystemExit(1) from err
    lines = missing_lines(checked, state)
    sys.stdout.write(f"version: {state.version}\n")
    sys.stdout.write(f"tables found: {len(checked & state.tables)} of {len(checked)}\n")
    sys.stdout.write(f"platinum upstream edges: {state.platinum_upstream_edges}\n")
    for fqn in sorted(absent):
        sys.stdout.write(f"not in DuckLake: {fqn}\n")
    for line in lines:
        sys.stdout.write(f"MISSING: {line}\n")
    if lines:
        raise SystemExit(1)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
