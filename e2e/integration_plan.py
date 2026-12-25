"""Scenes, subtitle texts, local pages and checks of the video of the integration layer on dev."""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import NamedTuple

from install_plan import READY, Condition, parse_answer, text_table
from platform_plan import PlatformCheckError, PlatformScene
from pydantic import BaseModel, ConfigDict, Field
from recipe_log import plain_text
from recording_plan import local_page

INTEGRATION_STAGES = ("rollout", "uc3", "soap")
HEADING = "De integratielaag bij OVHcloud"
RELEASES = ("gravitee", "integration")
WORKLOADS = ("kafka-connect", "uc3", "camel-soap", "gravitee-apim-gateway")
SOAP_TOPIC = "srdp.hr.contract.changed"
# A file with only a header has no employee in it.
MIN_CSV_LINES = 2
MILLISECONDS = 1000

UC3_LINE = re.compile(r"^UC3 delivered (\S+\.csv) with (\d+) lines$", re.MULTILINE)
SOAP_LINE = re.compile(
    rf"^new message on {re.escape(SOAP_TOPIC)} with timestamp (\d+) ms, the send started at (\d+) ms$", re.MULTILINE
)
GIT_REVISION = re.compile(r"(\S+)@sha1:([0-9a-f]{7})[0-9a-f]{33}")

INTEGRATION_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "De integratielaag brengt gegevens van en naar andere systemen.",
            "Dit is de ontwikkelomgeving, kort dev.",
            "Alle gegevens in deze video zijn verzonnen.",
        ),
    ),
    PlatformScene(
        key="releases",
        texts=(
            "Het programma Flux installeert de integratielaag vanuit git.",
            "Ready betekent dat de installatie is gelukt.",
        ),
    ),
    PlatformScene(
        key="workloads",
        texts=("Deze programma's vormen de keten. Ze draaien alle vier.",),
    ),
    PlatformScene(
        key="uc3",
        texts=(
            "In de HR-bron krijgt een medewerker een andere achternaam.",
            "Daarna staat er een nieuw CSV-bestand bij de ontvanger.",
        ),
    ),
    PlatformScene(
        key="soap",
        texts=(
            "Een testprogramma stuurt een ondertekend SOAP-bericht.",
            "Daarna staat er een nieuw bericht op Kafka.",
        ),
    ),
    PlatformScene(
        key="closing",
        texts=("De keten werkt van de HR-bron tot het bestand bij de ontvanger.",),
    ),
)


class Delivery(NamedTuple):
    """The CSV file that UC3 delivered, and its number of lines."""

    file: str
    lines: int


class Event(NamedTuple):
    """The start of the send, and the moment of the newest message on Kafka."""

    sent_at: datetime
    received_at: datetime


class _Status(BaseModel):
    conditions: list[Condition] = Field(default_factory=list)


class _Chart(BaseModel):
    chartVersion: str  # noqa: N815  # field name of the Flux API


class _Metadata(BaseModel):
    name: str


class _ReleaseStatus(_Status):
    history: list[_Chart] = Field(default_factory=list)


class _Release(BaseModel):
    metadata: _Metadata
    status: _ReleaseStatus


