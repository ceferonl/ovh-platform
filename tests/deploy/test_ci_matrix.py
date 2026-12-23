"""Check that the matrix of the CI job `test` runs every test exactly once, in parallel."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
ETL_TESTS = "tests/projects/hhs_hr/etl"


def _jobs() -> dict:
    return yaml.safe_load(CI_WORKFLOW.read_text())["jobs"]


def _test_job() -> dict:
    return _jobs()["pytest"]


def test_matrix_parts_split_at_etl_tests() -> None:
    """The part hhs-etl runs the ETL tests and the part rest runs every other test."""
    parts = {entry["part"]: entry["args"] for entry in _test_job()["strategy"]["matrix"]["include"]}
    assert parts == {"hhs-etl": ETL_TESTS, "rest": f"tests --ignore={ETL_TESTS}"}


def test_matrix_parts_run_with_xdist() -> None:
    """The pytest step of each part runs the part's arguments with -n auto --dist loadgroup."""
    pytest_steps = [step for step in _test_job()["steps"] if "pytest" in step.get("run", "")]
    assert len(pytest_steps) == 1
    step = pytest_steps[0]
    assert "uv run pytest -n auto --dist loadgroup" in step["run"]
    assert step["run"].endswith("$PYTEST_ARGS")
    assert step["env"]["PYTEST_ARGS"] == "${{ matrix.args }}"


def test_check_test_waits_for_every_part() -> None:
    """The required check test runs after the matrix and passes only when every part passed."""
    gate = _jobs()["test"]
    assert gate["needs"] == "pytest"
    assert gate["if"] == "always()"
    assert gate["steps"] == [
        {"run": 'test "$PYTEST_RESULT" = success', "env": {"PYTEST_RESULT": "${{ needs.pytest.result }}"}}
    ]
