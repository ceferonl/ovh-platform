"""Offline tests for the scenes, parsers and value checks in `e2e/kafka_plan.py`."""

import json
import traceback
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from install_plan import cut_scene
from kafka_plan import (
    MANAGED_SCENES,
    STRIMZI_SCENES,
    Fault,
    Outage,
    ProbeResult,
    broker_table,
    change_event,
    check_counter,
    check_no_loss,
    check_outage,
    check_probe_covers,
    check_ready,
    counter_lines,
    fill_scene,
    node_ids,
    node_states,
    parse_fault,
    parse_probe,
    pod_states,
    probe_table,
    producer_stop,
    service_version,
    step_block,
    strimzi_version,
    update_result,
    version_change,
)
from platform_plan import PlatformCheckError, PlatformScene
from recipe_log import RecipeRun
from recording_plan import SEGMENT_TAIL_SECONDS
from subtitles import MAX_CUE_SECONDS, MAX_LINE_CHARS, MAX_LINES, cue_seconds, hold_seconds, wrap_cue

ADDRESS = "10.0.0.1"
RUN_ID = "20270115080000"
START = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)
PROBE = '{"sent":94948,"received":94948,"unique":94948,"duplicates":0,"lost":0,"failed":0}'
# The longest values that a live run can give.
VALUES = {"old": "4.2.10", "new": "4.3.10", "broker": "2", "seconds": "900"}


def _filmed(scenes: tuple[PlatformScene, ...]) -> list[PlatformScene]:
    """Return the scenes as they are filmed: with values, and with the cut in the upgrade."""
    filled = [fill_scene(scene, VALUES) for scene in scenes]
    return [cut_scene(scene, 3 * 3600) if scene.key == "upgrade_old" else scene for scene in filled]


BOTH = {"managed": _filmed(MANAGED_SCENES), "strimzi": _filmed(STRIMZI_SCENES)}


@pytest.mark.parametrize(
    ("variant", "keys"),
    [
        (
            "managed",
            "title cluster change_source change_event flow upgrade_old upgrade_new count closing",
        ),
        (
            "strimzi",
            "title cluster flow broker_down broker_back broker_count node_down node_back node_count closing",
        ),
    ],
)
def test_scene_order_is_fixed(variant: str, keys: str) -> None:
    """Every key names the segment files of its scene once."""
    assert [scene.key for scene in BOTH[variant]] == keys.split()


@pytest.mark.parametrize("scene", BOTH["managed"] + BOTH["strimzi"], ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene: PlatformScene) -> None:
    assert scene.texts
    for text in scene.texts:
        assert "{" not in text
        assert len(wrap_cue(text).splitlines()) <= MAX_LINES
        assert all(len(line) <= MAX_LINE_CHARS for line in wrap_cue(text).splitlines())
        assert cue_seconds(text) <= MAX_CUE_SECONDS


@pytest.mark.parametrize("variant", BOTH)
def test_scenes_fit_in_150_seconds(variant: str) -> None:
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS for scene in BOTH[variant])

    assert total <= 150


def test_probe_line_is_parsed() -> None:
    """The line of the Kafka probe counts, and not the line of the CDC probe after it."""
    log = f'OK stop consume\nkafka-spike-probe-consume\n0\nprobe: {PROBE}\ncdc: {{"sent":9,"received":10}}\n'

    assert parse_probe(log) == ProbeResult(sent=94948, received=94948, unique=94948, duplicates=0, lost=0, failed=0)


@pytest.mark.parametrize("log", ["", "probe: no summary\n", 'probe: {"sent":1}\n'], ids=["none", "failed", "short"])
def test_missing_probe_line_is_refused(log: str) -> None:
    with pytest.raises(PlatformCheckError, match="probe"):
        parse_probe(log)


def _probe(**changes: int) -> ProbeResult:
    return ProbeResult.model_validate({**json.loads(PROBE), **changes})


def test_probe_without_loss_passes() -> None:
    assert check_no_loss(_probe()) == "94948 sent, 94948 received, none lost and none double"


