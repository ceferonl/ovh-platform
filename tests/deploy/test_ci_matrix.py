"""Check that the matrix of the CI job `test` runs every test exactly once, in parallel."""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
TESTS_DIR = REPO_ROOT / "tests"
ETL_TESTS = "tests/projects/hr/etl"
CDC_TESTS = f"{ETL_TESTS}/test_cdc_chain.py"
IGNORE_OPTION = "--ignore="


def _jobs() -> dict:
    return yaml.safe_load(CI_WORKFLOW.read_text())["jobs"]


def _test_job() -> dict:
    return _jobs()["pytest"]


def _parts() -> dict[str, str]:
    return {entry["part"]: entry["args"] for entry in _test_job()["strategy"]["matrix"]["include"]}


def _selects(args: str, test_file: Path) -> bool:
    """Return whether the pytest arguments of a part select the test file."""
    options = args.split()
    paths = [REPO_ROOT / option for option in options if not option.startswith(IGNORE_OPTION)]
    ignores = [REPO_ROOT / option.removeprefix(IGNORE_OPTION) for option in options if option.startswith(IGNORE_OPTION)]
    selected = any(test_file.is_relative_to(path) for path in paths)
    return selected and not any(test_file.is_relative_to(ignore) for ignore in ignores)


def test_matrix_parts_split_at_etl_tests() -> None:
    """The parts cdc, hr-etl and rest split the tests at the CDC chain and the ETL tests."""
    assert _parts() == {
        "cdc": CDC_TESTS,
        "hr-etl": f"{ETL_TESTS} --ignore={CDC_TESTS}",
        "rest": f"tests --ignore={ETL_TESTS}",
    }


def test_every_test_file_runs_in_one_part() -> None:
    """Each test file under tests/ is selected by exactly one matrix part."""
    test_files = sorted(TESTS_DIR.rglob("test_*.py"))
    parts = _parts()
    counts = {
        test_file.relative_to(REPO_ROOT).as_posix(): sum(_selects(args, test_file) for args in parts.values())
        for test_file in test_files
    }
    assert test_files
    assert {name: count for name, count in counts.items() if count != 1} == {}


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


def test_macos_job_runs_recipe_tests() -> None:
    """The macOS job runs the tests that execute recipes and scripts with sed, stat and mktemp."""
    job = _jobs()["test-macos"]
    assert job["runs-on"].startswith("macos-")
    (command,) = [step["run"] for step in job["steps"] if "pytest" in step.get("run", "")]
    paths = {word for word in command.split() if word.startswith("tests/")}
    assert {
        "tests/deploy/test_iceberg_s3_spike.py",
        "tests/deploy/test_justfile_record_install.py",
        "tests/deploy/test_justfile_record_kafka.py",
        "tests/deploy/test_justfile_s3_key_replace.py",
        "tests/deploy/test_kafka_profile_spike.py",
        "tests/deploy/test_kafka_spike.py",
        "tests/deploy/test_netproef.py",
        "tests/deploy/test_pad_c.py",
        "tests/deploy/test_padc_scripts.py",
        "tests/deploy/test_shell_portability.py",
        "tests/deploy/test_storage_access_spike.py",
        "tests/spikes/test_pseudonimisering_splitsing.py",
    } <= paths
    assert all((REPO_ROOT / path).is_file() for path in paths)
