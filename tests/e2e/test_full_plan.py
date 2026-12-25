"""Offline tests for the scenes, texts and value checks in `e2e/full_plan.py`."""

import json
from pathlib import Path

import polars as pl
import pytest
from full_plan import (
    FULL_SCENES,
    PANELS,
    check_any_delivery,
    check_cdc,
    check_dead_letter,
    check_delivery,
    check_panel,
    dead_letter_lines,
    delivery_lines,
    file_lines,
    replay_lines,
    with_seconds,
)
from recording_plan import SEGMENT_TAIL_SECONDS, RecordingCheckError
from secret_guard import private_findings
from subtitles import cue_seconds, hold_seconds, wrap_cue

DASHBOARD = Path(__file__).parents[2] / "config/grafana/dashboards/api-gateway.json"
RUN_ID = "11111111-2222-3333-4444-555555555555"
OLD_RUN_ID = "99999999-2222-3333-4444-555555555555"
FILE = f"hr-medewerkers-{RUN_ID}.csv"
LONGEST_WAIT = 999
MAX_FULL_SECONDS = 330
CSV = (
    "person_id,employee_number,given_name,surname_prefix,surname,display_name,fte\n"
    "aaaaaaaa-0000-0000-0000-000000000001,100017,Test,,Een,Test Een,1.4\n"
    "aaaaaaaa-0000-0000-0000-000000000002,100042,Test,,Twee,Test Twee,1.0\n"
)
REPLAY = (
    f"INFO uc3-deliver - already delivered ce_id={OLD_RUN_ID}:gold/hr_employee\n"
    f"INFO uc3-deliver - wrote {FILE} with 1 rows\n"
    f"INFO uc3-report - reported {FILE} ce_id={RUN_ID}:gold/hr_employee\n"
    "uc3-replay: the replay ended with exit code 0.\n"
)


def _message(run_id: str = RUN_ID, attempts: int = 5) -> str:
    """Make one line of `just uc3-dlt`."""
    headers = [
        f"uc3_attempts:{attempts}",
        "ce_type:srdp.asset.materialized",
        "uc3_failed_at:2027-01-14T12:01:12Z",
        "uc3_error:com.jcraft.jsch.JSchException",
        "ce_source:/srdp/hr",
        "ce_time:2027-01-14T12:00:00Z",
        f"ce_id:{run_id}:gold/hr_employee",
    ]
    return "|#|".join(headers) + "\n"


def _samples(*values: str) -> str:
    """Make the JSON of one series as `promtool query range` prints it."""
    return json.dumps([{"metric": {}, "values": [[15 * number, value] for number, value in enumerate(values)]}])


def test_scenes_follow_the_demo_script() -> None:
    keys = [scene.key for scene in FULL_SCENES]

    assert keys == [
        "title", "DP-1", "DP-2", "DP-3", "DP-4", "GW-3", "SB-1", "SB-3", "SB-4", "ML-1", "ML-2", "closing",
    ]  # fmt: skip


@pytest.mark.parametrize("scene", FULL_SCENES, ids=lambda scene: scene.key)
def test_texts_fit_the_reading_limits(scene) -> None:
    """Each text fits its lines and lasts at most 7 s, also with a wait of three digits."""
    assert scene.texts
    for text in with_seconds(scene, LONGEST_WAIT).texts:
        wrap_cue(text)
        cue_seconds(text)
        assert private_findings(text, "text") == []


def test_scenes_fit_in_the_maximum() -> None:
    """At most one segment per text, and each segment has a tail."""
    filled = [with_seconds(scene, LONGEST_WAIT) for scene in FULL_SCENES]
    total = sum(hold_seconds(scene.texts) + SEGMENT_TAIL_SECONDS * len(scene.texts) for scene in filled)

    assert total <= MAX_FULL_SECONDS


def _texts(key: str) -> str:
    """Join the texts of a scene, filled with a wait of 71.9 s."""
    scene = next(scene for scene in FULL_SCENES if scene.key == key)
    return " ".join(with_seconds(scene, 71.9).texts)


def test_cut_waits_name_their_length() -> None:
    """The run scene names the real seconds and the cut."""
    texts = _texts("DP-3")

    assert "71 seconden" in texts
    assert "geknipt" in texts


def test_dead_letter_wait_has_no_length() -> None:
    """The dead letter scene names the cut and no duration."""
    texts = _texts("SB-3")

    assert "geknipt" in texts
    assert not [character for character in texts if character.isdigit()]


def test_dead_letter_of_the_run_passes() -> None:
    assert RUN_ID in check_dead_letter(_message(OLD_RUN_ID) + _message(), RUN_ID)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("", "no dead letter"),
        (_message(OLD_RUN_ID), "no dead letter"),
        (_message().replace("gold/hr_employee", "gold/hr_contract"), "no dead letter"),
        (_message(attempts=1), "attempts"),
    ],
    ids=["empty", "older-run", "other-table", "one-attempt"],
)
def test_other_dead_letter_is_refused(text: str, match: str) -> None:
    with pytest.raises(RecordingCheckError, match=match):
        check_dead_letter(text, RUN_ID)


