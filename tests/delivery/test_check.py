# SPDX-License-Identifier: MPL-2.0
"""Tests for the lineage path check and the delivery count."""

import io
import json
import re
import urllib.parse

import pytest
from tests.delivery.fakes import ROUTE

from srdp.delivery.check import (
    LineageGraph,
    check_delivery_path,
    count_deliveries,
    deliveries_query,
    delivery_node_id,
    print_delivery_count,
    upstream_path,
)
from srdp.delivery.model import DeliveryLineageSettings
from srdp.lineage.check import LineageCheckError
from srdp.lineage.sensor import LineageSettings
from srdp.orchestration.check import CheckSettings, GraphQLResponse, OrchestrationCheckError

NAMESPACE = "sftp://receiver.example.test:2222"
SFTP = f"dataset:{NAMESPACE}:/upload/edu"
API = "dataset:https://api.example.test:/students"
STORE = "dataset:postgres://db.example.test:5432:store.public.roster"
DELIVERY_JOB = "job:srdp:edu/roster_delivery"
API_JOB = "job:srdp:roster_api/students"
STORE_JOB = "job:srdp:roster_store"
TARGET = "dataset:ducklake:ducklake.gold.roster"
SETTINGS = DeliveryLineageSettings(sftp_lineage_namespace=NAMESPACE, oeapi_lineage_namespace="https://api.example.test")
EDGES = [
    (DELIVERY_JOB, SFTP),
    (API, DELIVERY_JOB),
    (API_JOB, API),
    (STORE, API_JOB),
    (STORE_JOB, STORE),
    (TARGET, STORE_JOB),
]
PATH = [SFTP, DELIVERY_JOB, API, API_JOB, STORE, STORE_JOB, TARGET]


def _graph_json(edges: list[tuple[str, str]]) -> str:
    """Build a Marquez lineage body where each node lists the edges that end in it."""
    ids = {node for edge in edges for node in edge}
    nodes = [
        {
            "id": node,
            "type": "DATASET" if node.startswith("dataset:") else "JOB",
            "data": {"name": node},
            "inEdges": [{"origin": o, "destination": d} for o, d in edges if d == node],
            "outEdges": [{"origin": o, "destination": d} for o, d in edges if o == node],
        }
        for node in sorted(ids)
    ]
    return json.dumps({"graph": nodes})


GRAPH = LineageGraph.model_validate_json(_graph_json(EDGES))
GRAPH_WITHOUT_STORE_EDGE = LineageGraph.model_validate_json(_graph_json([e for e in EDGES if e[1] != STORE]))


def _materializations(*ce_ids: str) -> GraphQLResponse:
    return {
        "data": {
            "assetOrError": {
                "assetMaterializations": [
                    {
                        "metadataEntries": [
                            {"label": "edu/run_id", "text": "x"},
                            {"label": "edu/ce_id", "text": ce_id},
                            {"label": "dagster/row_count"},
                        ]
                    }
                    for ce_id in ce_ids
                ]
            }
        }
    }


def test_path_found_upstream() -> None:
    """The path goes from the receiver dataset back to the target."""
    assert upstream_path(GRAPH, SFTP, TARGET) == PATH


def test_broken_chain_gives_none() -> None:
    """Without the store edge the target is not reached."""
    assert upstream_path(GRAPH_WITHOUT_STORE_EDGE, SFTP, TARGET) is None


def test_start_without_node_gives_none() -> None:
    """A start node that the graph lacks gives no path."""
    assert upstream_path(GRAPH, "dataset:other:/x", TARGET) is None


def test_node_id_uses_settings_and_route() -> None:
    """The node joins the namespace and the delivery dataset name."""
    assert delivery_node_id(SETTINGS, ROUTE) == "dataset:sftp://receiver.example.test:2222:/upload/edu"


def test_graph_ignores_extra_fields() -> None:
    """Fields beyond id and inEdges do not matter."""
    assert [node.id for node in GRAPH.graph if node.id == SFTP] == [SFTP]


@pytest.fixture
def requested() -> list[str]:
    return []


def _serve(monkeypatch: pytest.MonkeyPatch, body: str, requested: list[str]) -> None:
    def fake_urlopen(url: str, **_kwargs: object) -> io.BytesIO:
        requested.append(url)
        return io.BytesIO(body.encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)


def _check() -> None:
    check_delivery_path(LineageSettings(url="http://marquez.invalid:5000"), SFTP, TARGET)


def test_missing_path_exits_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requested: list[str]
) -> None:
    """A graph without the target writes MISSING and exits 1."""
    _serve(monkeypatch, _graph_json([e for e in EDGES if e[1] != STORE]), requested)
    with pytest.raises(SystemExit) as exit_info:
        _check()
    assert exit_info.value.code == 1
    assert capsys.readouterr().out == f"MISSING: no lineage path from {SFTP} to {TARGET}\n"


def test_found_path_is_written(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requested: list[str]
) -> None:
    """One line per node of the path, and the node id is percent-encoded with depth 20."""
    _serve(monkeypatch, _graph_json(EDGES), requested)
    _check()
    assert capsys.readouterr().out.splitlines() == PATH
    assert requested == [
        f"http://marquez.invalid:5000/api/v1/lineage?nodeId={urllib.parse.quote(SFTP, safe='')}&depth=20"
    ]


def test_bad_graph_raises(monkeypatch: pytest.MonkeyPatch, requested: list[str]) -> None:
    """A body that is not a lineage graph raises LineageCheckError."""
    _serve(monkeypatch, "<html>nope</html>", requested)
    with pytest.raises(LineageCheckError):
        _check()


def test_count_deliveries_matches_ce_id() -> None:
    """Only materializations with that <prefix>/ce_id count."""
    response = _materializations("r1:gold/roster", "r2:gold/roster")
    assert count_deliveries(response, "r1:gold/roster", ROUTE) == 1


def test_deliveries_query_names_the_route_asset() -> None:
    """The query asks for the delivery asset of the route."""
    assert 'assetKey: {path: ["edu", "roster_delivery"]}' in deliveries_query(ROUTE)


def test_deliveries_query_spreads_known_types() -> None:
    """The query spreads only the AssetOrError members of Dagster 1.13 and TextMetadataEntry."""
    spreads = set(re.findall(r"\.\.\. on (\w+)", deliveries_query(ROUTE)))
    assert spreads == {"Asset", "AssetNotFoundError", "TextMetadataEntry"}


def test_count_deliveries_error_raises() -> None:
    """A GraphQL error raises instead of counting zero."""
    with pytest.raises(OrchestrationCheckError, match="boom"):
        count_deliveries({"errors": [{"message": "boom"}]}, "x", ROUTE)


def test_print_delivery_count(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The count of one ce_id comes from the query of the route."""
    queries: list[tuple[str, str]] = []

    def post(url: str, query: str) -> GraphQLResponse:
        queries.append((url, query))
        return _materializations("a", "b", "a")

    monkeypatch.setattr("srdp.delivery.check.post_graphql", post)
    print_delivery_count(CheckSettings(graphql_url="http://dagster.invalid/graphql"), ROUTE, "a")

    assert capsys.readouterr().out == "2\n"
    assert queries == [("http://dagster.invalid/graphql", deliveries_query(ROUTE))]
