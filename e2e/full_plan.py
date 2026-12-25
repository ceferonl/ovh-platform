"""Scenes, subtitle texts, commands and value checks of the recording of the whole chain."""

import csv
import io
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import NamedTuple

import polars as pl
from platform_plan import PlatformScene
from pydantic import BaseModel, TypeAdapter, ValidationError
from recording_plan import CREATE_OPS, GATEWAY_EMPLOYEE_CODE, UPDATE_OP, RecordingCheckError, local_page

from seed.source import MUTATION_FTE_AFTER, MUTATION_FTE_BEFORE
from srdp.cdc import OP_COLUMN

MAX_FULL_SECONDS = 330
GOLD_SUBJECT = "gold/hr_employee"
HEADER_SEPARATOR = "|#|"
DELIVERY_ATTEMPTS = "5"
SHOWN_HEADERS = ("uc3_attempts", "uc3_failed_at", "ce_time", "ce_id")
SHOWN_COLUMNS = ("employee_number", "display_name", "fte")
EXIT_LINE = "uc3-replay: the replay ended with exit code 0."

DEAD_LETTER_COMMAND = (
    'just uc3-dlt | grep "$RUN_ID" | sed "s/|#|/\\n/g" | grep -E "^(uc3_attempts|uc3_failed_at|ce_time|ce_id):"'
)
REPLAY_COMMAND = 'just uc3-replay | grep -E "$RUN_ID|exit code"'
FILES_COMMAND = 'just uc3-files | grep "$RUN_ID"'
DELIVERY_COMMAND = 'just uc3-files "hr-medewerkers-$RUN_ID.csv" | grep -E "employee_number|100042" | cut -d, -f2,6,7'  # columns of the CSV

FULL_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Deze video volgt één wijziging door de hele HR-keten.",
            "Alle gegevens in deze video zijn verzonnen.",
        ),
    ),
    PlatformScene(
        key="DP-1",
        texts=(
            "Dit is het contract van medewerker 100042 in het platform.",
            "De kolom fte zegt hoe groot de baan is. Nu is dat 0,6.",
        ),
    ),
    PlatformScene(
        key="DP-2",
        texts=(
            "In de bron wordt de fte van dit contract 1,0. Dat is een volledige baan.",
            "Hierna volgt de video wat het platform met die wijziging doet.",
        ),
    ),
    PlatformScene(
        key="DP-3",
        texts=(
            "Het programma Dagster haalt de wijziging op en verwerkt haar in stappen.",
            "De verwerking lukte in {seconds} seconden. Het wachten is uit de video geknipt.",
        ),
    ),
    PlatformScene(
        key="DP-4",
        texts=(
            "De eerste laag heet brons. Daar staan de oude en de nieuwe fte.",
            "Ook de tweede laag, zilver, bewaart allebei de waarden.",
            "De derde laag, goud, sluit de oude waarde af. Nu geldt fte 1,0.",
        ),
    ),
    PlatformScene(
        key="GW-3",
        texts=(
            "Een ander programma vraagt via de API welke medewerkers zijn veranderd.",
            "Het antwoord is alleen medewerker 100042, met fte 1,0.",
        ),
    ),
    PlatformScene(
        key="SB-1",
        texts=(
            "Het platform krijgt elke wijziging uit het logboek van de database.",
            "De bovenste regel is de wijziging. De letter u staat voor update.",
        ),
    ),
    PlatformScene(
        key="SB-3",
        texts=(
            "Het platform levert ook een bestand af, maar de ontvanger staat met opzet uit.",
            "Na vijf pogingen in {seconds} seconden staat het bericht apart. Het wachten is geknipt.",
        ),
    ),
    PlatformScene(
        key="SB-4",
        texts=(
            "De ontvanger staat weer aan. Het bericht is opnieuw verwerkt, en dat is gelukt.",
            "Het bestand staat nu bij de ontvanger. Het tweede bestand meldt dat het klaar is.",
            "In het bestand heeft medewerker 100042 de nieuwe fte van 1,0.",
        ),
    ),
    PlatformScene(
        key="ML-1",
        texts=(
            "Het programma Marquez tekent de weg van de gegevens, van links naar rechts.",
            "Dit is het einde van die weg, met rechts de map van het bestand.",
        ),
    ),
    PlatformScene(
        key="ML-2",
        texts=(
            "Grafana houdt de leveringen bij. De groene piek is de mislukte levering.",
            "Deze grafiek telt de berichten die apart staan. De teller ging van 0 naar 1.",
        ),
    ),
    PlatformScene(
        key="closing",
        texts=("De wijziging kwam in de API en in het bestand, ook na een mislukte levering.",),
    ),
)


