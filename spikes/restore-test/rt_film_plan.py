# SPDX-License-Identifier: MPL-2.0
"""Scenes, subtitle texts, local pages and checks of the recovery test video."""

import html
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime

from platform_plan import PlatformScene
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from recording_plan import RecordingCheckError, RecordingMeta, employee_summary, format_date_nl, local_page
from rt_report import STEPS, duration, layer_of
from rt_stand import Stand, StandError, differences, require_layers
from rt_state import RunState

from srdp.orchestration.chain import CHAIN_JOB_NAME

VIDEO_STEM = "hersteltest-platform"
RUN_QUERY = (
    f'{{ runsOrError(filter: {{pipelineName: "{CHAIN_JOB_NAME}", statuses: [SUCCESS]}}, limit: 1) '
    "{ ... on Runs { results { runId endTime repositoryOrigin { repositoryLocationName } } } } }"
)
API_COMMAND = 'curl -H "Authorization: Bearer $TOKEN" "$API/persons?affiliations=employee&pageSize=10"'
BACKUP_COMMAND = "just restore-test-backup"
LOSE_COMMAND = "just restore-test-lose"
RESTORE_COMMAND = "just restore-test-restore"
CHECK_COMMAND = "just restore-test-check"
# The API refuses an account without the role with this status.
REFUSED_STATUS = 403
SHOWN_EMPLOYEES = 3
RESTORE_PREFIX = "Herstel: "
MINUTES_FIELD = "{minutes}"
MINUTE = 60
LAYER_NAMES = {
    "lake.bronze": "Brons",
    "lake.silver": "Zilver",
    "lake.gold": "Goud",
    "lake.platinum": "Platina",
    "ods": "ODS",
    "hr": "HR-bron",
}

BEFORE_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Dit platform draait bij OVHcloud, en alle gegevens zijn verzonnen.",
            "Straks verdwijnt het, en komt het terug uit een back-up.",
        ),
    ),
    PlatformScene(
        key="login",
        texts=(
            "Inloggen gaat via de eigen loginpagina van het platform.",
            "Het invullen is uit de video geknipt, want een wachtwoord blijft geheim.",
        ),
    ),
    PlatformScene(key="run", texts=("Dagster toont de laatste geslaagde run van de HR-keten.",)),
    PlatformScene(
        key="api",
        texts=(
            "De API geeft medewerkers aan een account met de rol hr-reader.",
            "Een account zonder die rol krijgt geen gegevens.",
        ),
    ),
    PlatformScene(key="rows", texts=("Zoveel rijen had elke laag op het moment van de back-up.",)),
)
AFTER_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="loss",
        texts=(
            "Daarna zijn het cluster en de databucket vernietigd.",
            "De back-up staat buiten dat cluster en bleef bewaard.",
        ),
    ),
    PlatformScene(
        key="restore",
        texts=(
            "Een nieuw, leeg cluster krijgt de back-up terug.",
            "Dit herstel duurde ongeveer {minutes}.",
        ),
    ),
    PlatformScene(
        key="rows",
        texts=("Elke tabel heeft weer evenveel rijen en dezelfde inhoud als bij de back-up.",),
    ),
    PlatformScene(key="login", texts=("De loginpagina werkt weer, met hetzelfde account en wachtwoord.",)),
    PlatformScene(key="run", texts=("Na het herstel is een nieuwe run van de HR-keten geslaagd.",)),
    PlatformScene(key="api", texts=("Ook de API geeft weer medewerkers, en alleen met de juiste rol.",)),
    PlatformScene(key="closing", texts=("Het hele platform is terug uit een back-up buiten het cluster.",)),
)


class FilmCheckError(AssertionError):
    """The platform or the run does not show what the subtitles say."""


class ChainRun(BaseModel, frozen=True):
    """A successful run of the HR chain."""

    run_id: str
    location: str
    ended_at: AwareDatetime


class _Origin(BaseModel):
    repositoryLocationName: str  # noqa: N815  # field name of the Dagster GraphQL API