@pytest.mark.parametrize("name", ["lost", "duplicates", "failed"])
def test_lost_message_is_refused(name: str) -> None:
    """The subtitle says that every message arrived once."""
    with pytest.raises(PlatformCheckError, match=f"{name} 1"):
        check_no_loss(_probe(**{name: 1}))


def test_empty_probe_is_refused() -> None:
    with pytest.raises(PlatformCheckError, match="sent no message"):
        check_no_loss(_probe(sent=0, received=0, unique=0))


def test_probe_table_has_dutch_labels() -> None:
    table = probe_table(ProbeResult(sent=12, received=11, unique=10, duplicates=1, lost=2, failed=0))

    assert [line.split() for line in table.splitlines()] == [
        ["verstuurd", "12"],
        ["ontvangen", "11"],
        ["dubbel", "1"],
        ["verloren", "2"],
    ]


def test_producer_stop_is_read() -> None:
    log = f"run {RUN_ID}, target probe-stop\nproducer stops at 2027-01-15T08:00:00Z\nOK stop producer\n"

    assert producer_stop(log) == START


def test_log_without_producer_stop_is_refused() -> None:
    """The end of the log says nothing: the recipe sleeps after it stopped the producer."""
    with pytest.raises(PlatformCheckError, match="when the producer stopped"):
        producer_stop(f"OK stop producer\nprobe: {PROBE}\n")


FAULT_SECONDS = 40


@pytest.mark.parametrize(
    ("running", "stopped", "covers"),
    [
        (-180, FAULT_SECONDS + 1, True),
        (0, FAULT_SECONDS + 1, True),
        (0.5, FAULT_SECONDS + 1, False),
        (-180, FAULT_SECONDS, False),
        (-180, 0, False),
    ],
    ids=["around", "just-in-time", "started-late", "same-second", "stopped-at-the-start"],
)
def test_probe_must_cover_the_change(running: float, stopped: float, covers: bool) -> None:  # noqa: FBT001
    """The producer runs before the change starts, and stops in a later second than the change ends."""
    change = RecipeRun(log="", started_at=START, ended_at=START + timedelta(seconds=FAULT_SECONDS))
    moments = START + timedelta(seconds=running), START + timedelta(seconds=stopped)

    if covers:
        check_probe_covers(*moments, change)
    else:
        with pytest.raises(PlatformCheckError, match="did not run during the whole change"):
            check_probe_covers(*moments, change)


LOCAL_LOG = (
    f"run {RUN_ID}, target local\nOK cost\ntotal: EUR 1.11\nOK source update\nUPDATE 1\n"
    "OK cdc read\n Container started\nOK python event\ngelukt\n"
)


def test_step_block_hides_cost() -> None:
    """A block holds the output of its own step only, whatever step stands before or after it."""
    log = "OK cost\ntotal: EUR 1.11\nOK source update\nUPDATE 1\n"

    assert step_block(log, "source update") == "UPDATE 1"
    assert step_block("\x1b[0mOK source update\nUPDATE 1\nOK cost\ntotal: EUR 1.11\n", "source update") == "UPDATE 1"
    assert step_block(LOCAL_LOG, "cdc read") == " Container started"


@pytest.mark.parametrize(
    ("log", "match"),
    [
        ("FAILED cdc read\ntotal: EUR 1.11\n", "failed"),
        ("FAILED source update\nx\nSKIPPED cdc read\n", "skipped"),
        ("OK cdc reader\n", "is missing"),
    ],
    ids=["failed", "skipped", "missing"],
)
def test_step_without_result_is_refused(log: str, match: str) -> None:
    """The reason names the step and quotes nothing of the log."""
    with pytest.raises(PlatformCheckError, match=match) as caught:
        step_block(log, "cdc read")

    assert "EUR" not in str(caught.value)


def test_update_must_change_one_row() -> None:
    assert update_result(LOCAL_LOG) == "UPDATE 1"
    with pytest.raises(PlatformCheckError, match="one row"):
        update_result(LOCAL_LOG.replace("UPDATE 1", "UPDATE 0"))