class Panel(NamedTuple):
    """One filmed panel of the dashboard `Pad D: API gateway`, with the query of the line that rises."""

    number: int
    title: str
    query: str


PANELS = (
    Panel(4, "UC3 deliveries", 'sum(increase(uc3_deliveries_total{job="uc3-camel",outcome="failed"}[5m]))'),
    Panel(6, "UC3 dead letters", 'sum(uc3_dead_letters_total{job="uc3-camel"})'),
)


class _Series(BaseModel):
    values: list[tuple[float, float]]


_SERIES_LIST = TypeAdapter(list[_Series])


def with_seconds(scene: PlatformScene, seconds: float) -> PlatformScene:
    """Fill the real length of a wait in the texts of a scene.

    Args:
        scene: The scene. A text may hold `{seconds}`.
        seconds: Length of the wait. Only whole seconds show.

    Returns:
        The scene with the filled texts.
    """
    return scene.model_copy(update={"texts": tuple(text.format(seconds=int(seconds)) for text in scene.texts)})


def full_closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>Eén wijziging, van bron tot bestand</h1>")


def delivery_file(run_id: str) -> str:
    """Return the name of the CSV file of one run."""
    return f"hr-medewerkers-{run_id}.csv"


def check_cdc(q7: pl.DataFrame) -> str:
    """Check the newest two change events of SB-1.

    Args:
        q7: Result of Q7, newest event first.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: The newest event is not the update to fte 1.0 after the create with fte 0.6.
    """
    rows = [(op, float(fte)) for op, fte in q7.select(OP_COLUMN, "fte").rows()]
    expected = [[(UPDATE_OP, float(MUTATION_FTE_AFTER)), (op, float(MUTATION_FTE_BEFORE))] for op in CREATE_OPS]
    if rows not in expected:
        msg = f"Q7 must give the update to {MUTATION_FTE_AFTER} and then the create, got {rows}"
        raise RecordingCheckError(msg)
    return f"SB-1: the newest event is {UPDATE_OP} with fte {MUTATION_FTE_AFTER}, after a create."


def _dead_letter(text: str, run_id: str) -> Mapping[str, str]:
    """Return the headers of the newest dead letter of a run, in the order of the topic."""
    for line in reversed(text.splitlines()):
        headers = dict(header.partition(":")[::2] for header in line.strip().split(HEADER_SEPARATOR))
        if headers.get("ce_id") == f"{run_id}:{GOLD_SUBJECT}":
            return headers
    msg = f"there is no dead letter with ce_id {run_id}:{GOLD_SUBJECT}"
    raise RecordingCheckError(msg)


def check_dead_letter(text: str, run_id: str) -> str:
    """Check that the delivery of a run is on the dead-letter topic.

    Args:
        text: Output of `just uc3-dlt`, one message per line.
        run_id: Id of the chain run.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: No message has the `ce_id` of the run, or it was not tried five times.
    """
    headers = _dead_letter(text, run_id)
    if headers.get("uc3_attempts") != DELIVERY_ATTEMPTS:
        msg = f"the dead letter must name {DELIVERY_ATTEMPTS} attempts, got {headers.get('uc3_attempts')}"
        raise RecordingCheckError(msg)
    return f"SB-3: the dead letter {headers['ce_id']} was tried {DELIVERY_ATTEMPTS} times."


def dead_letter_lines(text: str, run_id: str) -> str:
    """Return the shown headers of the dead letter of a run, as `DEAD_LETTER_COMMAND` prints them.

    Args:
        text: Output of `just uc3-dlt`.
        run_id: Id of the chain run.

    Returns:
        One header per line.

    Raises:
        RecordingCheckError: No message has the `ce_id` of the run.
    """
    headers = _dead_letter(text, run_id)
    return "\n".join(f"{name}:{value}" for name, value in headers.items() if name in SHOWN_HEADERS)


def dead_letter_seconds(text: str, run_id: str) -> float:
    """Return the time from the event of the gold table to the dead letter of a run.

    Args:
        text: Output of `just uc3-dlt`.
        run_id: Id of the chain run.

    Returns:
        Seconds between the headers `ce_time` and `uc3_failed_at`.

    Raises:
        RecordingCheckError: No message has the `ce_id` of the run.
    """
    headers = _dead_letter(text, run_id)
    waited = datetime.fromisoformat(headers["uc3_failed_at"]) - datetime.fromisoformat(headers["ce_time"])
    return waited.total_seconds()