class _Run(BaseModel):
    runId: str  # noqa: N815  # field name of the Dagster GraphQL API
    endTime: AwareDatetime  # noqa: N815  # field name of the Dagster GraphQL API
    repositoryOrigin: _Origin  # noqa: N815  # field name of the Dagster GraphQL API


class _Runs(BaseModel):
    results: list[_Run]


class _RunsData(BaseModel):
    runsOrError: _Runs  # noqa: N815  # field name of the Dagster GraphQL API


class _RunsAnswer(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    data: _RunsData


def latest_run(answer: Mapping[str, object], after: datetime | None) -> ChainRun:
    """Read the latest successful run of the HR chain.

    Args:
        answer: Answer of Dagster to `RUN_QUERY`.
        after: Moment the run must have ended after, or None for any moment.

    Returns:
        The run.

    Raises:
        FilmCheckError: The answer has another shape, has no run, or the run ended before `after`.
    """
    try:
        runs = _RunsAnswer.model_validate(answer).data.runsOrError.results
    except ValidationError as err:
        msg = "Dagster gave an unexpected answer to the query for the latest run"
        raise FilmCheckError(msg) from err
    if not runs:
        msg = f"Dagster has no successful run of {CHAIN_JOB_NAME}"
        raise FilmCheckError(msg)
    run = runs[0]
    if after is not None and run.endTime < after:
        msg = f"the latest successful run of {CHAIN_JOB_NAME} ended before the restore"
        raise FilmCheckError(msg)
    return ChainRun(run_id=run.runId, location=run.repositoryOrigin.repositoryLocationName, ended_at=run.endTime)


def _per_layer(stand: Stand) -> tuple[Counter[str], Counter[str]]:
    tables, rows = Counter[str](), Counter[str]()
    for name, table in stand.tables.items():
        tables[layer_of(name)] += 1
        rows[layer_of(name)] += table.rows
    return tables, rows


def stand_lines(t1: Stand, now: Stand | None) -> str:
    """Format the number of tables and rows per layer as aligned columns.

    Args:
        t1: The stand at the time of the backup.
        now: The stand after the restore, or None to show T1 only.

    Returns:
        A heading, one line per layer and a line with the total.
    """
    sizes = [_per_layer(stand) for stand in (t1, now) if stand is not None]
    found = {layer for tables, _ in sizes for layer in tables}
    layers = [layer for layer in LAYER_NAMES if layer in found] + sorted(found - LAYER_NAMES.keys())
    heads = ("Rijen",) if now is None else ("back-up", "herstel")
    table = [("Laag", "Tabellen", *heads)]
    table += [
        (LAYER_NAMES.get(layer, layer), str(sizes[0][0][layer]), *(str(rows[layer]) for _, rows in sizes))
        for layer in layers
    ]
    table.append(("Totaal", str(sizes[0][0].total()), *(str(rows.total()) for _, rows in sizes)))
    width = max(len(row[0]) for row in table)
    return "\n".join(f"{label:<{width}}" + "".join(f"{cell:>10}" for cell in cells) for label, *cells in table)


def require_equal_stand(t1: Stand, now: Stand) -> None:
    """Check that the stand after the restore equals T1 and has all layers.

    Args:
        t1: The stand at the time of the backup.
        now: The stand after the restore.

    Raises:
        FilmCheckError: A table or service differs, or a layer or service is empty.
    """
    changed = differences(t1, now)
    if changed:
        msg = f"the stand differs from T1: {'; '.join(changed)}"
        raise FilmCheckError(msg)
    try:
        require_layers(now)
    except StandError as err:
        raise FilmCheckError(str(err)) from err


def _require_stamps(state: RunState, *names: str) -> None:
    missing = [name for name in names if name not in state.stamps]
    if missing:
        msg = f"the run state has no stamp {', '.join(missing)}"
        raise FilmCheckError(msg)


def loss_lines(state: RunState) -> str:
    """Format what the loss destroyed and how long that took.

    Args:
        state: The state of the run.

    Returns:
        Lines for the page of the loss.

    Raises:
        FilmCheckError: A stamp of the cleanup is missing.
    """
    _require_stamps(state, "cleanup_started", "cleanup_ended")
    return (
        "Cluster       vernietigd\n"
        "Databucket    vernietigd\n"
        "Back-up       bewaard, buiten het cluster\n"
        f"Duur          {duration(state, 'cleanup_started', 'cleanup_ended')}"
    )


def restore_lines(state: RunState) -> str:
    """Format the duration of each restore step.

    Args:
        state: The state of the run.

    Returns:
        One line per restore step.

    Raises:
        FilmCheckError: A stamp of a step is missing.
    """
    steps = [(name.removeprefix(RESTORE_PREFIX), *stamps) for name, *stamps in STEPS if name.startswith(RESTORE_PREFIX)]
    _require_stamps(state, *dict.fromkeys(stamp for _, *stamps in steps for stamp in stamps))
    width = max(len(name) for name, _, _ in steps)
    return "\n".join(f"{name:<{width}}  {duration(state, first, last)}" for name, first, last in steps)


def with_minutes(scene: PlatformScene, state: RunState) -> PlatformScene:
    """Fill the time of the restore in the texts of a scene.

    Args:
        scene: A scene, with or without `{minutes}` in its texts.
        state: The state of the run.

    Returns:
        The scene with the time in whole minutes, at least one.

    Raises:
        FilmCheckError: The scene names the time and a stamp of the restore is missing.
    """
    if not any(MINUTES_FIELD in text for text in scene.texts):
        return scene
    _require_stamps(state, "restore_started", "restore_ended")
    seconds = (state.stamps["restore_ended"] - state.stamps["restore_started"]).total_seconds()
    minutes = max(1, round(seconds / MINUTE))
    shown = f"{minutes} {'minuut' if minutes == 1 else 'minuten'}"
    return PlatformScene(key=scene.key, texts=tuple(text.replace(MINUTES_FIELD, shown) for text in scene.texts))


def api_lines(refused: int, items: Sequence[Mapping[str, object]]) -> str:
    """Format the answers of the API to an account without and with the role.

    Args:
        refused: HTTP status for the account without the role.
        items: The `items` of the OEAPI persons answer for the account with the role.

    Returns:
        Both statuses and at most `SHOWN_EMPLOYEES` employees, one JSON object per line.

    Raises:
        FilmCheckError: The status is not `REFUSED_STATUS`, there is no employee, or an item has another shape.
    """
    if refused != REFUSED_STATUS:
        msg = f"the API must give {REFUSED_STATUS} to an account without the role, got {refused}"
        raise FilmCheckError(msg)
    if not items:
        msg = "the API gave no employee"
        raise FilmCheckError(msg)
    try:
        employees = employee_summary(items[:SHOWN_EMPLOYEES])
    except RecordingCheckError as err:
        msg = "the API gave an employee with an unexpected shape"
        raise FilmCheckError(msg) from err
    return "\n".join(
        (
            f"HTTP {REFUSED_STATUS}  account zonder rol",
            "HTTP 200  account met rol hr-reader",
            *(json.dumps(item, ensure_ascii=False) for item in employees),
        )
    )


def film_title_page(meta: RecordingMeta) -> str:
    """Build the title page of the video.

    Args:
        meta: Environment, commit and date of the recording.

    Returns:
        A complete HTML document.
    """
    esc = html.escape
    return local_page(
        "<h1>Hersteltest van het hele platform</h1>\n"
        "<p>Synthetische data</p>\n"
        f"<p>{esc(format_date_nl(meta.recorded_on))}</p>\n"
        f"<p>Omgeving: {esc(meta.environment)}</p>\n"
        f"<p>Commit: {esc(meta.commit)}</p>"
    )


def film_closing_page() -> str:
    """Build the closing page of the video."""
    return local_page("<h1>Hersteld vanaf een back-up buiten het cluster</h1>")
