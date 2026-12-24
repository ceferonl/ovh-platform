# SPDX-License-Identifier: MPL-2.0
"""Tests for the UC3 lineage path check and the delivery count."""

import io
import json
import re
import urllib.parse

import pytest

from srdp.delivery.check import (
    DELIVERIES_QUERY,
    LineageGraph,
    count_deliveries,
    delivery_node_id,
    gold_node,
    main,
    upstream_path,
)
from srdp.delivery.model import Uc3LineageSettings
from srdp.orchestration.check import GraphQLResponse, OrchestrationCheckError

NAMESPACE = "sftp://uc3-sftp-receiver:2222"
SFTP = f"dataset:{NAMESPACE}:/upload/hr"
API = "dataset:https://api.example.test:/persons"
ODS = "dataset:postgres://postgres:5432:ods.public.hr_employee"
DELIVERY_JOB = "job:srdp:uc3/hr_csv_delivery"
API_JOB = "job:srdp:oeapi/oeapi_persons"
ODS_JOB = "job:srdp:gold_ods"
SETTINGS = Uc3LineageSettings(sftp_lineage_namespace=NAMESPACE, oeapi_lineage_namespace="https://api.example.test")
GOLD_NODE = gold_node("ducklake")
EDGES = [
    (DELIVERY_JOB, SFTP),
    (API, DELIVERY_JOB),
    (API_JOB, API),
    (ODS, API_JOB),
    (ODS_JOB, ODS),
    (GOLD_NODE, ODS_JOB),
]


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
GRAPH_WITHOUT_ODS_EDGE = LineageGraph.model_validate_json(_graph_json([e for e in EDGES if e[1] != ODS]))


def _materializations(*ce_ids: str) -> GraphQLResponse:
    return {
        "data": {
            "assetOrError": {
                "assetMaterializations": [
                    {
                        "metadataEntries": [
                            {"label": "uc3/run_id", "text": "x"},
                            {"label": "uc3/ce_id", "text": ce_id},
                            {"label": "dagster/row_count"},
                        ]
                    }
                    for ce_id in ce_ids
                ]
            }
        }
    }


def test_path_found_through_api_and_ods() -> None:
    """Sftp <- delivery job <- api <- api job <- ods <- gold_ods job <- gold gives the path."""
    assert upstream_path(GRAPH, SFTP, GOLD_NODE) == [
        SFTP,
        DELIVERY_JOB,
        API,
        API_JOB,
        ODS,
        ODS_JOB,
        GOLD_NODE,
    ]


def test_broken_chain_gives_none() -> None:
    """Without the ODS edge the gold dataset is not reached."""
    assert upstream_path(GRAPH_WITHOUT_ODS_EDGE, SFTP, GOLD_NODE) is None


def test_start_without_node_gives_none() -> None:
    """A start node that the graph lacks gives no path."""
    assert upstream_path(GRAPH, "dataset:other:/x", GOLD_NODE) is None


def test_node_id_uses_settings() -> None:
    """The SFTP node joins the namespace and the dataset name."""
    assert delivery_node_id(SETTINGS) == "dataset:sftp://uc3-sftp-receiver:2222:/upload/hr"


def test_graph_ignores_extra_fields() -> None:
    """Fields beyond id and inEdges do not matter."""
    assert [node.id for node in GRAPH.graph if node.id == SFTP] == [SFTP]


@pytest.fixture
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARQUEZ_URL", "http://marquez.invalid:5000")
    monkeypatch.setenv("UC3_SFTP_LINEAGE_NAMESPACE", NAMESPACE)
    monkeypatch.setenv("UC3_OEAPI_LINEAGE_NAMESPACE", "https://api.example.test")


@pytest.fixture
def requested() -> list[str]:
    return []


def _serve(monkeypatch: pytest.MonkeyPatch, body: str, requested: list[str]) -> None:
    def fake_urlopen(url: str, **_kwargs: object) -> io.BytesIO:
        requested.append(url)
        return io.BytesIO(body.encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)


@pytest.mark.usefixtures("_env")
def test_main_exits_one_without_path(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requested: list[str]
) -> None:
    """Main exits 1 when Marquez returns a graph without the gold node."""
    _serve(monkeypatch, _graph_json([e for e in EDGES if e[1] != ODS]), requested)
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 1
    assert "MISSING" in capsys.readouterr().out


@pytest.mark.usefixtures("_env")
def test_main_writes_path_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requested: list[str]
) -> None:
    """Main writes one line per node of the path and returns."""
    _serve(monkeypatch, _graph_json(EDGES), requested)
    main([])
    assert capsys.readouterr().out.splitlines() == [
        SFTP,
        DELIVERY_JOB,
        API,
        API_JOB,
        ODS,
        ODS_JOB,
        GOLD_NODE,
    ]


@pytest.mark.usefixtures("_env")
def test_main_requests_encoded_node_with_depth(monkeypatch: pytest.MonkeyPatch, requested: list[str]) -> None:
    """The node id is percent-encoded and the depth is 20."""
    _serve(monkeypatch, _graph_json(EDGES), requested)
    main([])
    assert requested == [
        f"http://marquez.invalid:5000/api/v1/lineage?nodeId={urllib.parse.quote(SFTP, safe='')}&depth=20"
    ]


@pytest.mark.usefixtures("_env")
def test_main_exits_one_on_marquez_error(monkeypatch: pytest.MonkeyPatch, requested: list[str]) -> None:
    """A body that is not a lineage graph exits 1."""
    _serve(monkeypatch, "<html>nope</html>", requested)
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 1


@pytest.mark.usefixtures("_env")
def test_main_rejects_unknown_argument() -> None:
    """An argument other than `deliveries <ce_id>` exits 2."""
    with pytest.raises(SystemExit) as exit_info:
        main(["bogus"])
    assert exit_info.value.code == 2


def test_count_deliveries_matches_ce_id() -> None:
    """Only materializations with that uc3/ce_id count."""
    response = _materializations("r1:gold/hr_employee", "r2:gold/hr_employee")
    assert count_deliveries(response, "r1:gold/hr_employee") == 1


def test_deliveries_query_spreads_known_types() -> None:
    """The query spreads only the AssetOrError members of Dagster 1.13 and TextMetadataEntry."""
    spreads = set(re.findall(r"\.\.\. on (\w+)", DELIVERIES_QUERY))
    assert spreads == {"Asset", "AssetNotFoundError", "TextMetadataEntry"}


def test_count_deliveries_error_raises() -> None:
    """A GraphQL error raises instead of counting zero."""
    with pytest.raises(OrchestrationCheckError, match="boom"):
        count_deliveries({"errors": [{"message": "boom"}]}, "x")


@pytest.mark.usefixtures("_env")
def test_main_deliveries_writes_count(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """`deliveries <ce_id>` writes the count and returns."""
    monkeypatch.setattr("srdp.delivery.check.post_graphql", lambda *_a, **_k: _materializations("a", "b", "a"))
    main(["deliveries", "a"])
    assert capsys.readouterr().out == "2\n"