def replay_lines(output: str, run_id: str) -> str:
    """Return the shown lines of a replay, as `REPLAY_COMMAND` prints them.

    Args:
        output: Output of `just uc3-replay`.
        run_id: Id of the chain run.

    Returns:
        The lines of the run and the line with the exit code.

    Raises:
        RecordingCheckError: The replay did not write and report the file of the run, or did not end with code 0.
    """
    file = delivery_file(run_id)
    shown = "\n".join(line for line in output.splitlines() if run_id in line or "exit code" in line)
    missing = [part for part in (f"wrote {file}", f"reported {file}", EXIT_LINE) if part not in shown]
    if missing:
        msg = f"the output of the replay lacks {missing}"
        raise RecordingCheckError(msg)
    return shown


def file_lines(listing: str, run_id: str) -> str:
    """Return the files of a run, as `FILES_COMMAND` prints them.

    Args:
        listing: Output of `just uc3-files`.
        run_id: Id of the chain run.

    Returns:
        The CSV file and its `.done` file, one per line.

    Raises:
        RecordingCheckError: The receiver does not hold exactly these two files of the run.
    """
    expected = [delivery_file(run_id), f"{delivery_file(run_id)}.done"]
    found = [line for line in listing.splitlines() if run_id in line]
    if found != expected:
        msg = f"the receiver must hold {expected[0]} with a .done file, got {found}"
        raise RecordingCheckError(msg)
    return "\n".join(found)


def check_any_delivery(listing: str, run_ids: Collection[str]) -> str:
    """Check that one of the runs delivered its file.

    Args:
        listing: Output of `just uc3-files`.
        run_ids: Ids of the chain runs.

    Returns:
        Id of a run with a CSV file and a `.done` file.

    Raises:
        RecordingCheckError: No run has both files.
    """
    names = set(listing.splitlines())
    for run_id in run_ids:
        if {delivery_file(run_id), f"{delivery_file(run_id)}.done"} <= names:
            return run_id
    msg = f"no run of {sorted(run_ids)} has a CSV file with a .done file"
    raise RecordingCheckError(msg)


def _changed_rows(text: str) -> list[dict[str, str]]:
    rows = csv.DictReader(io.StringIO(text))
    return [row for row in rows if row.get("employee_number") == GATEWAY_EMPLOYEE_CODE]


def check_delivery(text: str, run_id: str) -> str:
    """Check that the delivered file holds the change.

    Args:
        text: Content of the CSV file.
        run_id: Id of the chain run.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: The file does not hold one row of employee 100042 with fte 1.0.
    """
    values = [row.get("fte") for row in _changed_rows(text)]
    if values != [str(MUTATION_FTE_AFTER)]:
        msg = f"the file must hold employee {GATEWAY_EMPLOYEE_CODE} once with fte {MUTATION_FTE_AFTER}, got {values}"
        raise RecordingCheckError(msg)
    return f"SB-4: {delivery_file(run_id)} holds employee {GATEWAY_EMPLOYEE_CODE} with fte {MUTATION_FTE_AFTER}."


def delivery_lines(text: str) -> str:
    """Return the changed row of the delivered file, as `DELIVERY_COMMAND` prints it.

    Args:
        text: Content of the CSV file.

    Returns:
        The header and the row of employee 100042, with three columns.
    """
    rows = [",".join(row[column] for column in SHOWN_COLUMNS) for row in _changed_rows(text)]
    return "\n".join([",".join(SHOWN_COLUMNS), *rows])


def check_panel(answer: str, title: str) -> str:
    """Check that the line of a panel rises from zero to one failure.

    Args:
        answer: Samples since the launch of the run, as `promtool query range -o json` prints them.
        title: Title of the panel.

    Returns:
        Short description of what was seen.

    Raises:
        RecordingCheckError: There is no single series, or it does not start at 0 and rise to 1.
    """
    try:
        series = _SERIES_LIST.validate_json(answer)
    except ValidationError as err:
        msg = f"Prometheus gave an unexpected answer for {title}"
        raise RecordingCheckError(msg) from err
    values = [value for one in series for _, value in one.values]
    if len(series) != 1 or values[0] != 0 or round(max(values)) != 1:
        msg = f"{title} must be one line that rises from 0 to 1, got {len(series)} lines with {values}"
        raise RecordingCheckError(msg)
    return f"{title} rises from 0 to 1 after the launch of the run"