def test_dead_letter_shows_four_headers() -> None:
    """The screen gets the headers of this run only, without the class of the error."""
    assert dead_letter_lines(_message(OLD_RUN_ID) + _message(), RUN_ID).splitlines() == [
        "uc3_attempts:5",
        "uc3_failed_at:2027-01-14T12:01:12Z",
        "ce_time:2027-01-14T12:00:00Z",
        f"ce_id:{RUN_ID}:gold/hr_employee",
    ]


def test_delivery_of_the_change_passes() -> None:
    check = check_delivery(CSV, RUN_ID)

    assert FILE in check
    assert "100042" in check


@pytest.mark.parametrize(
    "text",
    ["", CSV.replace("100042", "100043"), CSV.replace("Twee,1.0", "Twee,0.6"), CSV.replace(",fte", ",uren")],
    ids=["empty", "no-row", "old-fte", "no-column"],
)
def test_other_delivery_is_refused(text: str) -> None:
    with pytest.raises(RecordingCheckError, match="100042"):
        check_delivery(text, RUN_ID)


def test_delivery_shows_one_employee() -> None:
    """The screen gets the header and the row of 100042, without the other employees."""
    assert delivery_lines(CSV) == "employee_number,display_name,fte\n100042,Test Twee,1.0"


def test_replay_shows_this_run() -> None:
    """The screen gets the lines of this run and the exit code."""
    assert replay_lines(REPLAY, RUN_ID).splitlines() == REPLAY.splitlines()[1:]


def test_replay_without_delivery_is_refused() -> None:
    with pytest.raises(RecordingCheckError, match="wrote"):
        replay_lines("uc3-replay: the replay ended with exit code 0.\n", RUN_ID)


def test_files_show_this_run() -> None:
    listing = f"hr-medewerkers-{OLD_RUN_ID}.csv\n{FILE}\n{FILE}.done\n"

    assert file_lines(listing, RUN_ID) == f"{FILE}\n{FILE}.done"


@pytest.mark.parametrize("listing", ["", f"{FILE}\n", f"{FILE}.done\n"], ids=["none", "no-done", "no-csv"])
def test_incomplete_files_are_refused(listing: str) -> None:
    with pytest.raises(RecordingCheckError, match="done"):
        file_lines(listing, RUN_ID)


def test_any_new_delivery_passes() -> None:
    """One complete file of one of the runs is enough."""
    listing = f"{FILE}\n{FILE}.done\n"

    assert check_any_delivery(listing, {OLD_RUN_ID, RUN_ID}) == RUN_ID
    with pytest.raises(RecordingCheckError):
        check_any_delivery(listing, {OLD_RUN_ID})


def _q7(ops: list[str], fte: list[float]) -> pl.DataFrame:
    return pl.DataFrame({"_cdc_op": ops, "contract_id": ["100042-1"] * len(ops), "fte": fte})


def test_newest_event_is_the_update() -> None:
    assert "u" in check_cdc(_q7(["u", "c"], [1.0, 0.6]))


@pytest.mark.parametrize(
    ("ops", "fte"),
    [(["c", "u"], [0.6, 1.0]), (["u", "u"], [1.0, 0.6]), (["u", "c"], [0.6, 0.6]), (["u"], [1.0])],
    ids=["order", "no-create", "old-fte", "one-row"],
)
def test_other_events_are_refused(ops: list[str], fte: list[float]) -> None:
    with pytest.raises(RecordingCheckError, match="Q7"):
        check_cdc(_q7(ops, fte))


def test_panels_are_on_the_dashboard() -> None:
    """The number and title of each filmed panel are the ones of the provisioned dashboard."""
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    titles = {panel["id"]: panel["title"] for panel in dashboard["panels"]}

    assert [panel.title for panel in PANELS] == ["UC3 deliveries", "UC3 dead letters"]
    assert all(titles[panel.number] == panel.title for panel in PANELS)


def test_filmed_legends_hide_the_client_id() -> None:
    """The id of the UC3 service account is `uc3-camel`, so a legend with that name stops the recording."""
    dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    filmed = {panel.number for panel in PANELS}
    legends = [
        target["legendFormat"] for panel in dashboard["panels"] if panel["id"] in filmed for target in panel["targets"]
    ]

    assert len(legends) == len(PANELS)
    assert not [legend for legend in legends if "uc3-camel" in legend]


@pytest.mark.parametrize("peak", ["1", "1.05"])
def test_panel_with_one_failure_passes(peak: str) -> None:
    """The line starts at 0, rises to one failure and may fall again."""
    assert "UC3 dead letters" in check_panel(_samples("0", peak, "0"), "UC3 dead letters")


@pytest.mark.parametrize(
    "answer",
    ["[]", _samples("0", "0"), _samples("1", "1"), _samples("0", "2")],
    ids=["no-data", "flat", "older-failure", "two-failures"],
)
def test_other_panel_is_refused(answer: str) -> None:
    with pytest.raises(RecordingCheckError, match="UC3 dead letters"):
        check_panel(answer, "UC3 dead letters")
