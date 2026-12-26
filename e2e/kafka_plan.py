"""Scenes, subtitle texts, local pages, parsers and value checks of the two Kafka videos."""

import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from uuid import UUID

from install_plan import READY, Condition, parse_answer, text_table
from platform_plan import PlatformCheckError, PlatformScene
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel
from recipe_log import RecipeRun, plain_text
from recording_plan import local_page

MANAGED_STAGES = ("cluster", "change", "flow", "upgrade", "count")
STRIMZI_STAGES = ("cluster", "flow", "broker", "broker_count", "node", "node_count")
MANAGED_HEADING = "Kafka als dienst bij OVHcloud"
STRIMZI_HEADING = "Kafka met Strimzi, en twee storingen"

NOT_READY = "Not ready"
SERVICE_READY = "READY"
BROKER_COUNT = 3
POD_PREFIX = "srdp-kafka-brokers-"
BROKER_PODS = {f"{POD_PREFIX}{number}": str(number) for number in range(BROKER_COUNT)}
API = "the API of OVHcloud"

COUNTER_QUERY = "SELECT probe_seq FROM employee WHERE id = 1"
COUNTER_COMMAND = f'psql -d hr -c "{COUNTER_QUERY}"'
CHANGED_EMPLOYEE = 2
ONE_ROW = "UPDATE 1"
UPDATE_OP = "u"
CDC_TOPIC = "spike.hr-cdc.public.employee"

STEP_HEADER = re.compile(r"^(OK|FAILED|SKIPPED) (.+)$", re.MULTILINE)
STEP_FAILURES = {"FAILED": "failed", "SKIPPED": "was skipped"}
PROBE_LINE = re.compile(r"^probe: (\{.*\})$", re.MULTILINE)
KAFKA_BLOCK = re.compile(
    r'^  ~ resource "ovh_cloud_project_database" "kafka" \{$(.*?)^    \}$', re.MULTILINE | re.DOTALL
)
VERSION_LINE = re.compile(r'^ +~ version += "([\d.]+)" -> "([\d.]+)"$', re.MULTILINE)
# The recipes write their moments in whole seconds, rounded down.
LOG_RESOLUTION = timedelta(seconds=1)
MOMENT = r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"
PRODUCER_STOP = re.compile(rf"^producer stops at {MOMENT}$", re.MULTILINE)
FAULT_STARTS = {
    "broker": re.compile(rf"^{MOMENT} delete pod (\S+)$", re.MULTILINE),
    "node": re.compile(rf"^{MOMENT} hard reboot of node .+ with broker pod (\S+)$", re.MULTILINE),
}
FAULT_END = re.compile(rf"^{MOMENT} pod (\S+) Ready after (\d+) s$", re.MULTILINE)

KAFKA_TEXT = "Kafka is een doorgeefluik voor berichten tussen programma's."
SYNTHETIC_TEXT = "Alle gegevens in deze video zijn verzonnen."
ALL_READY_TEXT = "Ready betekent dat een broker klaar is. Dat geldt voor alle drie."
NOT_READY_TEXT = "In de tabel is broker {broker} niet klaar voor gebruik: Not ready."
BACK_TEXTS = (
    "Het wachten is uit de video geknipt.",
    "Na {seconds} seconden was broker {broker} weer klaar voor gebruik.",
)
ARRIVED_TEXT = "Alle berichten kwamen aan. Geen bericht was verloren of dubbel."

FLOW_SCENE = PlatformScene(
    key="flow",
    texts=(
        "Een testprogramma verhoogt elke seconde een teller in een database.",
        "De tweede meting is hoger, dus het testprogramma loopt.",
    ),
)

