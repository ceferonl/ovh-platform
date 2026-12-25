# SPDX-License-Identifier: MPL-2.0
"""Write the report of the recovery test in Dutch."""

import re
from collections import Counter
from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from rt_stand import Stand, loss
from rt_state import RunState

UNKNOWN = "niet gemeten"
# `check_started` holds the start of the first attempt, and each attempt has a stamp with its number.
ATTEMPT_STAMP = re.compile(r"check_\d+_started")
MINUTE = 60
HOUR = 3600
# Name, first stamp and last stamp of each step.
STEPS = (
    ("Opbouw van het platform", "up_started", "up_ended"),
    ("Back-up", "backup_started", "backup_ended"),
    ("Herstel: cluster en lege databucket", "restore_started", "restore_cluster"),
    ("Herstel: geheimen", "restore_cluster", "restore_secrets"),
    ("Herstel: databestanden", "restore_secrets", "restore_lake"),
    ("Herstel: Traefik, PostgreSQL, netwerkcontrole en DNS", "restore_lake", "restore_dns"),
    ("Herstel: dump laden", "restore_dns", "restore_dump"),
    ("Herstel: hr en ods vergelijken met de back-up", "restore_dump", "restore_tables"),
    ("Herstel: data_path", "restore_tables", "restore_data_path"),
    ("Herstel: rest van het platform", "restore_data_path", "restore_full"),
    ("Herstel: accounts en project-ID", "restore_full", "restore_ended"),
    ("Controle tot het platform bruikbaar is", "check_started", "usable_at"),
)


class Finding(BaseModel):
    """Result of one step, where `result` replaces the word for success or failure."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    step: str
    ok: bool
    detail: str
    result: str = ""


class Report(BaseModel):
    """What the report shows.

    `now` is the stand after the restore, and `explored` holds the findings of the restore without the Zitadel Secrets.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: RunState
    t1: Stand
    t2: Stand
    now: Stand | None = None
    findings: tuple[Finding, ...]
    explored: tuple[Finding, ...] = ()
    versions: dict[str, str]
    secrets: tuple[str, ...] = ()


def check_attempts(state: RunState) -> int:
    """Return how many times the check of this restore started."""
    return sum(ATTEMPT_STAMP.fullmatch(name) is not None for name in state.stamps)


