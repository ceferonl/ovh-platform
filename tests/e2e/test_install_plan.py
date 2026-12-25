"""Offline tests for the scenes and value checks in `e2e/install_plan.py`."""

import json
import traceback
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import pytest
from install_plan import (
    INSTALL_SCENES,
    MAX_POD_NAME,
    MAX_POD_ROWS,
    apply_summary,
    check_answers,
    check_fresh_apply,
    cut_scene,
    install_title_page,
    node_table,
    pod_table,
    state_count,
)
from platform_plan import PlatformCheckError
from recipe_log import RecipeRun
from recording_plan import SEGMENT_TAIL_SECONDS, RecordingMeta
from subtitles import MAX_CUE_SECONDS, MAX_LINE_CHARS, MAX_LINES, cue_seconds, hold_seconds, wrap_cue

SCENES = {scene.key: scene for scene in INSTALL_SCENES}
FILMED = [cut_scene(scene, 3 * 3600) if scene.key == "apply" else scene for scene in INSTALL_SCENES]
ADDRESS = "10.0.0.1"
START = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)


def _node(ready: str = "True") -> dict[str, object]:
    return {
        "metadata": {"name": "nodepool-0a1b2c", "labels": {"host": ADDRESS}},
        "status": {
            "addresses": [{"type": "InternalIP", "address": ADDRESS}],
            "conditions": [{"type": "MemoryPressure", "status": "False"}, {"type": "Ready", "status": ready}],
            "nodeInfo": {"kubeletVersion": "v1.36.6"},
        },
    }


def _pod(owner: str, phase: str = "Running", ready: bool = True, kind: str = "ReplicaSet") -> dict[str, object]:  # noqa: FBT001, FBT002
    return {
        "metadata": {"name": f"{owner}-x2x4z", "ownerReferences": [{"kind": kind, "name": owner}]},
        "status": {"phase": phase, "podIP": ADDRESS, "containerStatuses": [{"ready": ready}]},
    }


NEEDED = [_pod("srdp-zitadel-7d9f8c6b5d"), _pod("srdp-dagster-webserver-6c5b4d7f9"), _pod("api-5f6d7c8b9")]


def _items(*items: dict[str, object]) -> str:
    return json.dumps({"items": items})


def test_scene_keys_are_unique() -> None:
    """A key names the segment files of its scene."""
    keys = [scene.key for scene in INSTALL_SCENES]

    assert keys == ["title", "state", "apply", "nodes", "pods", "login", "cut", "hub", "run", "answers", "closing"]


@pytest.mark.parametrize("scene", FILMED, ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene) -> None:
    assert scene.texts
    for text in scene.texts:
        assert len(wrap_cue(text).splitlines()) <= MAX_LINES
        assert all(len(line) <= MAX_LINE_CHARS for line in wrap_cue(text).splitlines())
        assert cue_seconds(text) <= MAX_CUE_SECONDS


def test_scenes_fit_in_150_seconds() -> None:
    """At most one segment per text, and each segment has a tail."""
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS * len(scene.texts) for scene in FILMED)

    assert total <= 150


def test_cut_names_the_real_duration() -> None:
    assert cut_scene(SCENES["apply"], 410).texts == (
        *SCENES["apply"].texts,
        "Hier is ongeveer 7 minuten geknipt.",
    )


def test_title_page_states_the_origin() -> None:
    page = install_title_page(
        RecordingMeta(environment="OVHcloud, regio GRA11", commit="abc1234", recorded_on=date(2027, 1, 14))
    )

    for text in ("installatie", "OVHcloud, regio GRA11", "abc1234", "14 januari 2027", "Synthetische data"):
        assert text in page


@pytest.mark.parametrize("listing", ["", "\n"])
def test_empty_state_counts_zero(listing: str) -> None:
    assert state_count(listing) == "0"


def test_listed_resource_is_refused() -> None:
    """The message gives the number of lines and no address of a resource."""
    with pytest.raises(PlatformCheckError, match="2 lines") as caught:
        state_count("ovh_cloud_project_kube.srdp\nrandom_id.suffix\n")

    assert "srdp" not in str(caught.value)


def test_apply_summary_is_one_clean_line() -> None:
    """Only the summary shows, without color codes and without the outputs that follow it."""
    # The outputs of deploy/opentofu/ovhcloud/outputs.tf follow the summary.
    log = (
        "ovh_cloud_project_kube.srdp: Creation complete after 5m1s [id=geheim]\n"
        "\x1b[0m\x1b[1m\x1b[32m\nApply complete! Resources: 12 added, 0 changed, 0 destroyed.\x1b[0m\n"
        '\x1b[0m\x1b[1m\x1b[32m\nOutputs:\n\n\x1b[0mducklake_bucket = "geheim"\n'
        'ducklake_reader_access_key_id = <sensitive>\nkubeconfig = <sensitive>\ns3_host = "s3.example.test"\n'
    )

    assert apply_summary(log) == "Apply complete! Resources: 12 added, 0 changed, 0 destroyed."


@pytest.mark.parametrize(
    "log", ["Error: quota", "Apply complete! Resources: 0 added, 0 changed, 0 destroyed."], ids=["none", "nothing"]
)
def test_apply_without_new_resources_fails(log: str) -> None:
    with pytest.raises(PlatformCheckError, match="new resources"):
        apply_summary(log)


def test_no_addresses_in_node_table() -> None:
    """The table holds only a number, the status and the version of each node."""
    assert node_table(_items(_node(), _node())) == (
        "NODE   STATUS   VERSION\n1      Ready    v1.36.6\n2      Ready    v1.36.6"
    )


