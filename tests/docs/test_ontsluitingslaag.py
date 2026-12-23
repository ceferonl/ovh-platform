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


FLOW_HEADINGS = (
    "### Via het lakehouse",
    "### Direct",
    "### Van Gold naar de API",
    "### Van Platinum naar rapportage",
)
OVERVIEW_HEADING = "## Overzicht"
OVERVIEW_GROUPS = {"src", "con", "bus", "lh", "ods", "gw", "dst"}
DIAGRAM_COUNT = 5
DELIVERY_DASHED = True  # PR #216 is open, see task 2 step 1.
REQUIRED_OVERVIEW_EDGES = {
    ("src_db", "con_dbz", False),
    ("src_db", "con_dlt", False),
    ("src_soap", "con_camel", False),
    ("src_saas", "con_dlt", True),
    ("src_saas", "con_camel", True),
    ("src_files", "con_dlt", True),
    ("src_files", "con_camel", True),
    ("con_dbz", "bus_kafka", False),
    ("con_camel", "bus_kafka", False),
    ("bus_kafka", "lh_bronze", False),
    ("con_dlt", "lh_bronze", False),
    ("con_camel", "gw_gravitee", True),
    ("lh_bronze", "lh_silver", False),
    ("lh_silver", "lh_gold", False),
    ("lh_gold", "lh_platinum", False),
    ("lh_gold", "bus_kafka", False),
    ("lh_gold", "ods_ods", False),
    ("ods_ods", "api_oeapi", False),
    ("api_oeapi", "gw_gravitee", False),
    ("gw_gravitee", "dst_api", False),
    ("bus_kafka", "out_camel", DELIVERY_DASHED),
    ("gw_gravitee", "out_camel", DELIVERY_DASHED),
    ("out_camel", "dst_sftp", DELIVERY_DASHED),
    ("lh_platinum", "rpt_report", False),
}
OVERVIEW_LABELS = {
    ("src_db", "con_dlt"): "pad A",
    ("con_dlt", "lh_bronze"): "pad A",
    ("bus_kafka", "lh_bronze"): "CDC, geladen door Dagster",
    ("lh_gold", "bus_kafka"): "goudevent",
}
EXCLUSIVE_PATHS = "nooit tegelijk"
HEADING = re.compile(r"^(?P<level>#+) ")
FENCED_BLOCK = re.compile(r"^```.*?^```", re.DOTALL | re.MULTILINE)
INLINE_CODE = re.compile(r"`([^`\n]+)`")
TEST_NAME_SEPARATOR = "::"


def _section(text: str, heading: str) -> str:
    """Return the text after a heading line up to the next heading of the same or a higher level.

    Raises:
        KeyError: If no line equals ``heading``.
    """
    lines = text.splitlines()
    if heading not in lines:
        raise KeyError(heading)
    start = lines.index(heading) + 1
    level = len(heading) - len(heading.lstrip("#"))
    body = []
    for line in lines[start:]:
        match = HEADING.match(line)
        if match and len(match["level"]) <= level:
            break
        body.append(line)
    return "\n".join(body) + "\n"


def _path_tokens(text: str) -> list[str]:
    """Return the inline code tokens outside fenced blocks that hold a path, cut at '::'."""
    prose = FENCED_BLOCK.sub("", text)
    tokens = INLINE_CODE.findall(prose)
    return [token.split(TEST_NAME_SEPARATOR)[0] for token in tokens if "/" in token and not token.startswith("/")]


@pytest.fixture(scope="module")
def page_text() -> str:
    """Return the text of the access-layer page."""
    return PAGE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def overview(page_text: str) -> str:
    """Return the Mermaid block of the overview section."""
    return _mermaid_blocks(_section(page_text, OVERVIEW_HEADING))[0]


def test_page_has_five_diagrams(page_text: str) -> None:
    """The page holds exactly five Mermaid blocks (AC 5)."""
    assert len(_mermaid_blocks(page_text)) == DIAGRAM_COUNT