def duration(state: RunState, first: str, last: str) -> str:
    """Return the time between two stamps, or that it was not measured."""
    start, end = state.stamps.get(first), state.stamps.get(last)
    if start is None or end is None:
        return UNKNOWN
    total = round((end - start).total_seconds())
    parts = ((total // HOUR, "u"), (total % HOUR // MINUTE, "min"), (total % MINUTE, "s"))
    return " ".join(f"{count} {unit}" for count, unit in parts if count) or "0 s"


def _moment(moment: datetime | None) -> str:
    """Return a moment in the notation of the report."""
    return f"{moment:%Y-%m-%d %H:%M:%S} UTC" if moment else UNKNOWN


def _table(head: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> list[str]:
    """Return the lines of a Markdown table."""
    return [f"| {' | '.join(row)} |" for row in (head, ("---",) * len(head), *rows)]


def layer_of(table: str) -> str:
    """Return the layer of a table, such as `lake.gold` or `ods`."""
    parts = table.split(".")
    return ".".join(parts[:2]) if parts[0] == "lake" else parts[0]


def per_layer(stand: Stand) -> tuple[Counter[str], Counter[str]]:
    """Return the number of tables and the number of rows of each layer of a stand."""
    tables, rows = Counter[str](), Counter[str]()
    for name, table in stand.tables.items():
        tables[layer_of(name)] += 1
        rows[layer_of(name)] += table.rows
    return tables, rows


def _stands(t1: Stand, now: Stand | None) -> list[str]:
    """Return the number of tables and rows per layer, and of IDs per service, in T1 and after the restore."""
    if now is None:
        return ["De stand na het herstel is niet gelezen."]
    sizes = [per_layer(stand) for stand in (t1, now)]
    layers = sorted(sizes[0][0].keys() | sizes[1][0].keys())
    counts = [(layer, *(str(counter[layer]) for size in sizes for counter in size)) for layer in layers]
    services = [
        (name, str(len(ids)), str(len(found := now.services.get(name, frozenset()))), str(len(ids - found)))
        for name, ids in sorted(t1.services.items())
    ]
    head = ("Laag", "Tabellen in T1", "Rijen in T1", "Tabellen na herstel", "Rijen na herstel")
    service_head = ("Dienst", "ID's in T1", "ID's na herstel", "Ontbreekt van T1")
    return [*_table(head, counts), "", *_table(service_head, services)]


def _losses(report: Report) -> list[str]:
    """Return the lost time and the lost rows per table and IDs per service."""
    t1, t2 = report.t1, report.t2
    rows = [
        (
            item.table,
            str(t1.tables[item.table].rows if item.table in t1.tables else 0),
            str(t2.tables[item.table].rows if item.table in t2.tables else 0),
            str(item.rows),
            "ja" if item.changed else "nee",
        )
        for item in loss(t1, t2)
    ]
    services = [(name, str(len(t2.services.get(name, frozenset()) - ids))) for name, ids in sorted(t1.services.items())]
    head = ("Tabel", "Rijen bij de back-up", "Rijen bij het verlies", "Verschil", "Inhoud gewijzigd")
    return [
        f"- Verloren tijd, van de dump tot het verlies: {duration(report.state, 'backup_dump', 'lost_at')}",
        f"- Tabellen met verlies: {len(rows)}",
        "",
        *_table(head, rows),
        "",
        *_table(("Dienst", "ID's van na de back-up"), services),
    ]


def _finding(item: Finding) -> list[str]:
    """Return the lines of one finding, with its detail as code that the detail cannot close."""
    result = f"- {item.step}: {item.result or ('gelukt' if item.ok else 'mislukt')}"
    if "\n" not in item.detail and "`" not in item.detail:
        return [f"{result}, `{item.detail}`" if item.detail else result]
    longest = max((len(run) for run in re.findall("`+", item.detail)), default=0)
    fence = "`" * max(3, longest + 1)
    return [result, "", f"  {fence}text", *(f"  {line}" for line in item.detail.splitlines()), f"  {fence}", ""]


def _findings(items: tuple[Finding, ...]) -> list[str]:
    """Return the lines of all findings."""
    return [line for item in items for line in _finding(item)] or ["Er zijn geen bevindingen."]


def _section(title: str, lines: list[str]) -> list[str]:
    """Return a section with its heading."""
    return [f"## {title}", "", *lines, ""]


def render(report: Report) -> str:
    """Return the report as Markdown.

    The text can hold a value that came in through a finding, so the caller has to mask it.
    """
    state = report.state
    usable = state.compared and "usable_at" in state.stamps
    result = "Het herstel is geslaagd." if usable else "Het herstel is niet geslaagd, of de controle is niet af."
    versions = [("Chart", state.version), *report.versions.items()]
    recovery = [
        f"- Van de start tot het eind van het herstel: {duration(state, 'restore_started', 'restore_ended')}",
        f"- Van de start tot een bruikbaar platform: {duration(state, 'restore_started', 'usable_at')}",
        f"- Opruimen voor het herstel, apart gemeten: {duration(state, 'cleanup_started', 'cleanup_ended')}",
        f"- Aantal pogingen van de controle: {check_attempts(state)}",
        "",
        "De tijd tot een bruikbaar platform bevat ook de pauze tussen het herstel en de controle.",
        "Bij meer dan een poging bevat die tijd ook de pauzes tussen de pogingen van de controle.",
        "De tijd om het verlies te ontdekken en een besluit te nemen telt niet mee.",
    ]
    steps = [(name, _moment(state.stamps.get(first)), duration(state, first, last)) for name, first, last in STEPS]
    names = [
        *(f"- `{name}`" for name in report.secrets),
        "",
        "De S3-sleutels van DuckLake zijn nieuw en komen uit OpenTofu.",
        "De sleutel waarmee de nachtelijke back-up schrijft, komt ook uit OpenTofu.",
    ]
    sections = [
        *_section("Versies en omgeving", _table(("Onderdeel", "Versie"), versions)),
        *_section("Hersteltijd", recovery),
        *_section("Tijd per stap", _table(("Stap", "Start", "Duur"), steps)),
        *_section("Dataverlies", _losses(report)),
        *_section("Stand bij de back-up en na het herstel", _stands(report.t1, report.now)),
        *_section("Bevindingen van het herstel en de controle", _findings(report.findings)),
    ]
    if report.explored:
        title = "Bevindingen van de verkennende run zonder de geheimen van Zitadel"
        sections += _section(title, _findings(report.explored))
    sections += _section("Teruggezette geheimen", names)
    return "\n".join([f"# Hersteltest {state.run_id}", "", result, "", *sections]).rstrip() + "\n"