@pytest.mark.parametrize(
    ("answer", "match"),
    [(_items(), "no nodes"), (_items(_node(), _node("Unknown")), "node 2 is not ready"), ("{}", "unexpected answer")],
    ids=["none", "not-ready", "shape"],
)
def test_unready_cluster_is_refused(answer: str, match: str) -> None:
    with pytest.raises(PlatformCheckError, match=match):
        node_table(answer)


@pytest.mark.parametrize(("seconds", "fresh"), [(-1, False), (0, True), (600, True)])
def test_apply_must_follow_the_start(seconds: int, fresh: bool) -> None:  # noqa: FBT001
    """An apply from before the recording belongs to another installation."""
    started = START + timedelta(seconds=seconds)
    run = RecipeRun(log="", started_at=started, ended_at=started + timedelta(seconds=410))

    if fresh:
        check_fresh_apply(run, START)
    else:
        with pytest.raises(PlatformCheckError, match="prod-apply started before this recording"):
            check_fresh_apply(run, START)


@pytest.mark.parametrize("table", [node_table, pod_table])
def test_kubectl_answer_stays_out_of_error(table: Callable[[str], str]) -> None:
    """The printed error does not quote the answer of kubectl."""
    with pytest.raises(PlatformCheckError) as caught:
        table(json.dumps({"items": [{"metadata": ADDRESS}]}))

    assert ADDRESS not in "".join(traceback.format_exception(caught.value))


def test_pod_table_starts_with_the_named_parts() -> None:
    """The parts that the subtitle names come first, then the running pods, then the finished jobs."""
    job = _pod("srdp-setup", phase="Succeeded", ready=False, kind="Job")

    lines = pod_table(_items(job, _pod("hub-5d8c7b6f4"), *NEEDED)).splitlines()

    assert [line.split() for line in lines] == [
        ["NAME", "READY", "STATUS"],
        ["api-5f6d7c8b9-x2x4z", "1/1", "Running"],
        ["srdp-dagster-webserver-6c5b4d7f9-x2x4z", "1/1", "Running"],
        ["srdp-zitadel-7d9f8c6b5d-x2x4z", "1/1", "Running"],
        ["hub-5d8c7b6f4-x2x4z", "1/1", "Running"],
        ["srdp-setup-x2x4z", "0/1", "Succeeded"],
        [],
        ["5", "van", "de", "5", "pods", "in", "beeld"],
    ]


def test_pods_that_do_not_run_are_shown() -> None:
    """Pods without success come right after the named parts, and the last line counts them."""
    healthy = [_pod(f"a{n}-5f6d7c8b9") for n in range(8)]
    waiting = _pod("marimo-5f6d7c8b9", phase="Pending", ready=False)
    failed = _pod("srdp-setup", phase="Failed", ready=False, kind="Job")
    crashing = _pod("streamlit-5f6d7c8b9", ready=False)

    lines = pod_table(_items(*healthy, waiting, failed, crashing, *NEEDED)).splitlines()

    assert sorted(line.split() for line in lines[4:7]) == [
        ["marimo-5f6d7c8b9-x2x4z", "0/1", "Pending"],
        ["srdp-setup-x2x4z", "0/1", "Failed"],
        ["streamlit-5f6d7c8b9-x2x4z", "0/1", "Running"],
    ]
    assert lines[7].split() == ["a0-5f6d7c8b9-x2x4z", "1/1", "Running"]
    assert lines[-1] == "10 van de 14 pods in beeld, niet gereed: 3"


def test_many_pods_fit_on_one_page() -> None:
    """A long list and long names are cut, and the last line gives the total."""
    others = [_pod(f"srdp-dagster-user-deployments-cbs-example-with-a-long-name-{n}-abc") for n in range(20)]

    lines = pod_table(_items(*others, *NEEDED)).splitlines()

    assert len(lines) == MAX_POD_ROWS + 3
    assert lines[-1] == f"{MAX_POD_ROWS} van de 23 pods in beeld"
    assert max(len(line.split()[0]) for line in lines[1:-2]) == MAX_POD_NAME


@pytest.mark.parametrize(
    "pods",
    [
        NEEDED[1:],
        [_pod("srdp-zitadel-7d9f8c6b5d", ready=False), *NEEDED[1:]],
        [_pod("srdp-zitadel-7d9f8c6b5d", phase="Pending"), *NEEDED[1:]],
        [_pod("srdp-zitadel-login-7d9f8c6b5d"), *NEEDED[1:]],
        [_pod("srdp-zitadel-setup", kind="Job"), *NEEDED[1:]],
    ],
    ids=["missing", "not-ready", "pending", "other-part", "job"],
)
def test_named_part_must_run(pods: list[dict[str, object]]) -> None:
    """A part that the subtitle names must have a pod that is ready."""
    with pytest.raises(PlatformCheckError, match="srdp-zitadel has no ready pod"):
        pod_table(_items(*pods))


def test_answers_pass_with_three_codes() -> None:
    assert check_answers("no-token=401 no-role=403 with-role=200\n") == "no-token=401 no-role=403 with-role=200"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no-token=200 no-role=403 with-role=200",
        "no-token=401 no-role=401 with-role=200",
        "no-token=401 no-role=403 with-role=403",
        "no-token=401 no-role=403",
        "no-token=401 no-role=403 with-role=200\ndomain 10.0.0.1",
    ],
)
def test_answers_need_three_codes(text: str) -> None:
    """Every other answer is refused without a quote of its text."""
    with pytest.raises(PlatformCheckError, match="401, 403 and 200") as caught:
        check_answers(text)

    assert ADDRESS not in str(caught.value)
