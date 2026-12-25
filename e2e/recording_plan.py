"""Scenes, queries, local pages and value checks of the chain recording."""

import html
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

import polars as pl
from pydantic import BaseModel, ConfigDict

from seed.generate import MUTATION_CONTRACT_ID
from seed.source import MUTATION_FTE_AFTER, MUTATION_FTE_BEFORE
from srdp.cdc import OP_COLUMN
from stack import CheckExecution

RECORDING_LIMIT_SECONDS = 180
# Playwright ends each recorded file about one second after `screencast.stop`.
SEGMENT_TAIL_SECONDS = 1
MUTATION_COMMAND = "hr-seed mutate-fte"
GATEWAY_COMMAND = (
    'call -H "Authorization: Bearer $TOKEN" '
    '"$GW/v2/oeapi/persons?affiliations=employee&changed_since=$T0" | jq "$JQ_MEDEWERKER"'
)
JQ_FILTER = '.items[] | {medewerker: .primaryCode.code, naam: .displayName, fte: .ext["x-ceda-hr"].fte}'

EXPECTED_REJECTION_RULES = ("cost_centre_unknown", "end_before_start", "fte_missing")
GATEWAY_EMPLOYEE_CODE = "100042"
WARN_SEVERITY = "WARN"
CREATE_OPS = frozenset({"c", "r"})
UPDATE_OP = "u"
MONTHS_NL = (
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)

CHAIN_HEADING = "Eén wijziging door de HR-keten"
BACKGROUND = "#EDE6DA"
RAISED = "#FAF7F1"
TEXT = "#1F1B16"
ACCENT = "#F27A21"


class RecordingCheckError(AssertionError):
    """A value on a recorded screen is not the value the demo script promises."""


class Scene(BaseModel, frozen=True):
    """One scene of the recording."""

    number: int
    step: str | None
    screen: str
    caption: str
    screens: int
    hold_seconds: int
    max_seconds: int


class RecordingMeta(BaseModel):
    """What the title page states about the recording."""

    model_config = ConfigDict(frozen=True)

    environment: str
    commit: str
    recorded_on: date


SCENES: tuple[Scene, ...] = (
    Scene(
        number=1,
        step=None,
        screen="title",
        caption="Synthetische data, één keten.",
        screens=1,
        hold_seconds=3,
        max_seconds=5,
    ),
    Scene(
        number=2,
        step="DP-1",
        screen="duckdb",
        caption="Contract 100042-1 heeft één versie met fte 0,6.",
        screens=1,
        hold_seconds=10,
        max_seconds=15,
    ),
    Scene(
        number=3,
        step="DP-2",
        screen="terminal",
        caption="De enige wijziging in de bron: fte 1,0.",
        screens=1,
        hold_seconds=8,
        max_seconds=12,
    ),
    Scene(
        number=4,
        step="DP-3",
        screen="dagster-run",
        caption="De assets starten en de run eindigt op SUCCESS.",
        screens=2,
        hold_seconds=8,
        max_seconds=28,
    ),
    Scene(
        number=5,
        step="DP-4",
        screen="duckdb",
        caption="Twee versies in brons en zilver, in goud een afgesloten en een actuele.",
        screens=3,
        hold_seconds=9,
        max_seconds=35,
    ),
    Scene(
        number=6,
        step="DP-5",
        screen="dagster-checks",
        caption="De check waarschuwt en drie contracten staan in quarantaine.",
        screens=2,
        hold_seconds=8,
        max_seconds=20,
    ),
    Scene(
        number=7,
        step="ML-1",
        screen="marquez",
        caption="De weg van brons naar platinum.",
        screens=1,
        hold_seconds=14,
        max_seconds=20,
    ),
    Scene(
        number=8,
        step="GW-3",
        screen="terminal",
        caption="De gateway geeft één medewerker, 100042, met fte 1,0.",
        screens=1,
        hold_seconds=16,
        max_seconds=25,
    ),
    Scene(
        number=9,
        step=None,
        screen="closing",
        caption="Eén bronwijziging, van bron tot API.",
        screens=1,
        hold_seconds=3,
        max_seconds=5,
    ),
)

# The draaiboek limits Q1 to Q4 to the versions since the last create or snapshot event of the contract.
_SINCE_CREATE_TS = """(SELECT max(to_timestamp(_cdc_ts_ms / 1000)) FROM ducklake.bronze.hr_cdc_contract
WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r'))"""

_Q1 = f"""\
SELECT contract_id, fte, valid_from, valid_to, is_current
FROM ducklake.gold.hr_contract WHERE contract_id = '100042-1'
AND valid_from >= {_SINCE_CREATE_TS} ORDER BY valid_from;"""

