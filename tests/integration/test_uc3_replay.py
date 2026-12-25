# SPDX-License-Identifier: MPL-2.0
"""Stack tests for the UC3 retry, dead-letter topic and replay (#98, AC2 and AC3).

The stack tests run only with SRDP_INTEGRATION_UC3=1 and the docker and just CLIs.
They touch the stack only through recipes of the Justfile.
SRDP_UC3_RUNNER=beelink runs every recipe through ``just beelink-run``.
The parser test runs offline.
"""

import csv
import io
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RECIPE_TIMEOUT_S = 1200
POLL_S = 5
FIRST_DELIVERY_TIMEOUT_S = 180
DEAD_LETTER_TIMEOUT_S = 240
MATERIALIZATION_TIMEOUT_S = 90
QUIET_WAIT_S = 60
HALT_EXIT_CODE = 137
STDERR_TAIL_CHARS = 400
EMPLOYEE_ID = "100042"
MUTATED_FTE = "1.0"
GOLD_SUBJECT = "gold/hr_employee"
HEADER_SEPARATOR = "|#|"
CE_ID_HEADER = "ce_id:"
FILE_NAME = re.compile(r"^hr-medewerkers-[0-9a-f-]+\.csv(\.done)?$")
RUN_ID_LINE = re.compile(r"^run_id=(\S+)$", re.MULTILINE)
COUNT_LINE = re.compile(r"^(\d+)$", re.MULTILINE)

# The recipes of the stack tests use the containers of the running stack.
pytestmark = pytest.mark.host_tools("docker")
stack_only = pytest.mark.skipif(
    os.environ.get("SRDP_INTEGRATION_UC3") != "1" or shutil.which("docker") is None or shutil.which("just") is None,
    reason="set SRDP_INTEGRATION_UC3=1 and install docker and just, see docs/demo/uc3.md",
)


