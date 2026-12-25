"""Offline tests for the scenes and checks in `e2e/integration_plan.py`."""

import json

import pytest
from install_plan import cut_scene
from integration_plan import (
    INTEGRATION_SCENES,
    Delivery,
    delivery_table,
    event_table,
    git_revision,
    parse_delivery,
    parse_event,
    release_table,
    workload_table,
)
from platform_plan import PlatformCheckError, PlatformScene
from recording_plan import RECORDING_LIMIT_SECONDS, SEGMENT_TAIL_SECONDS
from subtitles import MAX_CUE_SECONDS, MAX_LINE_CHARS, MAX_LINES, cue_seconds, hold_seconds, wrap_cue

COMMIT = "0123456789abcdef0123456789abcdef01234567"
LONGEST_WAIT_SECONDS = 1500
FILMED = [
    cut_scene(scene, LONGEST_WAIT_SECONDS) if scene.key in {"uc3", "soap"} else scene for scene in INTEGRATION_SCENES
]


def _conditions(status: str) -> dict[str, list[dict[str, str]]]:
    return {"conditions": [{"type": "Ready", "status": status}]}


def _releases(**ready: str) -> str:
    items = [
        {"metadata": {"name": name}, "status": {**_conditions(status), "history": [{"chartVersion": "1.2.3"}]}}
        for name, status in ready.items()
    ]
    return json.dumps({"items": items})


def _workloads(**changes: int) -> str:
    ready = {"kafka-connect": 1, "uc3": 1, "camel-soap": 1, "gravitee-apim-gateway": 1, **changes}
    items = [{"metadata": {"name": name}, "status": {"readyReplicas": count}} for name, count in ready.items()]
    return json.dumps({"items": items})


@pytest.mark.parametrize("scene", FILMED, ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene: PlatformScene) -> None:
    assert scene.texts
    for text in scene.texts:
        lines = wrap_cue(text).splitlines()
        assert len(lines) <= MAX_LINES
        assert all(len(line) <= MAX_LINE_CHARS for line in lines)
        assert cue_seconds(text) <= MAX_CUE_SECONDS


def test_scenes_fit_in_the_video() -> None:
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS for scene in FILMED)

    assert total <= RECORDING_LIMIT_SECONDS


def test_revision_shows_branch_and_commit() -> None:
    status = {**_conditions("True"), "lastAppliedRevision": f"main@sha1:{COMMIT}"}

    assert git_revision(json.dumps({"status": status})) == "main 0123456"


@pytest.mark.parametrize(("ready", "revision"), [("False", f"main@sha1:{COMMIT}"), ("True", "latest")])
def test_unapplied_commit_is_refused(ready: str, revision: str) -> None:
    """The subtitle says that Flux installs from git."""
    status = {**_conditions(ready), "lastAppliedRevision": revision}

    with pytest.raises(PlatformCheckError, match="commit of git"):
        git_revision(json.dumps({"status": status}))


def test_releases_show_version_and_commit() -> None:
    table = release_table(_releases(gravitee="True", integration="True"), "main 0123456")

    assert [line.split() for line in table.splitlines()] == [
        ["ONDERDEEL", "STATUS", "VERSIE", "GIT"],
        ["gravitee", "Ready", "1.2.3", "main", "0123456"],
        ["integration", "Ready", "1.2.3", "main", "0123456"],
    ]


@pytest.mark.parametrize("answer", [_releases(gravitee="True"), _releases(gravitee="True", integration="False")])
def test_missing_release_is_refused(answer: str) -> None:
    """A release that is absent or not ready stops the recording."""
    with pytest.raises(PlatformCheckError, match="integration is not ready"):
        release_table(answer, "main 0123456")


def test_workloads_show_ready_pods() -> None:
    assert [line.split() for line in workload_table(_workloads(uc3=2)).splitlines()][2] == ["uc3", "2"]


def test_workload_without_a_pod_is_refused() -> None:
    """While Kafka is off, the programs have 0 replicas."""
    with pytest.raises(PlatformCheckError, match="kafka-connect has no ready pod"):
        workload_table(_workloads(**{"kafka-connect": 0}))


def test_delivery_is_read() -> None:
    delivery = parse_delivery("pod is ready\nUC3 delivered hr-1.csv with 12 lines\n")

    assert delivery == Delivery(file="hr-1.csv", lines=12)
    assert [line.split() for line in delivery_table(delivery).splitlines()][1] == ["regels", "12"]


@pytest.mark.parametrize("log", ["", "UC3 delivered hr-1.csv with 1 lines\n"], ids=["no file", "only a header"])
def test_empty_delivery_is_refused(log: str) -> None:
    with pytest.raises(PlatformCheckError, match="no CSV file"):
        parse_delivery(log)


def _event(received: int, sent: int) -> str:
    return f"new message on srdp.hr.contract.changed with timestamp {received} ms, the send started at {sent} ms\n"


def test_event_shows_both_moments() -> None:
    table = event_table(parse_event(_event(1_800_000_007_500, 1_800_000_000_000)))

    assert "08:00:00 UTC" in table.splitlines()[0]
    assert "08:00:07 UTC" in table.splitlines()[1]


@pytest.mark.parametrize("log", ["", _event(1_800_000_000_000, 1_800_000_007_500)], ids=["none", "older"])
def test_missing_event_is_refused(log: str) -> None:
    with pytest.raises(PlatformCheckError, match="no new message"):
        parse_event(log)