@pytest.mark.parametrize("index", range(DIAGRAM_COUNT))
def test_diagram_follows_rules(page_text: str, index: int) -> None:
    """Each diagram passes the form, source-arrow and return-path checks."""
    assert _violations(_mermaid_blocks(page_text)[index]) == []


def test_overview_has_all_groups(overview: str) -> None:
    """P1 has a node of every group of spec §5.3."""
    assert {node_id.split("_")[0] for node_id in _ids(overview)} >= OVERVIEW_GROUPS


def test_overview_has_required_edges(overview: str) -> None:
    """P1 draws every arrow of spec §5.1 with the right line style."""
    assert REQUIRED_OVERVIEW_EDGES - {(e.source, e.target, e.dashed) for e in _edges(overview)} == set()


def test_overview_has_edge_labels(overview: str) -> None:
    """P1 labels the pad A, CDC and gold-event arrows as spec §5.1 says."""
    labels = {(edge.source, edge.target): edge.label for edge in _edges(overview)}
    assert {pair: labels.get(pair) for pair in OVERVIEW_LABELS} == OVERVIEW_LABELS


@pytest.mark.parametrize("heading", [OVERVIEW_HEADING, "### Via het lakehouse"])
def test_legend_says_paths_exclusive(page_text: str, heading: str) -> None:
    """The text after the P1 and P2 block says pad A and pad D never run together."""
    section = _section(page_text, heading)
    block = MERMAID_BLOCK.search(section)
    assert block is not None
    assert EXCLUSIVE_PATHS in section[block.end() :]


@pytest.mark.parametrize("heading", FLOW_HEADINGS)
def test_flow_heading_has_diagram(page_text: str, heading: str) -> None:
    """Each flow heading has a Mermaid block in its section."""
    assert len(_mermaid_blocks(_section(page_text, heading))) == 1


def test_page_paths_exist(page_text: str) -> None:
    """Every backtick path on the page exists in the repo."""
    assert [path for path in _path_tokens(page_text) if not (REPO_ROOT / path).exists()] == []


def test_path_tokens_skip_names() -> None:
    """Names without a slash and routes drop out; '::' cuts the test name off."""
    sample = '`bronze.hr_<tabel>` `/persons` `docs/reference/` `tests/a.py::test_b`\n```mermaid\nx["`no/path`"]\n```'
    assert _path_tokens(sample) == ["docs/reference/", "tests/a.py"]


def test_section_stops_at_same_level() -> None:
    """A section runs past deeper headings and stops at one of its own level."""
    sample = "## A\nx\n### B\ny\n## C\nz\n"
    assert _section(sample, "## A") == "x\n### B\ny\n"


def test_section_missing_heading_raises() -> None:
    """A heading that is not in the text raises KeyError."""
    with pytest.raises(KeyError):
        _section("## A\n", "## B")


QUESTION_HEADINGS = (
    "### Welk onderdeel ontsluit welk type bron?",
    "### Wie houdt de stand per bron bij, en wat gebeurt er na een storing?",
    "### Hoe gaat één wijziging naar Bronze en naar de servicebus?",
    "### Hoort batch-ingestie met dlt bij de ontsluitingslaag of bij het lakehouse?",
    "### Wanneer gaat een koppeling via het lakehouse, en wanneer direct?",
)
DECISION_COLUMNS = ["Type koppeling", "Stroom", "Onderdeel van de ontsluitingslaag", "Waarom", "Status"]
MIN_DECISION_ROWS = 11
DECISION_HEADING = "## Beslistabel"
NOT_BUILT_HEADING = "## Wat niet gebouwd is"
STATUS_PREFIX = "Status:"
LIST_ITEM_PREFIX = "- "
TABLE_SEPARATOR = re.compile(r"\|(?:\s*:?-+:?\s*\|)+")