MANAGED_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(KAFKA_TEXT, "Hier is Kafka een dienst die OVHcloud beheert.", SYNTHETIC_TEXT),
    ),
    PlatformScene(
        key="cluster",
        texts=("De dienst bestaat uit drie servers. Zo'n server heet een broker.", ALL_READY_TEXT),
    ),
    PlatformScene(
        key="change_source",
        texts=(
            "De bron is een database met medewerkers.",
            "Medewerker 2 krijgt daar een andere afdeling.",
        ),
    ),
    PlatformScene(
        key="change_event",
        texts=(
            "Het programma Debezium zet die wijziging als bericht op Kafka.",
            "In het bericht staan dezelfde medewerker en dezelfde afdeling.",
        ),
    ),
    FLOW_SCENE,
    PlatformScene(
        key="upgrade_old",
        texts=("Daarna krijgt Kafka een upgrade, van versie {old} naar versie {new}.",),
    ),
    PlatformScene(
        key="upgrade_new",
        texts=("Na de upgrade heeft de dienst versie {new}.", "Alle drie de brokers zijn weer klaar voor gebruik."),
    ),
    PlatformScene(
        key="count",
        texts=("Tijdens de upgrade stuurde een testprogramma berichten door Kafka.", ARRIVED_TEXT),
    ),
    PlatformScene(
        key="closing",
        texts=("De upgrade is klaar, en geen testbericht ging verloren.",),
    ),
)

STRIMZI_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            KAFKA_TEXT,
            "Hier beheren we Kafka zelf, met het programma Strimzi.",
            SYNTHETIC_TEXT,
        ),
    ),
    PlatformScene(
        key="cluster",
        texts=("Kafka bestaat hier uit drie delen, de brokers.", ALL_READY_TEXT),
    ),
    FLOW_SCENE,
    PlatformScene(
        key="broker_down",
        texts=("De eerste storing: een broker wordt met opzet verwijderd.", NOT_READY_TEXT),
    ),
    PlatformScene(key="broker_back", texts=BACK_TEXTS),
    PlatformScene(
        key="broker_count",
        texts=("Tijdens de storing stuurde een testprogramma berichten door Kafka.", ARRIVED_TEXT),
    ),
    PlatformScene(
        key="node_down",
        texts=("De tweede storing: de server onder een broker start opnieuw op.", NOT_READY_TEXT),
    ),
    PlatformScene(key="node_back", texts=BACK_TEXTS),
    PlatformScene(
        key="node_count",
        texts=("Ook tijdens deze storing liepen de testberichten door.", ARRIVED_TEXT),
    ),
    PlatformScene(
        key="closing",
        texts=("Kafka herstelde van beide storingen, zonder verloren testberichten.",),
    ),
)


class ProbeResult(BaseModel, frozen=True):
    """The counts of the test messages of one probe."""

    model_config = ConfigDict(hide_input_in_errors=True)

    sent: int
    received: int
    unique: int
    duplicates: int
    lost: int
    failed: int


class Fault(BaseModel, frozen=True):
    """The broker that a fault hit, and the seconds until it was ready again. Both moments are rounded down."""

    pod: str
    broker: str
    seconds: int
    started_at: AwareDatetime
    ready_at: AwareDatetime


class Outage(BaseModel, frozen=True):
    """Which brokers were ready, and the moments just before the question and just after the answer."""

    states: dict[str, bool]
    asked_at: AwareDatetime
    answered_at: AwareDatetime


class _Employee(BaseModel):
    id: int
    unit: str


class _Change(BaseModel):
    op: str
    after: _Employee


