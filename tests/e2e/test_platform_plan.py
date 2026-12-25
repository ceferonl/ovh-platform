"""Offline tests for the scenes and value checks in `e2e/platform_plan.py`."""

import traceback
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from platform_plan import (
    PLATFORM_JOB,
    PLATFORM_LOCATION,
    PLATFORM_SCENES,
    PlatformCheckError,
    chart_version,
    check_latest_run,
    employee_lines,
    latest_run_query,
    platform_closing_page,
    platform_title_page,
)
from recording_plan import SEGMENT_TAIL_SECONDS, RecordingMeta
from subtitles import MAX_CUE_SECONDS, MAX_LINE_CHARS, MAX_LINES, cue_seconds, hold_seconds, wrap_cue

from srdp.orchestration.chain import CHAIN_JOB_NAME

NOW = datetime(2027, 1, 14, 12, 0, tzinfo=UTC)
RUN_ID = "11111111-2222-3333-4444-555555555555"
JOB_OF_OLDER_CHARTS = {"0.1.0-rc.7": "hr_chain_job"}


def _runs(*ended):
    results = [{"runId": RUN_ID, "endTime": moment.timestamp()} for moment in ended]
    return {"data": {"runsOrError": {"results": results}}}


def _person(number):
    return {
        "primaryCode": {"code": f"10000{number}"},
        "displayName": f"Persoon {number}",
        "ext": {"x-ceda-hr": {"fte": 0.8}},
    }


def test_scenes_follow_the_story():
    keys = [scene.key for scene in PLATFORM_SCENES]

    assert keys == ["title", "login", "cut", "hub", "run", "api", "blocked", "mesh", "closing"]


@pytest.mark.parametrize("scene", PLATFORM_SCENES, ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene):
    assert scene.texts
    for text in scene.texts:
        assert len(wrap_cue(text).splitlines()) <= MAX_LINES
        assert all(len(line) <= MAX_LINE_CHARS for line in wrap_cue(text).splitlines())
        assert cue_seconds(text) <= MAX_CUE_SECONDS


def test_scenes_fit_in_150_seconds():
    """At most one segment per text, and each segment has a tail."""
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS * len(scene.texts) for scene in PLATFORM_SCENES)

    assert total <= 150


@pytest.mark.parametrize("key", ["run", "api"])
def test_chain_scenes_name_dev(key):
    texts = next(scene.texts for scene in PLATFORM_SCENES if scene.key == key)

    assert "HR-keten op dev" in " ".join(texts)


def test_title_page_states_the_origin():
    meta = RecordingMeta(environment="OVHcloud <dev>", commit="abc1234", recorded_on=date(2027, 1, 14))

    page = platform_title_page(meta)

    assert "OVHcloud &lt;dev&gt;" in page
    assert "abc1234" in page
    assert "14 januari 2027" in page
    assert "Synthetische data" in page


def test_latest_run_is_accepted():
    assert check_latest_run(_runs(NOW - timedelta(minutes=9)), NOW) == RUN_ID


@pytest.mark.parametrize(
    ("answer", "match"),
    [
        (_runs(), "no successful run"),
        (_runs(NOW - timedelta(minutes=31)), "31 minutes"),
        ({"errors": [{"message": "kapot"}]}, "unexpected answer"),
    ],
    ids=["none", "old", "error"],
)
def test_missing_run_is_refused(answer, match):
    with pytest.raises(PlatformCheckError, match=match):
        check_latest_run(answer, NOW)


def _newest(status, ended):
    run = {"runId": RUN_ID, "status": status, "endTime": ended and ended.timestamp()}
    return {"data": {"runsOrError": {"results": [run]}}}


def test_newest_run_of_another_job_is_accepted():
    """The query names the job and asks for every status, and the check takes the run."""
    assert 'pipelineName: "chain_job"}' in latest_run_query("chain_job")
    assert check_latest_run(_newest("SUCCESS", NOW), NOW, "chain_job") == RUN_ID


@pytest.mark.parametrize(("status", "ended"), [("FAILURE", NOW), ("STARTED", None)])
def test_newest_run_must_have_success(status, ended):
    with pytest.raises(PlatformCheckError, match=f"newest run of chain_job has status {status}"):
        check_latest_run(_newest(status, ended), NOW, "chain_job")


def test_dagster_answer_stays_out_of_error():
    """The printed error does not quote the answer of Dagster."""
    answer = {"data": {"runsOrError": {"message": "geheim"}}}

    with pytest.raises(PlatformCheckError) as caught:
        check_latest_run(answer, NOW)

    assert "geheim" not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("word", ["beheer", "beheren"])
def test_mesh_claims_are_about_dagster(word):
    """Only the operator address of Dagster is behind the mesh."""
    texts = [text for scene in PLATFORM_SCENES for text in scene.texts if word in text.split()]

    assert all("Dagster" in text for text in [*texts, platform_closing_page()])


def test_title_explains_dev():
    assert any("ontwikkelomgeving, kort dev" in text for text in PLATFORM_SCENES[0].texts)


def test_employees_show_one_per_line():
    assert employee_lines([_person(1), _person(2)]) == (
        '{"medewerker": "100001", "naam": "Persoon 1", "fte": 0.8}\n'
        '{"medewerker": "100002", "naam": "Persoon 2", "fte": 0.8}'
    )


def test_at_most_five_employees_show():
    assert len(employee_lines([_person(number) for number in range(1, 8)]).splitlines()) == 5


def test_answer_without_employees_fails():
    with pytest.raises(PlatformCheckError, match="no employee"):
        employee_lines([])


def test_chart_version_comes_from_the_pin():
    manifest = (
        "kind: HelmChart\nspec:\n  version: 1.2.3-rc.4\n---\nkind: HelmRelease\nspec:\n  values:\n    version: 9.9.9\n"
    )

    assert chart_version(manifest) == "1.2.3-rc.4"


def test_manifest_without_pin_is_refused():
    with pytest.raises(PlatformCheckError, match="HelmChart"):
        chart_version("kind: HelmRelease\nspec:\n  values: {}\n")


def test_location_is_in_chart_layer() -> None:
    """The recording opens a code location that the HR values layer of the chart deploys."""
    layer = Path(__file__).parents[2] / "deploy" / "kubernetes" / "srdp-chart" / "values-hr.yaml"
    deployments = yaml.safe_load(layer.read_text(encoding="utf-8"))["dagster"]["dagster-user-deployments"]

    assert PLATFORM_LOCATION in [item["name"] for item in deployments["deployments"]]


def test_job_is_in_the_pinned_chart() -> None:
    """The recording queries the job that the chart version of dev defines."""
    leaf = Path(__file__).parents[2] / "deploy/gitops/clusters/ovhcloud/dev/apps/srdp-values.yaml"
    version = chart_version(leaf.read_text(encoding="utf-8"))

    assert JOB_OF_OLDER_CHARTS.get(version, CHAIN_JOB_NAME) == PLATFORM_JOB