QUERIES: Mapping[str, str] = MappingProxyType(
    {
        "Q1": _Q1,
        "Q2": """\
SELECT _cdc_op, contract_id, fte, mutatiedatum
FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1'
AND _kafka_offset >= (SELECT max(_kafka_offset) FROM ducklake.bronze.hr_cdc_contract
WHERE contract_id = '100042-1' AND _cdc_op IN ('c', 'r')) ORDER BY _kafka_offset;""",
        "Q3": f"""\
SELECT employment_id, fte, modified_at
FROM ducklake.silver.hr_employment WHERE employment_id = '100042-1'
AND modified_at >= {_SINCE_CREATE_TS} ORDER BY modified_at;""",
        "Q4": _Q1,
        "Q5": "SELECT contract_id, rejection_rule FROM ducklake.quarantine.hr_employment ORDER BY contract_id;",
        "Q7": """\
SELECT _cdc_op, contract_id, fte, _kafka_offset
FROM ducklake.bronze.hr_cdc_contract WHERE contract_id = '100042-1' ORDER BY _kafka_offset DESC LIMIT 2;""",
    }
)


def total_seconds(scenes: Sequence[Scene]) -> int:
    """Add up the maximum seconds of the scenes.

    Args:
        scenes: Scenes of the recording.

    Returns:
        Total of `max_seconds`.
    """
    return sum(scene.max_seconds for scene in scenes)


def format_t0(moment: datetime) -> str:
    """Format a moment as UTC for the `changed_since` parameter.

    Args:
        moment: Timezone-aware moment.

    Returns:
        Text in the form `%Y-%m-%dT%H:%M:%SZ`, without a plus sign.
    """
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def cut_caption(run_seconds: float) -> str:
    """Name the real run time after the cut in the Dagster scene.

    Args:
        run_seconds: Real duration of the chain run.

    Returns:
        Caption with the duration in whole seconds.
    """
    return f"De run duurde echt {round(run_seconds)} s. De wachttijd is uit de opname geknipt."


def format_date_nl(day: date) -> str:
    """Format a date as `14 januari 2027`.

    Args:
        day: The date.

    Returns:
        Day, Dutch month name and year.
    """
    return f"{day.day} {MONTHS_NL[day.month - 1]} {day.year}"


