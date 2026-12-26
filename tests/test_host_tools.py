"""Tests of the guard that keeps just recipes away from the tools of the host."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).parent
PYPROJECT = TESTS.parent / "pyproject.toml"
JUSTFILE = """
destroy:
    docker compose down -v || echo ignored

nested:
    just destroy
"""
SAMPLE = """
import os
import shutil
import subprocess

import pytest

{marker}
def test_sample(tmp_path):
    {setup}
    subprocess.run([shutil.which("just"), "--justfile", "{justfile}", "{recipe}"], env={env}, check=False)
"""
FIXTURE_SAMPLE = """
import shutil
import subprocess

import pytest


def run():
    subprocess.run([shutil.which("just"), "--justfile", "{justfile}", "destroy"], check=False)


@pytest.fixture
def stack():
    {before}
    yield
    {after}


def test_first(stack):
    pass


def test_second():
    pass
"""
STUB_SETUP = """stub = tmp_path / "docker"
    stub.write_text('#!/bin/sh\\necho stub got "$*"')
    stub.chmod(0o755)
    os.environ["PATH"] = f"{tmp_path}:{os.environ['PATH']}"
"""

# pytest prints a failure message a second time, in its summary, when one of these is set.
CI_VARIABLES = ("CI", "BUILD_NUMBER")

pytestmark = pytest.mark.skipif(shutil.which("just") is None, reason="needs just")


class Host:
    """A made-up host with its own docker, and a test suite with the real conftest."""

    def __init__(self, root: Path) -> None:
        """Write the docker of the host, the Justfile and the suite."""
        self.root = root
        self.calls = root / "host-docker.log"

    def run(self, recipe: str = "destroy", marker: str = "", setup: str = "pass", env: str = "None") -> str:
        """Run one test that calls a recipe, and return the output of pytest after its exit code."""
        sample = SAMPLE.format(marker=marker, setup=setup, justfile=self.root / "Justfile", recipe=recipe, env=env)
        (self.root / "tests/test_sample.py").write_text(sample)
        return self.pytest("tests/test_sample.py")

    def pytest(self, test_file: str) -> str:
        """Run one test file, and return the output of pytest after its exit code."""
        own = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("PYTEST_") and name not in CI_VARIABLES
        }
        path = f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}"
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "pytest", "-s", "-p", "no:cacheprovider", test_file],
            cwd=self.root,
            env=own | {"PATH": path, "PYTEST_DEBUG_TEMPROOT": str(self.root)},
            capture_output=True,
            text=True,
            check=False,
        )
        return f"exit {result.returncode}\n{result.stdout}{result.stderr}"


@pytest.fixture
def host(tmp_path: Path) -> Host:
    """A host where docker only logs its calls, without the ``docker ps`` with which each session starts."""
    docker = tmp_path / "bin/docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\n[ "$1" = ps ] || echo "$*" >> "{tmp_path}/host-docker.log"\n')
    docker.chmod(0o755)
    (tmp_path / "Justfile").write_text(JUSTFILE)
    (tmp_path / "tests").mkdir()
    shutil.copy(PYPROJECT, tmp_path)
    for name in ("conftest.py", "containers.py", "host_tools.py"):
        shutil.copy(TESTS / name, tmp_path / "tests")
    return Host(tmp_path)


@pytest.mark.parametrize("recipe", ["destroy", "nested"])
def test_missing_stub_fails_the_test(host: Host, recipe: str) -> None:
    """Without a stub the host is not touched, and the test fails although the recipe exits with 0."""
    output = host.run(recipe)

    assert output.startswith("exit 1\n"), output
    assert "A just recipe called a tool of the host:\n  docker compose down -v\n" in output
    assert not host.calls.exists()


def test_guard_holds_with_a_clean_env(host: Host) -> None:
    """A test that passes only PATH to the recipe is guarded too."""
    output = host.run(env='{"PATH": os.environ["PATH"]}')

    assert "  docker compose down -v\n" in output
    assert not host.calls.exists()


def test_stub_stays_in_use(host: Host) -> None:
    """A stub in front of PATH gets the call, also through a nested just."""
    output = host.run("nested", setup=STUB_SETUP)

    assert output.startswith("exit 0\n"), output
    assert "stub got compose down -v" in output
    assert not host.calls.exists()


def test_marker_gives_the_real_tool(host: Host) -> None:
    """A test with the marker for docker reaches the docker of the host."""
    output = host.run(marker='@pytest.mark.host_tools("docker")')

    assert output.startswith("exit 0\n"), output
    assert host.calls.read_text() == "compose down -v\n"


def test_marker_allows_only_its_tools(host: Host) -> None:
    """A marker for another tool does not open docker."""
    output = host.run(marker='@pytest.mark.host_tools("helm")')

    assert output.startswith("exit 1\n"), output
    assert not host.calls.exists()


@pytest.mark.parametrize(("before", "after"), [("run()", ""), ("", "run()")], ids=["setup", "teardown"])
def test_fixture_call_blames_its_own_test(host: Host, before: str, after: str) -> None:
    """A blocked call in a fixture is an error of the test that uses it, and not of the next test."""
    (host.root / "tests/test_fixture.py").write_text(
        FIXTURE_SAMPLE.format(justfile=host.root / "Justfile", before=before or "pass", after=after or "pass")
    )
    output = host.pytest("tests/test_fixture.py")

    assert "ERROR tests/test_fixture.py::test_first" in output
    assert "test_second" not in output
    assert output.count("  docker compose down -v\n") == 1
    assert not host.calls.exists()