class _Releases(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    items: list[_Release]


class _KustomizationStatus(_Status):
    lastAppliedRevision: str  # noqa: N815  # field name of the Flux API


class _Kustomization(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    status: _KustomizationStatus


class _DeploymentStatus(BaseModel):
    readyReplicas: int = 0  # noqa: N815  # field name of the Kubernetes API


class _Deployment(BaseModel):
    metadata: _Metadata
    status: _DeploymentStatus


class _Deployments(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    items: list[_Deployment]


def closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>Van een wijziging in de bron tot een bestand bij de ontvanger</h1>")


def git_revision(kustomization_json: str) -> str:
    """Return the branch and the short commit that Flux applied.

    Args:
        kustomization_json: Output of `kubectl get kustomization apps -o json`.

    Returns:
        The branch and the first seven characters of the commit.

    Raises:
        PlatformCheckError: The Kustomization is not ready, or its revision is not a commit.
    """
    status = parse_answer(kustomization_json, _Kustomization).status
    revision = GIT_REVISION.fullmatch(status.lastAppliedRevision)
    if not _is_ready(status.conditions) or revision is None:
        msg = "Flux did not apply a commit of git"
        raise PlatformCheckError(msg)
    return f"{revision[1]} {revision[2]}"


def release_table(releases_json: str, revision: str) -> str:
    """Format the HelmReleases of the integration layer with the commit that they come from.

    Args:
        releases_json: Output of `kubectl get helmreleases -o json`.
        revision: Result of `git_revision`.

    Returns:
        A table with the name, the status, the chart version and the commit of each release.

    Raises:
        PlatformCheckError: A release is missing, not ready or never installed.
    """
    found = {item.metadata.name: item.status for item in parse_answer(releases_json, _Releases).items}
    rows = [("ONDERDEEL", "STATUS", "VERSIE", "GIT")]
    for name in RELEASES:
        status = found.get(name)
        if status is None or not status.history or not _is_ready(status.conditions):
            msg = f"the HelmRelease {name} is not ready"
            raise PlatformCheckError(msg)
        rows.append((name, READY, status.history[0].chartVersion, revision))
    return text_table(rows)


def workload_table(deployments_json: str) -> str:
    """Format the programs of the chain with their number of ready pods.

    Args:
        deployments_json: Output of `kubectl get deployments -o json`.

    Returns:
        A table with the name and the number of ready pods of each program.

    Raises:
        PlatformCheckError: A program is missing or has no ready pod. That is so while Kafka is off.
    """
    ready = {
        item.metadata.name: item.status.readyReplicas for item in parse_answer(deployments_json, _Deployments).items
    }
    for name in WORKLOADS:
        if not ready.get(name):
            msg = f"{name} has no ready pod, so turn on Kafka with just padd-kafka-up dev --yes"
            raise PlatformCheckError(msg)
    return text_table([("PROGRAMMA", "PODS KLAAR"), *((name, str(ready[name])) for name in WORKLOADS)])


def parse_delivery(log: str) -> Delivery:
    """Read which file `just padd-uc3-check` found.

    Args:
        log: Output of the recipe.

    Returns:
        The file and its number of lines.

    Raises:
        PlatformCheckError: The output names no file, or the file has no employee.
    """
    found = UC3_LINE.search(plain_text(log))
    if found is None or int(found[2]) < MIN_CSV_LINES:
        msg = "padd-uc3-check names no CSV file with an employee"
        raise PlatformCheckError(msg)
    return Delivery(file=found[1], lines=int(found[2]))


def delivery_table(delivery: Delivery) -> str:
    """Format the delivered file with Dutch labels."""
    return text_table([("nieuw bestand", delivery.file), ("regels", str(delivery.lines))])


def parse_event(log: str) -> Event:
    """Read when `just padd-soap-send` sent its message, and the moment of the newest message on Kafka.

    Args:
        log: Output of the recipe.

    Returns:
        Both moments, in UTC.

    Raises:
        PlatformCheckError: The output names no new message, or the message is older than the send.
    """
    found = SOAP_LINE.search(plain_text(log))
    if found is None or int(found[1]) < int(found[2]):
        msg = "padd-soap-send names no new message"
        raise PlatformCheckError(msg)
    received_at, sent_at = (datetime.fromtimestamp(int(moment) / MILLISECONDS, tz=UTC) for moment in found.groups())
    return Event(sent_at=sent_at, received_at=received_at)


def event_table(event: Event) -> str:
    """Format the moments of the send and of the message, with the topic."""
    return text_table(
        [
            ("verstuurd na", f"{event.sent_at:%H:%M:%S} UTC"),
            ("nieuw bericht", f"{event.received_at:%H:%M:%S} UTC"),
            ("topic", SOAP_TOPIC),
        ]
    )


def _is_ready(conditions: Sequence[Condition]) -> bool:
    return Condition(type=READY, status="True") in conditions
