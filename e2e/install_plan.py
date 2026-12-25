"""Scenes, subtitle texts, local pages and value checks of the video of a fresh installation."""

import re
from collections.abc import Iterable
from datetime import datetime

from platform_plan import PlatformCheckError, PlatformScene
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from recipe_log import RecipeRun
from recording_plan import RecordingMeta, local_page, title_page
from stage_film import cut_text

STAGES = ("empty", "cluster", "platform", "login", "chain", "answers")
INSTALL_LIMIT_SECONDS = 180
STATE_COMMAND = "just prod-state-list | wc -l"
APPLY_COMMAND = "just prod-apply"
NODES_COMMAND = "kubectl get nodes"
PODS_COMMAND = "kubectl get pods --namespace srdp"
ANSWERS_COMMAND = "just prod-oeapi-check"
EXPECTED_ANSWERS = "no-token=401 no-role=403 with-role=200"
# The Deployments of the parts that the subtitle of the scene `pods` names.
NAMED_DEPLOYMENTS = ("srdp-zitadel", "srdp-dagster-webserver", "api")
MAX_POD_ROWS = 10
MAX_POD_NAME = 50
ELLIPSIS = "…"
RUNNING = "Running"
SUCCEEDED = "Succeeded"
REPLICA_SET = "ReplicaSet"
READY = "Ready"
COLOR_CODE = re.compile(r"\x1b\[[0-9;]*m")
APPLY_SUMMARY = re.compile(r"^Apply complete! Resources: [1-9]\d* added, \d+ changed, \d+ destroyed\.$", re.MULTILINE)

INSTALL_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Dit is een nieuwe installatie van het dataplatform bij OVHcloud.",
            "Alle gegevens in deze video zijn verzonnen.",
        ),
    ),
    PlatformScene(
        key="state",
        texts=(
            "Het programma OpenTofu houdt bij wat het in de cloud heeft gemaakt.",
            "Die lijst telt nul onderdelen: de installatie moet nog beginnen.",
        ),
    ),
    PlatformScene(
        key="apply",
        texts=(
            "Met één commando maakt OpenTofu de onderdelen in de cloud.",
            "In beeld staat het resultaat, met het aantal nieuwe onderdelen.",
        ),
    ),
    PlatformScene(
        key="nodes",
        texts=(
            "Dit zijn de servers van het nieuwe cluster.",
            "Ready betekent dat een server klaar is voor gebruik.",
        ),
    ),
    PlatformScene(
        key="pods",
        texts=(
            "Daarna is het dataplatform op die servers gezet.",
            "Elk onderdeel draait apart, zoals de login, Dagster en de API.",
        ),
    ),
    PlatformScene(
        key="login",
        texts=("Wie het platform opent, komt eerst op de inlogpagina.",),
    ),
    PlatformScene(
        key="cut",
        texts=("Het invullen van de naam en het wachtwoord is uit de video geknipt.",),
    ),
    PlatformScene(
        key="hub",
        texts=("Na het inloggen opent de startpagina met de onderdelen.",),
    ),
    PlatformScene(
        key="run",
        texts=(
            "Het programma Dagster verwerkt de HR-gegevens in een vaste keten.",
            "In het kader staat de nieuwste keer, met de status Success.",
        ),
    ),
    PlatformScene(
        key="answers",
        texts=(
            "Tot slot drie vragen aan de API met de HR-gegevens.",
            "Zonder login of zonder de juiste rol weigert de API: 401 en 403.",
            "Met de juiste rol geeft de API antwoord: 200.",
        ),
    ),
    PlatformScene(
        key="closing",
        texts=("Het platform is geïnstalleerd en de HR-keten werkt.",),
    ),
)


class _Condition(BaseModel):
    type: str
    status: str


class _NodeInfo(BaseModel):
    kubeletVersion: str  # noqa: N815  # field name of the Kubernetes API


class _NodeStatus(BaseModel):
    conditions: list[_Condition]
    nodeInfo: _NodeInfo  # noqa: N815  # field name of the Kubernetes API


class _Node(BaseModel):
    status: _NodeStatus


class _Owner(BaseModel):
    kind: str
    name: str


class _PodMetadata(BaseModel):
    name: str
    ownerReferences: list[_Owner] = Field(default_factory=list)  # noqa: N815  # field name of the Kubernetes API


class _Container(BaseModel):
    ready: bool


class _PodStatus(BaseModel):
    phase: str
    containerStatuses: list[_Container] = Field(default_factory=list)  # noqa: N815  # field name of the Kubernetes API


class _Pod(BaseModel):
    metadata: _PodMetadata
    status: _PodStatus