def local_page(body: str) -> str:
    """Wrap a body in the shared style of the local pages.

    Args:
        body: HTML inside the card. The caller escapes its texts.

    Returns:
        A complete HTML document.
    """
    return f"""<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Opname</title>
<style>
html, body {{ margin: 0; height: 100%; }}
body {{
  background: {BACKGROUND}; color: {TEXT};
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  display: flex; align-items: center; justify-content: center;
}}
main {{ background: {RAISED}; border-left: 12px solid {ACCENT}; padding: 56px 72px; max-width: 960px; }}
h1 {{ font-size: 54px; margin: 0 0 24px; }}
p {{ font-size: 28px; margin: 8px 0; }}
pre {{
  background: {RAISED}; font-family: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  font-size: 22px; white-space: pre-wrap; margin: 0 0 24px;
}}
.prompt {{ border-left: 6px solid {ACCENT}; padding-left: 16px; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def title_page(meta: RecordingMeta, heading: str = CHAIN_HEADING) -> str:
    """Build the title page.

    Args:
        meta: Environment, commit and date of the recording.
        heading: Title of the video.

    Returns:
        A complete HTML document.
    """
    esc = html.escape
    return local_page(
        f"<h1>{esc(heading)}</h1>\n"
        "<p>Synthetische data</p>\n"
        f"<p>{esc(format_date_nl(meta.recorded_on))}</p>\n"
        f"<p>Omgeving: {esc(meta.environment)}</p>\n"
        f"<p>Commit: {esc(meta.commit)}</p>"
    )


def closing_page() -> str:
    """Build the closing page.

    Returns:
        A complete HTML document.
    """
    return local_page("<h1>Eén bronwijziging, van bron tot API</h1>")


def terminal_page(command: str, output: str) -> str:
    """Build a page that shows a command and its output.

    Args:
        command: Command line, shown as typed.
        output: Output of the command.

    Returns:
        A complete HTML document. Both texts are escaped.
    """
    esc = html.escape
    return local_page(f'<pre class="prompt">$ {esc(command)}</pre>\n<pre>{esc(output)}</pre>')


def _same_number(value: object, expected: Decimal) -> bool:
    try:
        return Decimal(str(value)) == expected
    except InvalidOperation:
        return False


def _fte_values(frame: pl.DataFrame, name: str) -> list[object]:
    if "fte" not in frame.columns:
        msg = f"{name} has no column fte, columns are {frame.columns}"
        raise RecordingCheckError(msg)
    return frame["fte"].to_list()


def check_start(q1: pl.DataFrame) -> str:
    """Check the starting position of DP-1.

    Args:
        q1: Result of Q1.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: Q1 does not show one current version with fte 0.6.
    """
    fte = _fte_values(q1, "Q1")
    if q1.height != 1 or not _same_number(fte[0], MUTATION_FTE_BEFORE) or q1["is_current"][0] is not True:
        msg = f"Q1 must give one current row with fte {MUTATION_FTE_BEFORE}, got {q1.rows()}"
        raise RecordingCheckError(msg)
    return f"DP-1: contract {MUTATION_CONTRACT_ID} has one current version with fte {MUTATION_FTE_BEFORE}."


def check_seed_output(text: str) -> str:
    """Check the output of the mutation command.

    Args:
        text: Output of `hr-seed mutate-fte`.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: The confirmation line is missing.
    """
    line = f"Set fte {MUTATION_FTE_AFTER} on contract {MUTATION_CONTRACT_ID}."
    if line not in text:
        msg = f"seed output lacks the line {line!r}"
        raise RecordingCheckError(msg)
    return f"DP-2: the output holds {line!r}."


def _bronze_ops(q2: pl.DataFrame) -> str:
    if OP_COLUMN not in q2.columns:
        msg = f"Q2 has no column {OP_COLUMN}, columns are {q2.columns}"
        raise RecordingCheckError(msg)
    ops = q2[OP_COLUMN].to_list()
    if not ops or ops[0] not in CREATE_OPS or ops[1:] != [UPDATE_OP]:
        msg = f"Q2 must give {OP_COLUMN} c or r and then {UPDATE_OP}, got {ops}"
        raise RecordingCheckError(msg)
    return ", ".join(ops)


def check_layers(q2: pl.DataFrame, q3: pl.DataFrame, q4: pl.DataFrame) -> str:
    """Check the bronze, silver and gold versions of DP-4.

    Args:
        q2: Result of Q2 (bronze change events since the last create or snapshot).
        q3: Result of Q3 (silver).
        q4: Result of Q4 (gold).

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: A layer does not show the expected versions, or bronze does not show
            a create or snapshot event and then an update event.
    """
    expected = [MUTATION_FTE_BEFORE, MUTATION_FTE_AFTER]
    for name, frame in (("Q2", q2), ("Q3", q3)):
        values = _fte_values(frame, name)
        if len(values) != len(expected) or not all(_same_number(v, e) for v, e in zip(values, expected, strict=True)):
            msg = f"{name} must give two rows with fte {expected}, got {values}"
            raise RecordingCheckError(msg)
    ops = _bronze_ops(q2)
    values = _fte_values(q4, "Q4")
    closed = q4.height == len(expected) and q4["valid_to"][0] is not None and q4["is_current"][0] is False
    current = q4.height == len(expected) and _same_number(values[1], MUTATION_FTE_AFTER) and q4["is_current"][1] is True
    if not (closed and current):
        msg = f"Q4 must give a closed version and a current version with fte {MUTATION_FTE_AFTER}, got {q4.rows()}"
        raise RecordingCheckError(msg)
    return f"DP-4: two versions in bronze ({ops}) and silver, a closed and a current version in gold."


def check_quarantine(q5: pl.DataFrame, check: CheckExecution) -> str:
    """Check the quarantine and the asset check of DP-5.

    Args:
        q5: Result of Q5.
        check: Newest execution of the quarantine check.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: The check does not warn or the rows are not the expected three.
    """
    if check.success or check.severity != WARN_SEVERITY:
        msg = f"the quarantine check must warn, got success={check.success} severity={check.severity}"
        raise RecordingCheckError(msg)
    rules = sorted(q5["rejection_rule"].to_list())
    if tuple(rules) != EXPECTED_REJECTION_RULES:
        msg = f"Q5 must give the rules {EXPECTED_REJECTION_RULES}, got {rules}"
        raise RecordingCheckError(msg)
    if MUTATION_CONTRACT_ID in q5["contract_id"].to_list():
        msg = f"contract {MUTATION_CONTRACT_ID} must not be in quarantine"
        raise RecordingCheckError(msg)
    return f"DP-5: the check warns and quarantine holds three contracts with rules {', '.join(rules)}."


def _mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        msg = f"gateway item field {name} is not an object"
        raise RecordingCheckError(msg)
    return value


def check_gateway(items: Sequence[Mapping[str, object]]) -> str:
    """Check the gateway answer of GW-3.

    Args:
        items: The `items` of the OEAPI persons answer.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: The answer is not one employee with fte 1.0.
    """
    if len(items) != 1:
        msg = f"the gateway must give exactly one item, got {len(items)}"
        raise RecordingCheckError(msg)
    code = _mapping(items[0].get("primaryCode"), "primaryCode").get("code")
    fte = _mapping(_mapping(items[0].get("ext"), "ext").get("x-ceda-hr"), "x-ceda-hr").get("fte")
    if code != GATEWAY_EMPLOYEE_CODE or not _same_number(fte, MUTATION_FTE_AFTER):
        msg = f"the gateway must give employee {GATEWAY_EMPLOYEE_CODE} with fte {MUTATION_FTE_AFTER}, got {code} and {fte}"
        raise RecordingCheckError(msg)
    return f"GW-3: one employee, {code}, with fte {fte}."


def employee_summary(items: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """Apply `JQ_FILTER` to the items in Python.

    Args:
        items: The `items` of the OEAPI persons answer.

    Returns:
        One dict per item with `medewerker`, `naam` and `fte`.
    """
    return [
        {
            "medewerker": _mapping(item.get("primaryCode"), "primaryCode").get("code"),
            "naam": item.get("displayName"),
            "fte": _mapping(_mapping(item.get("ext"), "ext").get("x-ceda-hr"), "x-ceda-hr").get("fte"),
        }
        for item in items
    ]
