# SPDX-License-Identifier: MPL-2.0
"""Check the UC3 lineage path in Marquez and count the deliveries in Dagster.

Without arguments the module follows the lineage from the SFTP dataset back to the gold dataset.
With ``deliveries <ce_id>`` it counts the delivery materializations of one ``ce_id``.
"""

import logging
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from etl.uc3 import DELIVERY_ASSET_KEY, SFTP_DATASET_NAME
from srdp.delivery.model import Uc3LineageSettings
from srdp.io.lake import LakeSettings, lineage_namespace, table_ref
from srdp.lineage.check import ERROR_BODY_PREVIEW_CHARS, REQUEST_TIMEOUT_SECONDS, LineageCheckError
from srdp.lineage.sensor import LineageSettings
from srdp.orchestration.check import CheckSettings, GraphQLResponse, OrchestrationCheckError, post_graphql

logger = logging.getLogger(__name__)

LINEAGE_DEPTH = 20
CE_ID_LABEL = "uc3/ce_id"
EXIT_USAGE = 2
DELIVERIES_ARGS = 2

DELIVERIES_QUERY = (
    "query { assetOrError(assetKey: {path: ["
    + ", ".join(f'"{part}"' for part in DELIVERY_ASSET_KEY.path)
    + "]}) { ... on Asset { assetMaterializations(limit: 1000) "
    "{ metadataEntries { label ... on TextMetadataEntry { text } } } } "
    "... on AssetNotFoundError { message } } }"
)


class Edge(BaseModel):
    """One lineage edge."""

    model_config = ConfigDict(extra="ignore")

    origin: str
    destination: str


class LineageNode(BaseModel):
    """One node of the Marquez lineage graph with the edges that end in it."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    id: str
    in_edges: list[Edge] = Field(default_factory=list, alias="inEdges")


class LineageGraph(BaseModel):
    """The body of ``GET /api/v1/lineage``."""

    model_config = ConfigDict(extra="ignore")

    graph: list[LineageNode]


class _TextEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str
    text: str | None = None


class _Materialization(BaseModel):
    model_config = ConfigDict(extra="ignore")

    metadata_entries: list[_TextEntry] = Field(alias="metadataEntries")


class _Asset(BaseModel):
    model_config = ConfigDict(extra="ignore")

    materializations: list[_Materialization] = Field(alias="assetMaterializations")


def delivery_node_id(settings: Uc3LineageSettings) -> str:
    """Build the Marquez node id of the SFTP dataset.

    Args:
        settings: The lineage namespaces.

    Returns:
        The node id as ``dataset:<namespace>:<name>``.
    """
    return f"dataset:{settings.sftp_lineage_namespace}:{SFTP_DATASET_NAME}"


def gold_node(namespace: str) -> str:
    """Build the Marquez node id of the gold employee dataset.

    Args:
        namespace: The lineage namespace of the lake tables.

    Returns:
        The node id as ``dataset:<namespace>:<name>``.
    """
    return f"dataset:{namespace}:{table_ref(['gold', 'hr_employee'])}"


def upstream_path(graph: LineageGraph, start: str, target: str) -> list[str] | None:
    """Find the shortest path from one node upstream to another.

    Args:
        graph: The lineage graph.
        start: The node to start from.
        target: The upstream node to reach.

    Returns:
        The node ids from ``start`` to ``target``, or None when ``target`` is not upstream of ``start``.
    """
    in_edges = {node.id: [edge.origin for edge in node.in_edges] for node in graph.graph}
    if start not in in_edges:
        return None
    previous: dict[str, str | None] = {start: None}
    queue = deque([start])
    while queue:
        node = queue.popleft()
        if node == target:
            path: list[str] = []
            current: str | None = node
            while current is not None:
                path.append(current)
                current = previous[current]
            return path[::-1]
        for origin in in_edges.get(node, []):
            if origin not in previous:
                previous[origin] = node
                queue.append(origin)
    return None


def count_deliveries(response: GraphQLResponse, ce_id: str) -> int:
    """Count the delivery materializations of one gold event.

    Args:
        response: The response to ``DELIVERIES_QUERY``.
        ce_id: The ``ce_id`` of the gold event.

    Returns:
        The number of materializations with ``uc3/ce_id`` equal to ``ce_id``.

    Raises:
        OrchestrationCheckError: The response holds an error or lacks the materializations.
    """
    errors = response.get("errors")
    if errors:
        msg = "GraphQL error in assetOrError: " + "; ".join(error["message"] for error in errors)
        raise OrchestrationCheckError(msg)
    data = response.get("data")
    result = data.get("assetOrError") if data else None
    if result is None:
        msg = "GraphQL response has no data for assetOrError"
        raise OrchestrationCheckError(msg)
    if "assetMaterializations" not in result:
        msg = f"GraphQL assetOrError returned an error: {result.get('message')}"
        raise OrchestrationCheckError(msg)
    asset = _Asset.model_validate(result)
    return sum(
        1
        for materialization in asset.materializations
        if any(entry.label == CE_ID_LABEL and entry.text == ce_id for entry in materialization.metadata_entries)
    )


def _get_graph(base_url: str, node_id: str) -> LineageGraph:
    query = urllib.parse.urlencode({"nodeId": node_id, "depth": LINEAGE_DEPTH}, quote_via=urllib.parse.quote, safe="")
    url = f"{base_url.rstrip('/')}/api/v1/lineage?{query}"
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            raw = response.read()
    except urllib.error.HTTPError as err:
        preview = err.read()[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"HTTP {err.code} from {url}: {preview}"
        raise LineageCheckError(msg) from err
    try:
        return LineageGraph.model_validate_json(raw)
    except ValidationError as err:
        preview = raw[:ERROR_BODY_PREVIEW_CHARS].decode(errors="replace")
        msg = f"Response from {url} is not a lineage graph: {preview}"
        raise LineageCheckError(msg) from err


def _check_path(target: str) -> None:
    start = delivery_node_id(Uc3LineageSettings())
    try:
        graph = _get_graph(LineageSettings().url, start)
    except (OSError, LineageCheckError) as err:
        logger.exception("UC3 lineage check failed")
        raise SystemExit(1) from err
    path = upstream_path(graph, start, target)
    if path is None:
        sys.stdout.write(f"MISSING: no lineage path from {start} to {target}\n")
        raise SystemExit(1)
    for node in path:
        sys.stdout.write(f"{node}\n")


def _count(ce_id: str) -> None:
    try:
        response = post_graphql(CheckSettings().graphql_url, DELIVERIES_QUERY)
        count = count_deliveries(response, ce_id)
    except (OSError, OrchestrationCheckError) as err:
        logger.exception("UC3 delivery count failed")
        raise SystemExit(1) from err
    sys.stdout.write(f"{count}\n")


def main(argv: Sequence[str]) -> None:
    """Check the lineage path or count the deliveries of one ``ce_id``.

    Args:
        argv: Nothing for the lineage path, or ``deliveries <ce_id>``.

    Raises:
        SystemExit: Code 1 when the path is missing or a request fails, code 2 on a wrong argument.
    """
    if not argv:
        _check_path(gold_node(lineage_namespace(LakeSettings().format)))
    elif len(argv) == DELIVERIES_ARGS and argv[0] == "deliveries":
        _count(argv[1])
    else:
        sys.stderr.write("usage: uc3_check [deliveries <ce_id>]\n")
        raise SystemExit(EXIT_USAGE)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