class _Nodes(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    items: list[_Node]


class _Pods(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    items: list[_Pod]


def cut_scene(scene: PlatformScene, seconds: float) -> PlatformScene:
    """Return the scene with a last subtitle that names the length of the cut."""
    return scene.model_copy(update={"texts": (*scene.texts, cut_text(seconds))})


def install_title_page(meta: RecordingMeta) -> str:
    """Build the title page.

    Args:
        meta: Environment, commit and date of the recording.

    Returns:
        A complete HTML document.
    """
    return title_page(meta, "Een nieuwe installatie bij OVHcloud")


def install_cut_page() -> str:
    """Build the page that stands in for the typing of the login."""
    return local_page("<h1>Inloggen geknipt</h1>\n<p>De naam en het wachtwoord komen niet in beeld.</p>")


def install_closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>Een nieuw platform met een werkende HR-keten</h1>")


def state_count(listing: str) -> str:
    """Check that the OpenTofu state is empty.

    Args:
        listing: Output of `just prod-state-list`.

    Returns:
        The number of resources, which is `0`.

    Raises:
        PlatformCheckError: The list has a line. The message holds no resource address.
    """
    lines = [line for line in listing.splitlines() if line.strip()]
    if lines:
        msg = f"the OpenTofu state is not empty, the list has {len(lines)} lines"
        raise PlatformCheckError(msg)
    return "0"


def apply_summary(log: str) -> str:
    """Return the line of `tofu apply` that counts the new resources.

    Args:
        log: Log of `just prod-apply`, with or without color codes.

    Returns:
        The last summary line, without color codes.

    Raises:
        PlatformCheckError: The log has no summary with new resources.
    """
    found = APPLY_SUMMARY.findall(COLOR_CODE.sub("", log))
    if not found:
        msg = "the log of prod-apply has no summary line with new resources"
        raise PlatformCheckError(msg)
    return found[-1]


def check_fresh_apply(run: RecipeRun, recording_start: datetime) -> None:
    """Check that `prod-apply` ran for the installation in this recording.

    Args:
        run: Result of `just prod-apply`.
        recording_start: Start of the recording, timezone-aware.

    Raises:
        PlatformCheckError: The run started before the recording.
    """
    if run.started_at < recording_start:
        msg = "prod-apply started before this recording, so its log is of an earlier installation"
        raise PlatformCheckError(msg)


def _parse[AnswerT: BaseModel](answer: str, model: type[AnswerT]) -> AnswerT:
    try:
        return model.model_validate_json(answer)
    except ValidationError as err:
        msg = "kubectl gave an unexpected answer"
        raise PlatformCheckError(msg) from err


def _table(rows: Iterable[tuple[str, str, str]]) -> str:
    """Align three columns, with three spaces between them."""
    cells = list(rows)
    first, second = (max(len(row[column]) for row in cells) for column in (0, 1))
    return "\n".join(f"{row[0]:<{first}}   {row[1]:<{second}}   {row[2]}" for row in cells)


def node_table(kubectl_json: str) -> str:
    """Format the nodes of the cluster without a name or an address.

    Args:
        kubectl_json: Output of `kubectl get nodes -o json`.

    Returns:
        A table with a number, the status and the version of each node.

    Raises:
        PlatformCheckError: There is no node, or a node is not ready.
    """
    nodes = _parse(kubectl_json, _Nodes).items
    if not nodes:
        msg = "the cluster has no nodes"
        raise PlatformCheckError(msg)
    rows = [("NODE", "STATUS", "VERSION")]
    for number, node in enumerate(nodes, start=1):
        if _Condition(type=READY, status="True") not in node.status.conditions:
            msg = f"node {number} is not ready"
            raise PlatformCheckError(msg)
        rows.append((str(number), READY, node.status.nodeInfo.kubeletVersion))
    return _table(rows)


def _deployment(pod: _Pod) -> str | None:
    """Return the Deployment of a pod: the name of its ReplicaSet without the hash."""
    owners = [owner.name for owner in pod.metadata.ownerReferences if owner.kind == REPLICA_SET]
    return owners[0].rpartition("-")[0] if owners else None


def _is_ready(pod: _Pod) -> bool:
    containers = pod.status.containerStatuses
    return pod.status.phase == RUNNING and bool(containers) and all(container.ready for container in containers)


def _needs_attention(pod: _Pod) -> bool:
    return not _is_ready(pod) and pod.status.phase != SUCCEEDED


def _pod_row(pod: _Pod) -> tuple[str, str, str]:
    name = pod.metadata.name
    if len(name) > MAX_POD_NAME:
        name = name[: MAX_POD_NAME - len(ELLIPSIS)] + ELLIPSIS
    containers = pod.status.containerStatuses
    ready = sum(container.ready for container in containers)
    return name, f"{ready}/{len(containers)}", pod.status.phase


def pod_table(kubectl_json: str) -> str:
    """Format the pods of the platform.

    The parts that the subtitle names come first, then the pods that are not ready and did not succeed,
    then the running pods and then the finished ones.

    Args:
        kubectl_json: Output of `kubectl get pods -o json` for the namespace of the platform.

    Returns:
        A table of at most `MAX_POD_ROWS` pods with their name, ready containers and phase,
        and a last line with the number of pods and, if there are any, of pods that are not ready.

    Raises:
        PlatformCheckError: A Deployment in `NAMED_DEPLOYMENTS` has no ready pod.
    """
    pods = _parse(kubectl_json, _Pods).items
    ready = {_deployment(pod) for pod in pods if _is_ready(pod)}
    for name in NAMED_DEPLOYMENTS:
        if name not in ready:
            msg = f"{name} has no ready pod"
            raise PlatformCheckError(msg)
    ordered = sorted(
        pods,
        key=lambda pod: (
            _deployment(pod) not in NAMED_DEPLOYMENTS,
            not _needs_attention(pod),
            pod.status.phase != RUNNING,
            pod.metadata.name,
        ),
    )
    shown = ordered[:MAX_POD_ROWS]
    table = _table([("NAME", "READY", "STATUS"), *(_pod_row(pod) for pod in shown)])
    waiting = sum(_needs_attention(pod) for pod in pods)
    note = f", niet gereed: {waiting}" if waiting else ""
    return f"{table}\n\n{len(shown)} van de {len(pods)} pods in beeld{note}"


def check_answers(text: str) -> str:
    """Check the three status codes of the API.

    Args:
        text: Output of `just prod-oeapi-check`.

    Returns:
        The line with the three codes.

    Raises:
        PlatformCheckError: The output is anything else than the expected line.
    """
    line = text.strip()
    if line != EXPECTED_ANSWERS:
        msg = "the API did not answer with 401, 403 and 200"
        raise PlatformCheckError(msg)
    return line
