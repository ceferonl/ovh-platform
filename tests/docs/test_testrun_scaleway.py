"""Tests for the runbook of the Scaleway test run under docs/demo/."""

import re
import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = REPO_ROOT / "docs" / "demo" / "testrun-scaleway.md"
AZURE_PAGE = REPO_ROOT / "docs" / "demo" / "testrun-azure.md"
EXTERNAL_SECRETS = REPO_ROOT / "deploy" / "kubernetes" / "integration-in-cluster" / "externalsecrets-kafka.yaml"
HEADER = ["Koppeling", "Scaleway", "Anders dan op OVHcloud"]
AZURE_HEADER = ["Koppeling", "Compose", "OVHcloud", "Azure"]
JUST = shutil.which("just") or "just"


def _table_rows(page: Path, header: list[str]) -> list[list[str]]:
    """Return the rows of the table with this header as cells, without the separator line."""
    lines = page.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"| {' | '.join(header)} |") + 2
    rows: list[list[str]] = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def test_runbook_names_every_scaleway_recipe() -> None:
    """The runbook has a `just` command for every public recipe scaleway-*, and for no other one."""
    summary = subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(REPO_ROOT / "Justfile"), "--summary"], capture_output=True, text=True, check=True
    )
    recipes = {name for name in summary.stdout.split() if name.startswith("scaleway-")}
    named = set(re.findall(r"just (scaleway-[a-z-]+)", PAGE.read_text(encoding="utf-8")))
    assert recipes
    assert named == recipes


def test_every_kafka_client_has_a_row() -> None:
    """The Scaleway column of the coupling table names the Secret of every Kafka client."""
    documents = yaml.safe_load_all(EXTERNAL_SECRETS.read_text(encoding="utf-8"))
    clients = {document["metadata"]["name"] for document in documents}
    named = {name for row in _table_rows(PAGE, HEADER) for name in re.findall(r"`(kafka-[a-z0-9-]+)`", row[1])}
    assert clients
    assert clients <= named, sorted(clients - named)


def test_coupling_rows_match_azure() -> None:
    """The coupling table has the rows of the Azure page in the same order, and no empty cell."""
    rows = _table_rows(PAGE, HEADER)
    azure_rows = _table_rows(AZURE_PAGE, AZURE_HEADER)
    assert azure_rows
    assert [row[0] for row in rows] == [row[0] for row in azure_rows]
    assert [row[0] for row in rows if len(row) != len(HEADER) or not all(row)] == []
