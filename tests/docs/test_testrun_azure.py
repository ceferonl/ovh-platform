"""Tests for the runbook of the Azure test run under docs/demo/."""

import re
import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = REPO_ROOT / "docs" / "demo" / "testrun-azure.md"
EXTERNAL_SECRETS = REPO_ROOT / "deploy" / "kubernetes" / "integration-in-cluster" / "externalsecrets-kafka.yaml"
HEADER = ["Koppeling", "Compose", "OVHcloud", "Azure"]
JUST = shutil.which("just") or "just"


def _table_rows() -> list[list[str]]:
    """Return every line of the coupling table after its header, separator included, as cells."""
    lines = PAGE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"| {' | '.join(HEADER)} |") + 1
    rows: list[list[str]] = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def _kafka_clients() -> set[str]:
    """Return the names of the Kafka Secrets of the integration layer."""
    documents = yaml.safe_load_all(EXTERNAL_SECRETS.read_text(encoding="utf-8"))
    return {document["metadata"]["name"] for document in documents}


def test_runbook_names_every_azure_recipe() -> None:
    """The runbook has a `just` command for every public recipe azure-*."""
    summary = subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(REPO_ROOT / "Justfile"), "--summary"], capture_output=True, text=True, check=True
    )
    recipes = {name for name in summary.stdout.split() if name.startswith("azure-")}
    named = set(re.findall(r"just (azure-[a-z-]+)", PAGE.read_text(encoding="utf-8")))
    assert recipes
    assert named == recipes


def test_every_kafka_client_has_a_row() -> None:
    """The Azure column of the coupling table names the Secret of every Kafka client."""
    clients = _kafka_clients()
    named = {name for row in _table_rows() for name in re.findall(r"`(kafka-[a-z0-9-]+)`", row[3])}
    assert clients
    assert clients <= named, sorted(clients - named)


def test_coupling_rows_are_complete() -> None:
    """Every row of the coupling table has a filled cell for each environment."""
    rows = _table_rows()[1:]
    assert rows
    assert [row[0] for row in rows if len(row) != len(HEADER) or not all(row)] == []