def _first_table(text: str) -> list[list[str]]:
    """Return the cell texts of the first Markdown table in the text, without its separator row.

    Raises:
        ValueError: If the text holds no table.
    """
    rows: list[list[str]] = []
    for line in (line.strip() for line in text.splitlines()):
        if not line.startswith("|"):
            if rows:
                break
            continue
        if not TABLE_SEPARATOR.fullmatch(line):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    if not rows:
        msg = f"no table in: {text[:80]!r}"
        raise ValueError(msg)
    return rows


def test_first_table_skips_separator() -> None:
    """The first table comes back without its separator row and stops at a blank line."""
    sample = "intro\n\n| A | B |\n|:---|:---|\n| x | |\n\n| C |\n"
    assert _first_table(sample) == [["A", "B"], ["x", ""]]


@pytest.mark.parametrize("heading", QUESTION_HEADINGS)
def test_question_has_status_and_path(page_text: str, heading: str) -> None:
    """Each question has a 'Status:' line and at least one existing path."""
    section = _section(page_text, heading)
    assert any(line.startswith(STATUS_PREFIX) for line in section.splitlines())
    assert any((REPO_ROOT / path).exists() for path in _path_tokens(section))


def test_decision_table_shape(page_text: str) -> None:
    """The decision table has the five columns of spec §6, 11+ rows, no empty cell."""
    header, *rows = _first_table(_section(page_text, DECISION_HEADING))
    assert header == DECISION_COLUMNS
    assert len(rows) >= MIN_DECISION_ROWS
    assert [row for row in rows if len(row) != len(header) or not all(row)] == []


def test_not_built_section_lists_items(page_text: str) -> None:
    """The not-built section is a list with at least one item."""
    section = _section(page_text, NOT_BUILT_HEADING)
    assert any(line.startswith(LIST_ITEM_PREFIX) for line in section.splitlines())


OVERVIEW_DOC = REPO_ROOT / "docs" / "02-platform-overview.md"
SOURCES_WORD = re.compile(r"\bsources\b")
SOURCES_NODE = "sources"
ACCESS_NODE = "access"


def _overview_source_errors(block: str) -> list[str]:
    """Return the lines of a block where `sources` has an arrow that does not end at `access`.

    A block with a `sources` node needs one arrow `sources --> access`.
    A block without a `sources` node has no errors.
    """
    errors = []
    has_sources = False
    has_valid_arrow = False
    for line in _code_lines(block):
        if not SOURCES_WORD.search(QUOTED.sub("", line)):
            continue
        has_sources = True
        if not _has_arrow(line):
            continue
        arrow = ARROW.fullmatch(line)
        if arrow and arrow["source"] == SOURCES_NODE and arrow["target"] == ACCESS_NODE:
            has_valid_arrow = True
        else:
            errors.append(f"sources arrow: {line}")
    if has_sources and not has_valid_arrow:
        errors.append("no arrow from sources to access")
    return errors


def test_platform_overview_uses_access() -> None:
    """In docs/02-platform-overview.md every arrow from sources ends at access."""
    blocks = _mermaid_blocks(OVERVIEW_DOC.read_text(encoding="utf-8"))
    assert any("sources" in b for b in blocks)
    assert [e for b in blocks for e in _overview_source_errors(b)] == []


@pytest.mark.parametrize(
    "line",
    ["sources --> edge", "edge --> sources", "x & sources --> access", "sources --> access --> edge"],
)
def test_overview_check_rejects_line(line: str) -> None:
    """The overview check rejects a direct, reversed, grouped or chained source arrow."""
    assert _overview_source_errors(f'flowchart LR\n  sources(["s"])\n  {line}\n') != []


def test_overview_check_needs_arrow() -> None:
    """A sources node without an arrow to access fails."""
    assert _overview_source_errors('flowchart LR\n  sources(["s"])\n') != []