def recipe(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a recipe from the repo root, through ``beelink-run`` on the Beelink.

    Args:
        *args: The recipe name and its arguments.
        check: Fail the test when the recipe exits with a code other than 0.

    Returns:
        The finished process with its text output.
    """
    runner = ["just", "beelink-run"] if os.environ.get("SRDP_UC3_RUNNER") == "beelink" else ["just"]
    result = subprocess.run(  # noqa: S603
        [*runner, *args], capture_output=True, text=True, timeout=RECIPE_TIMEOUT_S, check=False, cwd=REPO_ROOT
    )
    if check and result.returncode != 0:
        pytest.fail(f"{' '.join(args)} exited {result.returncode}: {result.stderr.strip()[-STDERR_TAIL_CHARS:]}")
    return result


def parse_dlt_ce_ids(text: str) -> list[str]:
    """Read the ``ce_id`` header of each record in the output of ``uc3-dlt``.

    Args:
        text: Stdout of the recipe, one record per line with ``|#|`` between the headers.

    Returns:
        The ``ce_id`` values, in the order of the topic.
    """
    return [
        header.removeprefix(CE_ID_HEADER).strip()
        for line in text.splitlines()
        for header in line.strip().split(HEADER_SEPARATOR)
        if header.startswith(CE_ID_HEADER)
    ]


def fte_of(csv_text: str, employee_number: str) -> str:
    """Return the fte of one employee in a delivered CSV file.

    Raises:
        AssertionError: The file has no row for the employee.
    """
    rows = [row for row in csv.DictReader(io.StringIO(csv_text)) if row["employee_number"] == employee_number]
    assert len(rows) == 1, f"expected one row for {employee_number}, found {len(rows)}"
    return rows[0]["fte"]


def files() -> list[str]:
    """List the CSV and done files on the receiver."""
    return [line for line in recipe("uc3-files").stdout.splitlines() if FILE_NAME.match(line)]


def file_text(name: str) -> str:
    """Read one file from the receiver."""
    return recipe("uc3-files", name).stdout


def dlt_ce_ids() -> list[str]:
    """Read the ``ce_id`` of every record on the dead-letter topic."""
    return parse_dlt_ce_ids(recipe("uc3-dlt").stdout)


def deliveries(ce_id: str) -> int:
    """Count the delivery materializations in Dagster for one ``ce_id``."""
    found = COUNT_LINE.findall(recipe("check-uc3", "deliveries", ce_id).stdout)
    assert found, "check-uc3 deliveries printed no count"
    return int(found[-1])


def run_chain() -> str:
    """Run the chain job once and return its run id."""
    found = RUN_ID_LINE.findall(recipe("uc3-chain").stdout)
    assert found, "uc3-chain printed no run_id"
    return found[-1]


def wait_for(predicate: Callable[[], bool], timeout: float, what: str) -> None:
    """Poll a predicate every five seconds until it holds.

    Raises:
        pytest.fail.Exception: The predicate does not hold within the timeout.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(POLL_S)
    pytest.fail(f"no {what} within {timeout:.0f} s")


def delivered_name(run_id: str) -> str:
    """Build the file name of the delivery of one run."""
    return f"hr-medewerkers-{run_id}.csv"


@pytest.fixture
def outage_run() -> Iterator[str]:
    """Deliver a base run, then run a mutation while the receiver is down.

    Yields:
        The run id of the mutation run, with its event on the dead-letter topic.
    """
    recipe("uc3-schedule", "off")
    try:
        recipe("hr-seed", "reset")
        recipe("hr-seed", "init")
        recipe("uc3-reset")
        base_run = run_chain()
        wait_for(lambda: f"{delivered_name(base_run)}.done" in files(), FIRST_DELIVERY_TIMEOUT_S, "base delivery")
        recipe("uc3", "stop", "uc3-sftp-receiver")
        recipe("hr-seed", "mutate-fte")
        run_id = run_chain()
        ce_id = f"{run_id}:{GOLD_SUBJECT}"
        wait_for(lambda: ce_id in dlt_ce_ids(), DEAD_LETTER_TIMEOUT_S, f"dead letter for {ce_id}")
        recipe("uc3", "start", "uc3-sftp-receiver")
        assert [name for name in files() if run_id in name] == []
        yield run_id
    finally:
        recipe("uc3", "start", "uc3-sftp-receiver", check=False)
        recipe("uc3", "start", "uc3-camel", check=False)
        recipe("uc3-schedule", "on", check=False)


def test_parses_dlt_headers() -> None:
    """A dump line with |#| between headers gives its ce_id."""
    line = "ce_specversion:1.0|#|ce_id:0b1c-2d:gold/hr_employee|#|uc3_error:java.net.ConnectException|#|uc3_attempts:5"
    assert parse_dlt_ce_ids(f"Processed a total of 1 messages\n{line}\n") == ["0b1c-2d:gold/hr_employee"]


@stack_only
def test_outage_replays_once(outage_run: str) -> None:
    """Receiver down: one DLT message; two replays give one file, one .done and one materialization."""
    run_id = outage_run
    ce_id = f"{run_id}:{GOLD_SUBJECT}"
    name = delivered_name(run_id)
    assert dlt_ce_ids().count(ce_id) == 1
    recipe("uc3-replay")
    recipe("uc3-replay")
    assert files().count(name) == 1
    assert files().count(f"{name}.done") == 1
    assert fte_of(file_text(name), EMPLOYEE_ID) == MUTATED_FTE
    wait_for(lambda: deliveries(ce_id) == 1, MATERIALIZATION_TIMEOUT_S, "one materialization")


@stack_only
def test_halt_after_write_keeps_one(outage_run: str) -> None:
    """A replay halted after the write and a restart give one file and one materialization."""
    run_id = outage_run
    ce_id = f"{run_id}:{GOLD_SUBJECT}"
    name = delivered_name(run_id)
    assert recipe("uc3-replay", "halt-after-write", check=False).returncode == HALT_EXIT_CODE
    assert files().count(name) == 1
    assert files().count(f"{name}.done") == 1
    time.sleep(QUIET_WAIT_S)
    assert deliveries(ce_id) == 0
    recipe("uc3-replay")
    assert files().count(name) == 1
    assert files().count(f"{name}.done") == 1
    wait_for(lambda: deliveries(ce_id) == 1, MATERIALIZATION_TIMEOUT_S, "one materialization")
    recipe("uc3-replay")
    time.sleep(QUIET_WAIT_S)
    assert files().count(name) == 1
    assert deliveries(ce_id) == 1
