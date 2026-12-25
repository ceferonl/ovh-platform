# SPDX-License-Identifier: MPL-2.0
"""Tests for the UC3 stack control over Dagster GraphQL."""

import logging
from collections.abc import Mapping

import pytest

from srdp.orchestration.chain import CHAIN_JOB_NAME, CHAIN_SCHEDULE_NAME
from srdp.orchestration.check import CheckSettings, GraphQLResponse
from srdp.orchestration.control import run_command

Call = tuple[str, Mapping[str, object] | None]


def main(argv: list[str]) -> None:
    run_command(argv, CheckSettings(), "synthetic")


def _fake(monkeypatch: pytest.MonkeyPatch, responses: list[GraphQLResponse]) -> tuple[list[Call], list[float]]:
    calls: list[Call] = []
    sleeps: list[float] = []

    def post(_url: str, query: str, variables: Mapping[str, object] | None = None) -> GraphQLResponse:
        calls.append((query, variables))
        return responses[len(calls) - 1]

    monkeypatch.setattr("srdp.orchestration.control.post_graphql", post)
    monkeypatch.setattr("srdp.orchestration.control.time.sleep", sleeps.append)
    return calls, sleeps


def _run(status: str) -> GraphQLResponse:
    return {"data": {"runOrError": {"__typename": "Run", "runId": "run-1", "status": status}}}


LAUNCHED: GraphQLResponse = {"data": {"launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": "run-1"}}}}


def test_stack_refuses_unknown_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unknown command exits 2 before any request."""
    calls, _ = _fake(monkeypatch, [])
    for argv in (["bogus"], [], ["schedule"], ["schedule", "maybe"]):
        with pytest.raises(SystemExit) as exit_info:
            main(argv)
        assert exit_info.value.code == 2
    assert calls == []


def test_schedule_off_stops_by_state_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schedule off sends stopRunningSchedule with the id from scheduleOrError."""
    calls, _ = _fake(
        monkeypatch,
        [
            {"data": {"scheduleOrError": {"__typename": "Schedule", "scheduleState": {"id": "state-7"}}}},
            {"data": {"stopRunningSchedule": {"__typename": "ScheduleStateResult"}}},
        ],
    )
    main(["schedule", "off"])
    assert "stopRunningSchedule" in calls[1][0]
    assert calls[1][1] == {"id": "state-7"}
    assert calls[0][1] == {
        "selector": {
            "repositoryLocationName": "synthetic",
            "repositoryName": "__repository__",
            "scheduleName": CHAIN_SCHEDULE_NAME,
        }
    }


def test_schedule_on_resets_to_code_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schedule on sends resetSchedule with the schedule selector."""
    calls, _ = _fake(monkeypatch, [{"data": {"resetSchedule": {"__typename": "ScheduleStateResult"}}}])
    main(["schedule", "on"])
    assert "resetSchedule" in calls[0][0]
    assert calls[0][1] == {
        "selector": {
            "repositoryLocationName": "synthetic",
            "repositoryName": "__repository__",
            "scheduleName": CHAIN_SCHEDULE_NAME,
        }
    }


def test_schedule_unexpected_type_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """A result that is not ScheduleStateResult exits 1."""
    _fake(monkeypatch, [{"data": {"resetSchedule": {"__typename": "UnauthorizedError"}}}])
    with pytest.raises(SystemExit) as exit_info:
        main(["schedule", "on"])
    assert exit_info.value.code == 1


def test_chain_prints_run_id_on_success(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Chain writes run_id=<id> and returns when the run ends in SUCCESS."""
    calls, sleeps = _fake(monkeypatch, [LAUNCHED, _run("STARTED"), _run("SUCCESS")])
    main(["chain"])
    assert capsys.readouterr().out == "run_id=run-1\n"
    assert calls[0][1]["params"]["selector"]["jobName"] == CHAIN_JOB_NAME
    assert sleeps == [5]


def test_chain_logs_progress_at_info(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """Chain logs the launched run, each new status and the end status at INFO."""
    _fake(monkeypatch, [LAUNCHED, _run("STARTED"), _run("SUCCESS")])
    with caplog.at_level(logging.INFO, logger="srdp.orchestration.control"):
        main(["chain"])
    info = [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]
    assert info == ["Launched run run-1", "Run run-1 status STARTED", "Run run-1 status SUCCESS"]


def test_chain_exits_one_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chain exits 1 when the run ends in FAILURE."""
    _fake(monkeypatch, [LAUNCHED, _run("FAILURE")])
    with pytest.raises(SystemExit) as exit_info:
        main(["chain"])
    assert exit_info.value.code == 1


def test_chain_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chain exits 1 when the run never reaches an end status."""
    _fake_never_ending(monkeypatch)
    with pytest.raises(SystemExit) as exit_info:
        main(["chain"])
    assert exit_info.value.code == 1


def _fake_never_ending(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []

    def post(_url: str, query: str, _variables: Mapping[str, object] | None = None) -> GraphQLResponse:
        return LAUNCHED if "launchRun" in query else _run("STARTED")

    monkeypatch.setattr("srdp.orchestration.control.post_graphql", post)
    monkeypatch.setattr("srdp.orchestration.control.time.sleep", sleeps.append)


def test_chain_output_holds_no_secret(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """The output is the run id line and nothing else."""
    _fake(monkeypatch, [LAUNCHED, _run("SUCCESS")])
    main(["chain"])
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("run_id=run-1\n", "")
