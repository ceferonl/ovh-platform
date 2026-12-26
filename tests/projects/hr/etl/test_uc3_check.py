# SPDX-License-Identifier: MPL-2.0
"""Tests for the check-uc3 command of the hr code location."""

import io
import json
import logging

import pytest

from etl.cli import main
from etl.uc3 import gold_node
from srdp.orchestration.check import GraphQLResponse

SFTP = "dataset:sftp://uc3-sftp-receiver:2222:/upload/hr"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MARQUEZ_URL", "http://marquez.invalid:5000")
    monkeypatch.setenv("UC3_SFTP_LINEAGE_NAMESPACE", "sftp://uc3-sftp-receiver:2222")
    monkeypatch.setenv("UC3_OEAPI_LINEAGE_NAMESPACE", "https://api.example.test")
    monkeypatch.setenv("LAKE_FORMAT", "iceberg")


def _serve(monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_k: io.BytesIO(body.encode()))


def test_gold_node_names_the_employee_table() -> None:
    """The path ends at gold.hr_employee in the namespace of the lake."""
    assert gold_node("ducklake") == "dataset:ducklake:ducklake.gold.hr_employee"


def test_check_writes_path_to_gold(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Check-uc3 follows the SFTP dataset back to gold of the configured lake format."""
    gold = gold_node("iceberg")
    edge = {"origin": gold, "destination": SFTP}
    _serve(monkeypatch, json.dumps({"graph": [{"id": SFTP, "inEdges": [edge]}, {"id": gold, "inEdges": []}]}))

    main(["check-uc3"])

    assert capsys.readouterr().out == f"{SFTP}\n{gold}\n"


def test_check_logs_marquez_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A bad body logs the UC3 message and exits 1."""
    _serve(monkeypatch, "<html>nope</html>")

    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exit_info:
        main(["check-uc3"])

    assert exit_info.value.code == 1
    assert [record.message for record in caplog.records] == ["UC3 lineage check failed"]


def test_deliveries_writes_count(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """`check-uc3 deliveries <ce_id>` counts the uc3/ce_id of the UC3 delivery asset."""
    queries: list[str] = []
    entry = {"metadataEntries": [{"label": "uc3/ce_id", "text": "a"}]}

    def post(_url: str, query: str) -> GraphQLResponse:
        queries.append(query)
        return {"data": {"assetOrError": {"assetMaterializations": [entry, entry]}}}

    monkeypatch.setattr("srdp.delivery.check.post_graphql", post)
    main(["check-uc3", "deliveries", "a"])

    assert capsys.readouterr().out == "2\n"
    assert 'assetKey: {path: ["uc3", "hr_csv_delivery"]}' in queries[0]


def test_deliveries_logs_graphql_error(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """A GraphQL error logs the UC3 message and exits 1."""
    monkeypatch.setattr("srdp.delivery.check.post_graphql", lambda *_: {"errors": [{"message": "boom"}]})

    with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exit_info:
        main(["check-uc3", "deliveries", "a"])

    assert exit_info.value.code == 1
    assert [record.message for record in caplog.records] == ["UC3 delivery count failed"]


@pytest.mark.parametrize("argv", [["check-uc3", "bogus"], ["check-uc3", "deliveries"]])
def test_check_rejects_other_argument(argv: list[str]) -> None:
    """An argument other than `deliveries <ce_id>` exits 2."""
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    assert exit_info.value.code == 2