def _event(op: str = "u", employee: int = 2, unit: str = f"HR-{RUN_ID}") -> str:
    after = {"id": employee, "name": "Medewerker Twee", "unit": unit, "probe_run": None, "probe_seq": 0}
    payload = {"before": None, "after": after, "source": {"db": "hr", "host": ADDRESS}, "op": op}
    envelope = json.dumps({"schema": {"type": "struct"}, "payload": payload})
    return f"run {RUN_ID}, target local\nOK cdc read\n Container Running\nInstalled 9 packages\n{envelope}\nOK next\n"


def test_change_event_shows_three_fields() -> None:
    """The page shows the change and nothing else of the message."""
    assert [line.split(maxsplit=1) for line in change_event(_event(), RUN_ID).splitlines()] == [
        ["bewerking", "u (update)"],
        ["medewerker", "2"],
        ["afdeling", f"HR-{RUN_ID}"],
    ]


@pytest.mark.parametrize(
    "log",
    [_event(op="r"), _event(employee=1), _event(unit="HR-20270114080000"), "OK cdc read\ngeen bericht\n"],
    ids=["snapshot", "other-employee", "other-run", "no-event"],
)
def test_other_event_is_refused(log: str) -> None:
    """Both pages must show the same change."""
    with pytest.raises(PlatformCheckError):
        change_event(log, RUN_ID)


def test_rising_counter_passes() -> None:
    assert check_counter(118, 122) == "the counter went from 118 to 122"
    assert [line.split(maxsplit=2) for line in counter_lines(118, 122, 4.4).splitlines()] == [
        ["eerste", "meting", "118"],
        ["tweede", "meting", "122   4 seconden later"],
    ]


@pytest.mark.parametrize("second", [118, 3])
def test_flat_counter_is_refused(second: int) -> None:
    with pytest.raises(PlatformCheckError, match="does not go up"):
        check_counter(118, second)


def _resource(name: str, kind: str, version: str) -> str:
    return (
        f"\x1b[1m  # {kind}.{name}\x1b[0m will be updated in-place\n"
        f'\x1b[0m  \x1b[33m~\x1b[0m\x1b[0m resource "{kind}" "{name}" {{\n'
        '        id                      = "11111111-2222-3333-4444-555555555555"\n'
        "      \x1b[33m~\x1b[0m\x1b[0m nodes {\n          ~ port = 1 -> 2\n        }\n"
        f"      \x1b[33m~\x1b[0m\x1b[0m version                 = {version}\n"
        "        \x1b[90m# (19 unchanged attributes hidden)\x1b[0m\x1b[0m\n    }\n\n"
    )


KIND = "ovh_cloud_project_database"
CONNECT = _resource("connect", KIND, '"3.9" \x1b[33m->\x1b[0m\x1b[0m "4.0"')
KAFKA = _resource("kafka", KIND, '"4.2" \x1b[33m->\x1b[0m\x1b[0m "4.3"')


@pytest.mark.parametrize("log", [KAFKA, CONNECT + KAFKA, KAFKA + CONNECT], ids=["only", "after", "before"])
def test_version_change_is_of_kafka(log: str) -> None:
    """Other services in the same log have a version too."""
    assert version_change(log) == ("4.2", "4.3")


@pytest.mark.parametrize(
    "log",
    [
        "Apply complete! Resources: 0 added, 0 changed, 0 destroyed.",
        CONNECT,
        _resource("kafka", KIND, '"4.2"') + CONNECT,
        _resource("kafka", KIND, '"4.2" -> null'),
        _resource("kafka", KIND, 'null -> "4.3"'),
    ],
    ids=["no-change", "other-service", "same-version", "to-null", "from-null"],
)
def test_log_without_upgrade_is_refused(log: str) -> None:
    with pytest.raises(PlatformCheckError, match="no new version"):
        version_change(log)


