# SPDX-License-Identifier: MPL-2.0
"""Check the lineage path of a delivery in Marquez and count the deliveries in Dagster."""

import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from srdp.delivery.model import DeliveryLineageSettings, DeliveryRoute
from srdp.lineage.check import ERROR_BODY_PREVIEW_CHARS, REQUEST_TIMEOUT_SECONDS, LineageCheckError
from srdp.lineage.sensor import LineageSettings
from srdp.orchestration.check import CheckSettings, GraphQLResponse, OrchestrationCheckError, post_graphql

LINEAGE_DEPTH = 20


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


def delivery_node_id(settings: DeliveryLineageSettings, route: DeliveryRoute) -> str:
    """Build the Marquez node id of the delivery dataset.

    Args:
        settings: The lineage namespaces.
        route: The name of the delivery dataset.

    Returns:
        The node id as ``dataset:<namespace>:<name>``.
    """
    return f"dataset:{settings.sftp_lineage_namespace}:{route.delivery_dataset_name}"


def deliveries_query(route: DeliveryRoute) -> str:
    """Build the GraphQL query of the materializations of the delivery asset.

    Args:
        route: The delivery asset key.

    Returns:
        The query.
    """
    path = ", ".join(f'"{part}"' for part in route.delivery_asset_key.path)
    return (
        f"query {{ assetOrError(assetKey: {{path: [{path}]}}) "
        "{ ... on Asset { assetMaterializations(limit: 1000) "
        "{ metadataEntries { label ... on TextMetadataEntry { text } } } } "
        "... on AssetNotFoundError { message } } }"
    )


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


def count_deliveries(response: GraphQLResponse, ce_id: str, route: DeliveryRoute) -> int:
    """Count the delivery materializations of one source event.

    Args:
        response: The response to ``deliveries_query``.
        ce_id: The ``ce_id`` of the source event.
        route: The metadata prefix.

    Returns:
        The number of materializations with ``<prefix>/ce_id`` equal to ``ce_id``.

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
    label = f"{route.metadata_prefix}/ce_id"
    return sum(
        1
        for materialization in asset.materializations
        if any(entry.label == label and entry.text == ce_id for entry in materialization.metadata_entries)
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


def check_delivery_path(settings: LineageSettings, start: str, target: str) -> None:
    """Write the lineage path from one Marquez node upstream to another.

    Args:
        settings: Where Marquez is.
        start: The node to start from.
        target: The upstream node to reach.

    Raises:
        SystemExit: Code 1 when there is no path.
        LineageCheckError: Marquez answers with an error or without a lineage graph.
        OSError: Marquez is not reachable.
    """
    path = upstream_path(_get_graph(settings.url, start), start, target)
    if path is None:
        sys.stdout.write(f"MISSING: no lineage path from {start} to {target}\n")
        raise SystemExit(1)
    for node in path:
        sys.stdout.write(f"{node}\n")


def print_delivery_count(settings: CheckSettings, route: DeliveryRoute, ce_id: str) -> None:
    """Write the number of delivery materializations of one ``ce_id``.

    Args:
        settings: Where the Dagster GraphQL endpoint is.
        route: The delivery asset key and metadata prefix.
        ce_id: The ``ce_id`` of the source event.

    Raises:
        OrchestrationCheckError: The response holds an error or lacks the materializations.
        OSError: Dagster is not reachable.
    """
    response = post_graphql(settings.graphql_url, deliveries_query(route))
    sys.stdout.write(f"{count_deliveries(response, ce_id, route)}\n")