class _Event(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    payload: _Change


class _PodMetadata(BaseModel):
    name: str


class _PodStatus(BaseModel):
    conditions: list[Condition] = Field(default_factory=list)


class _Pod(BaseModel):
    metadata: _PodMetadata
    status: _PodStatus


class _Pods(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    items: list[_Pod]


class _KafkaStatus(BaseModel):
    kafkaVersion: str  # noqa: N815  # field name of the Strimzi API


class _Kafka(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    status: _KafkaStatus


class _Service(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    status: str
    version: str


class _ServiceNode(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    status: str


class _NodeIds(RootModel[list[UUID]]):
    model_config = ConfigDict(hide_input_in_errors=True)


def fill_scene(scene: PlatformScene, values: Mapping[str, str]) -> PlatformScene:
    """Return the scene with the measured values in its texts.

    Args:
        scene: The scene. Its texts can hold `{old}`, `{new}`, `{broker}` and `{seconds}`.
        values: The value per name.

    Returns:
        The scene with the values.

    Raises:
        KeyError: A text needs a value that is not given.
    """
    return scene.model_copy(update={"texts": tuple(text.format_map(values) for text in scene.texts)})


def managed_closing_page(old: str, new: str) -> str:
    """Build the closing page of the managed Kafka video, with both versions."""
    return local_page(f"<h1>Van versie {old} naar {new}, zonder verloren testberichten</h1>")


def strimzi_closing_page() -> str:
    """Build the closing page of the Strimzi video."""
    return local_page("<h1>Twee storingen, geen verloren testberichten</h1>")


def update_command(run_id: str) -> str:
    """Return the statement that `kafka-spike-run local` runs on the source."""
    return f"psql -d hr -c \"UPDATE employee SET unit = '{_unit(run_id)}' WHERE id = {CHANGED_EMPLOYEE}\""


def event_command(run_id: str) -> str:
    """Return the call with which `kafka-spike-run local` waits for the change event."""
    return f"runner cdc --topic {CDC_TOPIC} --unit {_unit(run_id)}"


def _unit(run_id: str) -> str:
    return f"HR-{run_id}"


def step_block(log: str, name: str) -> str:
    """Return the output of one step of `just kafka-spike-run`, and of no other step.

    Args:
        log: Log of the run, with or without color codes.
        name: Name of the step.

    Returns:
        The lines between the line `OK <name>` and the next step.

    Raises:
        PlatformCheckError: The step failed, was skipped or is missing. The message quotes nothing of the log.
    """
    text = plain_text(log)
    headers = list(STEP_HEADER.finditer(text))
    for index, header in enumerate(headers):
        result, found = header.groups()
        if found != name:
            continue
        if result in STEP_FAILURES:
            msg = f"the step {name} {STEP_FAILURES[result]}"
            raise PlatformCheckError(msg)
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        return text[header.end() : end].strip("\n")
    msg = f"the step {name} is missing in the log"
    raise PlatformCheckError(msg)


def update_result(log: str) -> str:
    """Check that the change in the source hit one row.

    Args:
        log: Log of `just kafka-spike-run local`.

    Returns:
        The answer of Postgres.

    Raises:
        PlatformCheckError: The step has no result, or its answer is anything else.
    """
    if step_block(log, "source update").strip() != ONE_ROW:
        msg = "the update in the source did not change one row"
        raise PlatformCheckError(msg)
    return ONE_ROW


def change_event(log: str, run_id: str) -> str:
    """Reduce the change event to three fields, and check that it is the change of the source.

    Args:
        log: Log of `just kafka-spike-run local`.
        run_id: ID of that run.

    Returns:
        A table with the operation, the employee and the unit.

    Raises:
        PlatformCheckError: The step has no result, or the event is of another change.
    """
    lines = [line for line in step_block(log, "cdc read").splitlines() if line.startswith("{")]
    if not lines:
        msg = "the step cdc read has no event"
        raise PlatformCheckError(msg)
    change = parse_answer(lines[-1], _Event, "the step cdc read").payload
    if (change.op, change.after.id, change.after.unit) != (UPDATE_OP, CHANGED_EMPLOYEE, _unit(run_id)):
        msg = "the event is not the change that this run made in the source"
        raise PlatformCheckError(msg)
    rows = [
        ("bewerking", f"{change.op} (update)"),
        ("medewerker", str(change.after.id)),
        ("afdeling", change.after.unit),
    ]
    return text_table(rows)


def check_counter(first: int, second: int) -> str:
    """Check that the counter in the source goes up.

    Args:
        first: First value.
        second: Value some seconds later.

    Returns:
        Short description of what was seen.

    Raises:
        PlatformCheckError: The second value is not higher.
    """
    if second <= first:
        msg = f"the counter does not go up: {first}, then {second}"
        raise PlatformCheckError(msg)
    return f"the counter went from {first} to {second}"


def counter_lines(first: int, second: int, seconds: float) -> str:
    """Format both values of the counter with the seconds between them."""
    return text_table(
        [("eerste meting", str(first), ""), ("tweede meting", str(second), f"{round(seconds)} seconden later")]
    )


def version_change(log: str) -> tuple[str, str]:
    """Read the old and the new version of the managed Kafka from the plan in a log.

    Args:
        log: Log of `just kafka-spike-apply`, with or without color codes.

    Returns:
        The old and the new version.

    Raises:
        PlatformCheckError: The log has no change of the version of Kafka.
    """
    block = KAFKA_BLOCK.search(plain_text(log))
    change = VERSION_LINE.search(block[1]) if block else None
    if change is None:
        msg = "the log of kafka-spike-apply has no new version of Kafka"
        raise PlatformCheckError(msg)
    return change[1], change[2]


def settled_upgrade(apply: RecipeRun, settle: RecipeRun) -> RecipeRun:
    """Join the apply of an upgrade and the wait until the brokers run the new version.

    Args:
        apply: Result of `kafka-spike-apply`, with the plan.
        settle: Result of `kafka-spike-settle`.

    Returns:
        The log and the start of the apply, with the end of the wait.

    Raises:
        PlatformCheckError: The wait started before the end of the apply, or was for another version.
    """
    _old, new = version_change(apply.log)
    if settle.started_at < apply.ended_at or f"settled on {new}" not in plain_text(settle.log).splitlines():
        msg = f"kafka-spike-settle is not of the upgrade to {new}, so run it after kafka-spike-apply"
        raise PlatformCheckError(msg)
    return apply.model_copy(update={"ended_at": settle.ended_at})


def parse_fault(log: str, kind: str) -> Fault:
    """Read which broker a fault hit and when it was back.

    Args:
        log: Log of `just kafka-profile-spike-fault <kind>`.
        kind: `broker` or `node`.

    Returns:
        The broker and the seconds until it was ready.

    Raises:
        PlatformCheckError: The log is of another kind, or the same broker is not back.
    """
    text = plain_text(log)
    start, end = FAULT_STARTS[kind].search(text), FAULT_END.search(text)
    if start is None or end is None or start[2] != end[2] or start[2] not in BROKER_PODS:
        msg = f"the log of kafka-profile-spike-fault has no complete {kind} fault"
        raise PlatformCheckError(msg)
    return Fault(
        pod=start[2],
        broker=BROKER_PODS[start[2]],
        seconds=int(end[3]),
        started_at=datetime.fromisoformat(start[1]),
        ready_at=datetime.fromisoformat(end[1]),
    )


def check_outage(outage: Outage, fault: Fault) -> None:
    """Check that the broker of a fault was seen as not ready during that fault.

    Args:
        outage: The first answer in which a broker was not ready.
        fault: The fault.

    Raises:
        PlatformCheckError: The broker was ready, or the question or the answer can lie outside the fault.
    """
    during = fault.started_at + LOG_RESOLUTION <= outage.asked_at and outage.answered_at <= fault.ready_at
    if outage.states[fault.broker] or not during:
        msg = f"broker {fault.broker} was not seen as down during the fault"
        raise PlatformCheckError(msg)


def parse_probe(log: str) -> ProbeResult:
    """Read the counts of the Kafka probe.

    Args:
        log: Log of `just kafka-spike-run probe-stop`.

    Returns:
        The counts of the line `probe: {...}`.

    Raises:
        PlatformCheckError: The log has no such line, or the line has another shape.
    """
    found = PROBE_LINE.findall(plain_text(log))
    if not found:
        msg = "the log of probe-stop has no counts of the probe"
        raise PlatformCheckError(msg)
    return parse_answer(found[-1], ProbeResult, "the probe")


def check_no_loss(result: ProbeResult) -> str:
    """Check that every test message arrived once.

    Args:
        result: The counts.

    Returns:
        Short description of what was seen.

    Raises:
        PlatformCheckError: No message was sent, or a message is lost, double or not delivered.
    """
    if result.sent == 0:
        msg = "the probe sent no message"
        raise PlatformCheckError(msg)
    if result.lost or result.duplicates or result.failed:
        msg = f"the probe is not clean: lost {result.lost}, duplicates {result.duplicates}, failed {result.failed}"
        raise PlatformCheckError(msg)
    return f"{result.sent} sent, {result.received} received, none lost and none double"


def probe_table(result: ProbeResult) -> str:
    """Format the counts with Dutch labels."""
    return text_table(
        [
            ("verstuurd", str(result.sent)),
            ("ontvangen", str(result.received)),
            ("dubbel", str(result.duplicates)),
            ("verloren", str(result.lost)),
        ]
    )


def producer_stop(log: str) -> datetime:
    """Read the moment just before the producer of the probe got its stop signal.

    Args:
        log: Log of `just kafka-spike-run probe-stop`.

    Returns:
        The moment, rounded down to a whole second.

    Raises:
        PlatformCheckError: The log has no such moment.
    """
    found = PRODUCER_STOP.search(plain_text(log))
    if found is None:
        msg = "the log of probe-stop does not say when the producer stopped"
        raise PlatformCheckError(msg)
    return datetime.fromisoformat(found[1])


def check_probe_covers(running_at: datetime, stopped_at: datetime, change: RecipeRun) -> None:
    """Check that the probe ran before a change started and after it ended.

    Args:
        running_at: Moment at which `probe-start` was done.
        stopped_at: Moment of `producer_stop`.
        change: Result of the upgrade or the fault, with moments rounded down to a whole second.

    Raises:
        PlatformCheckError: The probe started later or stopped earlier.
    """
    if running_at > change.started_at or stopped_at < change.ended_at + LOG_RESOLUTION:
        msg = "the newest probe did not run during the whole change: start it before the change and stop it after"
        raise PlatformCheckError(msg)


def pod_states(kubectl_json: str) -> dict[str, bool]:
    """Read which of the three Strimzi brokers are ready.

    Args:
        kubectl_json: Output of `kubectl get pods -o json` for the broker pods.

    Returns:
        Whether each broker is ready, by its number. A broker without a pod is not ready.

    Raises:
        PlatformCheckError: The answer has another shape or holds another pod.
    """
    pods = parse_answer(kubectl_json, _Pods).items
    if any(pod.metadata.name not in BROKER_PODS for pod in pods):
        msg = "the cluster has other pods than the three brokers"
        raise PlatformCheckError(msg)
    ready = Condition(type=READY, status="True")
    up = {pod.metadata.name for pod in pods if ready in pod.status.conditions}
    return {number: name in up for name, number in BROKER_PODS.items()}


def strimzi_version(kubectl_json: str) -> str:
    """Return the Kafka version that runs, from `kubectl get kafka <name> -o json`."""
    return parse_answer(kubectl_json, _Kafka).status.kafkaVersion


def node_ids(api_json: str) -> list[str]:
    """Return the node IDs from the node list of a managed service."""
    return [str(node) for node in parse_answer(api_json, _NodeIds, API).root]


def node_states(api_json: Sequence[str]) -> dict[str, bool]:
    """Read which nodes of a managed service are ready.

    Args:
        api_json: One answer of the API per node.

    Returns:
        Whether each broker is ready, by its number in the list, from 1.
    """
    nodes = [parse_answer(answer, _ServiceNode, API) for answer in api_json]
    return {str(number): node.status == SERVICE_READY for number, node in enumerate(nodes, start=1)}


def service_version(api_json: str) -> str:
    """Return the version of a managed service that is ready.

    Args:
        api_json: Answer of the API for the service.

    Returns:
        The version.

    Raises:
        PlatformCheckError: The answer has another shape, or the service has another status.
    """
    service = parse_answer(api_json, _Service, API)
    if service.status != SERVICE_READY:
        msg = f"the managed Kafka has status {service.status}"
        raise PlatformCheckError(msg)
    return service.version


def check_ready(states: Mapping[str, bool]) -> None:
    """Check that there are three brokers and that all of them are ready.

    Raises:
        PlatformCheckError: There is another number of brokers, or a broker is not ready.
    """
    if len(states) != BROKER_COUNT:
        msg = f"the cluster has {len(states)} brokers, not {BROKER_COUNT}"
        raise PlatformCheckError(msg)
    for broker, ready in states.items():
        if not ready:
            msg = f"broker {broker} is not ready"
            raise PlatformCheckError(msg)


def broker_table(states: Mapping[str, bool], version: str) -> str:
    """Format the brokers with their number, status and version."""
    rows = [(broker, READY if ready else NOT_READY, version) for broker, ready in states.items()]
    return text_table([("BROKER", "STATUS", "VERSION"), *rows])