BROKER_LOG = (
    "2027-01-15T08:00:01Z delete pod srdp-kafka-brokers-0\n"
    'pod "srdp-kafka-brokers-0" deleted from kafka-profile namespace\n'
    "2027-01-15T08:00:37Z pod srdp-kafka-brokers-0 Ready after 36 s\n"
    "2027-01-15T08:00:37Z Kafka srdp-kafka Ready\n"
)
BROKER_FAULT = Fault(
    pod="srdp-kafka-brokers-0",
    broker="0",
    seconds=36,
    started_at=START + timedelta(seconds=1),
    ready_at=START + timedelta(seconds=37),
)
NODE_LOG = (
    f"2027-01-15T08:10:01Z hard reboot of node pool-{ADDRESS} with broker pod srdp-kafka-brokers-1\n"
    "2027-01-15T08:10:44Z pod srdp-kafka-brokers-1 not Ready\n"
    "2027-01-15T08:11:16Z pod srdp-kafka-brokers-1 Ready after 75 s\n"
    "2027-01-15T08:11:16Z Kafka srdp-kafka Ready\n"
)


@pytest.mark.parametrize(
    ("log", "kind", "fault"),
    [
        (BROKER_LOG, "broker", BROKER_FAULT),
        (
            NODE_LOG,
            "node",
            Fault(
                pod="srdp-kafka-brokers-1",
                broker="1",
                seconds=75,
                started_at=START + timedelta(minutes=10, seconds=1),
                ready_at=START + timedelta(minutes=11, seconds=16),
            ),
        ),
    ],
    ids=["broker", "node"],
)
def test_fault_gives_broker_and_time(log: str, kind: str, fault: Fault) -> None:
    assert parse_fault(log, kind) == fault


@pytest.mark.parametrize(
    ("log", "kind"),
    [
        (NODE_LOG, "broker"),
        (BROKER_LOG, "node"),
        (BROKER_LOG.split("\n", 1)[0], "broker"),
        (BROKER_LOG.replace("brokers-0 Ready", "brokers-1 Ready"), "broker"),
    ],
    ids=["node-for-broker", "broker-for-node", "not-back", "other-pod"],
)
def test_other_fault_is_refused(log: str, kind: str) -> None:
    """The log must be of this kind of fault, and the same broker must be back."""
    with pytest.raises(PlatformCheckError, match=f"no complete {kind} fault") as caught:
        parse_fault(log, kind)

    assert ADDRESS not in str(caught.value)


def _outage(asked: float, answered: float, broker: str = "0") -> Outage:
    states = {number: number != broker for number in ("0", "1", "2")}
    return Outage(
        states=states, asked_at=START + timedelta(seconds=asked), answered_at=START + timedelta(seconds=answered)
    )


@pytest.mark.parametrize("moments", [(2, 3), (10, 11), (35, 37)], ids=["first", "middle", "last"])
def test_outage_during_the_fault_passes(moments: tuple[float, float]) -> None:
    check_outage(_outage(*moments), BROKER_FAULT)


@pytest.mark.parametrize(
    "outage",
    [_outage(-5, -4), _outage(-1, 5), _outage(1.9, 2.5), _outage(36, 37.5), _outage(60, 61), _outage(10, 11, "1")],
    ids=["before", "asked-before", "same-second", "answered-after", "after", "other-broker"],
)
def test_other_outage_is_refused(outage: Outage) -> None:
    """The log has whole seconds, so a moment in the first second can be from before the fault."""
    with pytest.raises(PlatformCheckError, match="broker 0"):
        check_outage(outage, BROKER_FAULT)


def _pod(number: int, ready: str | None = "True") -> dict[str, object]:
    conditions = [{"type": "PodScheduled", "status": "True"}]
    if ready is not None:
        conditions.append({"type": "Ready", "status": ready})
    return {
        "metadata": {"name": f"srdp-kafka-brokers-{number}"},
        "spec": {"nodeName": f"pool-{ADDRESS}"},
        "status": {"podIP": ADDRESS, "conditions": conditions},
    }


def _pods(*pods: dict[str, object]) -> str:
    return json.dumps({"items": pods})


