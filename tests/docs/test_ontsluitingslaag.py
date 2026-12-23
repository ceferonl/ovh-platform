"""Tests for the access-layer page and its Mermaid diagrams."""

import re
from pathlib import Path
from typing import NamedTuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = REPO_ROOT / "docs" / "reference" / "ontsluitingslaag.md"

PREFIXES = ("src", "con", "bus", "lh", "ods", "api", "gw", "out", "rpt", "dst")
NODE_ID = re.compile(rf"(?:{'|'.join(PREFIXES)})_\w+")
ARROW = re.compile(
    r"(?P<source>\w+)\s+"
    r'(?:(?P<solid>-->|-- "(?P<slabel>[^"]*)" -->)'
    r'|(?P<dashed>-\.->|-\. "(?P<dlabel>[^"]*)" \.->))'
    r"\s+(?P<target>\w+)"
)
SUBGRAPH = re.compile(r'subgraph (?P<id>\w+)\["[^"]*"\]')
NODE_DECLARATION = re.compile(r"(?P<id>\w+)[\[\(\{].*")
ARROW_MARKERS = re.compile(r"--|==|-\.|<-|~~~")
QUOTED = re.compile(r'"[^"]*"')
MERMAID_BLOCK = re.compile(r"^```mermaid\n(.*?)^```", re.DOTALL | re.MULTILINE)
FIRST_LINE = "flowchart LR"
SOURCE_PREFIX = "src_"
CONNECTOR_PREFIX = "con_"


class Edge(NamedTuple):
    """One arrow of a flowchart."""

    source: str
    target: str
    dashed: bool
    label: str | None


def _mermaid_blocks(text: str) -> list[str]:
    """Return the content of each mermaid code block in the text."""
    return MERMAID_BLOCK.findall(text)


def _has_arrow(line: str) -> bool:
    """Tell whether a line has an arrow marker outside quoted strings."""
    return ARROW_MARKERS.search(QUOTED.sub("", line)) is not None


def _code_lines(block: str) -> list[str]:
    """Return the stripped lines of a block without blanks and comments."""
    stripped = (line.strip() for line in block.splitlines())
    return [line for line in stripped if line and not line.startswith("%%")]


def _edges(block: str) -> list[Edge]:
    """Return the arrows of a block that match ARROW completely."""
    edges = []
    for line in _code_lines(block):
        match = ARROW.fullmatch(line)
        if match:
            edges.append(
                Edge(
                    match["source"],
                    match["target"],
                    dashed=match["dashed"] is not None,
                    label=match["slabel"] or match["dlabel"],
                )
            )
    return edges


def _ids(block: str) -> set[str]:
    """Return the ids used by arrows, node declarations and subgraphs."""
    ids: set[str] = set()
    for line in _code_lines(block):
        subgraph = SUBGRAPH.fullmatch(line)
        arrow = ARROW.fullmatch(line)
        node = NODE_DECLARATION.fullmatch(line)
        if subgraph:
            ids.add(subgraph["id"])
        elif arrow:
            ids.update((arrow["source"], arrow["target"]))
        elif node and not _has_arrow(line):
            ids.add(node["id"])
    return ids


def _line_error(line: str) -> str | None:
    """Return the fault text of one stripped body line, or None if it is fine."""
    if line in ("end", "direction LR", "direction TB"):
        return None
    subgraph = SUBGRAPH.fullmatch(line)
    if subgraph:
        return None if NODE_ID.fullmatch(subgraph["id"]) else f"subgraph id: {line}"
    if _has_arrow(line):
        arrow = ARROW.fullmatch(line)
        if not arrow:
            return f"form: {line}"
        ends = (arrow["source"], arrow["target"])
        return None if all(NODE_ID.fullmatch(end) for end in ends) else f"node id: {line}"
    node = NODE_DECLARATION.fullmatch(line)
    if not node:
        return f"form: {line}"
    return None if NODE_ID.fullmatch(node["id"]) else f"node id: {line}"


def _form_errors(block: str) -> list[str]:
    """Return the form errors of a flowchart block."""
    lines = _code_lines(block)
    errors = [] if lines[:1] == [FIRST_LINE] else [f"first line: {lines[:1]}"]
    faults = (_line_error(line) for line in lines[1:])
    return errors + [fault for fault in faults if fault]


def _direction_errors(edges: list[Edge]) -> list[str]:
    """Return the arrows that leave a source past the connector or enter it."""
    errors = []
    for edge in edges:
        if edge.source.startswith(SOURCE_PREFIX) and not edge.target.startswith(CONNECTOR_PREFIX):
            errors.append(f"source arrow: {edge}")
        if edge.target.startswith(SOURCE_PREFIX):
            errors.append(f"return path: {edge}")
    return errors


def _violations(block: str) -> list[str]:
    """Return the form errors and the direction errors of a block."""
    return _form_errors(block) + _direction_errors(_edges(block))


VALID_BLOCK = """flowchart LR
  %% src_a --> lh_b staat in commentaar
  subgraph con_laag["Ontsluitingslaag"]
    direction TB
    con_dbz["Debezium -- leest het log"]
  end
  src_db[("HR-database")]
  bus_kafka[["Kafka"]]
  lh_bronze["Bronze"]
  src_db --> con_dbz
  con_dbz -- "CDC -- events" --> bus_kafka
  bus_kafka -.-> lh_bronze
  con_dbz -. "pad A" .-> lh_bronze
"""

INVALID_LINES = {
    "source to lakehouse": "src_a --> lh_b",
    "source to gateway": "src_a --> gw_b",
    "source to subgraph": "src_a --> lh_laag",
    "arrow into source": "con_a --> src_b",
    "chain": "con_a --> bus_b --> lh_c",
    "ampersand": "src_a & src_b --> con_c",
    "open link": "con_a --- bus_b",
    "both ways": "con_a <--> bus_b",
    "thick": "con_a ==> bus_b",
    "pipe label": "con_a -->|tekst| bus_b",
    "unknown prefix": "xyz_a --> con_b",
    "unquoted label": "con_a[Bronze -- x]",
}


def test_checker_accepts_valid_block() -> None:
    """A block with quoted dashes, a comment and all four forms passes."""
    assert _violations(VALID_BLOCK) == []


@pytest.mark.parametrize("line", INVALID_LINES.values(), ids=INVALID_LINES.keys())
def test_checker_rejects_bad_line(line: str) -> None:
    """Each built-in bad example from spec §5.3 gives a violation."""
    assert _violations(f"flowchart LR\n  {line}\n") != []


def test_edges_read_dash_and_label() -> None:
    """Solid, dashed and labelled arrows parse into Edge values."""
    assert _edges(VALID_BLOCK) == [
        Edge("src_db", "con_dbz", dashed=False, label=None),
        Edge("con_dbz", "bus_kafka", dashed=False, label="CDC -- events"),
        Edge("bus_kafka", "lh_bronze", dashed=True, label=None),
        Edge("con_dbz", "lh_bronze", dashed=True, label="pad A"),
    ]


def test_checker_needs_flowchart_lr() -> None:
    """A block that starts with another diagram type fails."""
    assert _violations("graph TD\n  src_a --> con_b\n") != []