def test_ready_brokers_make_a_table() -> None:
    """The table holds a number, the status and the version, and no node, address or pod name."""
    states = pod_states(_pods(_pod(2), _pod(0), _pod(1)))
    check_ready(states)

    assert broker_table(states, "4.2") == (
        "BROKER   STATUS   VERSION\n0        Ready    4.2\n1        Ready    4.2\n2        Ready    4.2"
    )


NEW_POD = {"metadata": {"name": "srdp-kafka-brokers-0"}, "status": {"phase": "Pending"}}


@pytest.mark.parametrize(
    "pods",
    [[_pod(0, "False")], [_pod(0, None)], [NEW_POD], []],
    ids=["not-ready", "no-condition", "just-made", "gone"],
)
def test_broker_that_is_down_keeps_its_row(pods: list[dict[str, object]]) -> None:
    """A pod that is being made again, or is gone for a moment, counts as not ready."""
    states = pod_states(_pods(*pods, _pod(1), _pod(2)))

    assert states == {"0": False, "1": True, "2": True}
    assert broker_table(states, "4.2").splitlines()[1].split() == ["0", "Not", "ready", "4.2"]
    with pytest.raises(PlatformCheckError, match="broker 0 is not ready"):
        check_ready(states)


@pytest.mark.parametrize("extra", [_pod(3), {"metadata": {"name": "other-0"}, "status": {}}], ids=["fourth", "other"])
def test_unknown_broker_pod_is_refused(extra: dict[str, object]) -> None:
    with pytest.raises(PlatformCheckError, match="other pods than the three brokers"):
        pod_states(_pods(_pod(0), _pod(1), _pod(2), extra))


def test_strimzi_version_comes_from_status() -> None:
    """The version that runs counts, and not the version that is asked for."""
    answer = {"spec": {"kafka": {"version": "4.3.1"}}, "status": {"kafkaVersion": "4.2.0"}}

    assert strimzi_version(json.dumps(answer)) == "4.2.0"


IDS = [f"{number}1111111-2222-3333-4444-555555555555" for number in range(3)]


def _node(status: str = "READY") -> str:
    return json.dumps({"id": IDS[0], "name": "node-1.example.test", "status": status, "region": "RBX"})


def test_managed_nodes_make_the_same_table() -> None:
    """The API gives one version for the service, and a status per node."""
    service = json.dumps({"id": IDS[0], "status": "READY", "version": "4.2", "nodeNumber": 3})
    states = node_states([_node()] * 3)
    check_ready(states)

    assert broker_table(states, service_version(service)) == (
        "BROKER   STATUS   VERSION\n1        Ready    4.2\n2        Ready    4.2\n3        Ready    4.2"
    )


@pytest.mark.parametrize(
    ("nodes", "match"),
    [
        ([_node(), _node()], "2 brokers"),
        ([_node()] * 4, "4 brokers"),
        ([_node(), _node("UPDATING"), _node()], "broker 2 is not ready"),
    ],
    ids=["two", "four", "updating"],
)
def test_other_cluster_than_three_is_refused(nodes: list[str], match: str) -> None:
    with pytest.raises(PlatformCheckError, match=match):
        check_ready(node_states(nodes))


def test_updating_service_has_no_version() -> None:
    """The API gives the new version before the upgrade is done."""
    with pytest.raises(PlatformCheckError, match="status UPDATING"):
        service_version(json.dumps({"status": "UPDATING", "version": "4.3"}))


def test_node_list_gives_ids() -> None:
    assert node_ids(json.dumps(IDS)) == IDS


@pytest.mark.parametrize("parse", [pod_states, strimzi_version, service_version, node_ids], ids=lambda f: f.__name__)
def test_unexpected_answer_is_not_quoted(parse: Callable[[str], object]) -> None:
    """The printed error holds nothing of the answer."""
    with pytest.raises(PlatformCheckError, match="unexpected answer") as caught:
        parse(json.dumps({"items": [{"address": ADDRESS}], "message": ADDRESS}))

    assert ADDRESS not in "".join(traceback.format_exception(caught.value))
