# SPDX-License-Identifier: MPL-2.0
"""Check the arguments of the hhs-testset recipe with stub tools, offline."""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "Justfile"
JUST = shutil.which("just")
REAL_UV = shutil.which("uv")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def write_stub(path: Path, body: str) -> None:
    """Write an executable shell stub."""
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def stubs(tmp_path: Path) -> tuple[dict[str, str], Path]:
    """Create stub tools on PATH and return the environment and the log file."""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    log = tmp_path / "log.txt"
    write_stub(
        stub_dir / "uv",
        'case "$*" in\n'
        "  *test_cloudrun.py*)\n"
        '    echo "uv" >> "$STUB_LOG"\n'
        '    echo "SRDP_DOMAIN=$SRDP_DOMAIN" >> "$STUB_LOG"\n'
        '    echo "SRDP_TESTSET_TARGET=$SRDP_TESTSET_TARGET" >> "$STUB_LOG"\n'
        '    echo "SSL_CERT_FILE=${SSL_CERT_FILE-unset}" >> "$STUB_LOG"\n'
        '    while [ "$1" != sh ]; do shift; done\n'
        '    exec "$@" ;;\n'
        "esac\n"
        f'exec {REAL_UV} "$@"\n',
    )
    write_stub(
        stub_dir / "pytest",
        'echo "PY_SSL_CERT_FILE=${SSL_CERT_FILE-unset}" >> "$STUB_LOG"\necho "PYTEST_ARGS=$*" >> "$STUB_LOG"\n',
    )
    write_stub(stub_dir / "mkcert", 'echo "mkcert $*" >> "$STUB_LOG"\n')
    write_stub(stub_dir / "docker", 'echo "docker $*" >> "$STUB_LOG"\n')
    env = {**os.environ, "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(log)}
    env.pop("SSL_CERT_FILE", None)
    return env, log


def run_recipe(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Run the hhs-testset recipe with the given arguments."""
    assert JUST is not None
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--working-directory", str(REPO_ROOT), "hhs-testset", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def read_log(log: Path) -> list[str]:
    """Return the log lines, or an empty list when the log does not exist."""
    return log.read_text().splitlines() if log.exists() else []


def pytest_args(log: Path) -> str:
    """Return the arguments that the stub pytest received."""
    return next(line for line in read_log(log) if line.startswith("PYTEST_ARGS=")).removeprefix("PYTEST_ARGS=")


def test_unknown_profile_exits_2(stubs: tuple[dict[str, str], Path]) -> None:
    """Profile pad-a is refused before pytest starts."""
    env, log = stubs
    result = run_recipe(env, "x.example", "pad-a")
    assert result.returncode == 2
    assert "unknown profile 'pad-a', use lakehouse or integratie" in result.stderr
    assert "uv" not in read_log(log)


def test_unknown_target_exits_2(stubs: tuple[dict[str, str], Path]) -> None:
    """Target nomad is refused before pytest starts."""
    env, log = stubs
    result = run_recipe(env, "x.example", "lakehouse", "nomad")
    assert result.returncode == 2
    assert "unknown target 'nomad', use compose or kubernetes" in result.stderr
    assert "uv" not in read_log(log)


def test_missing_ca_file_exits_2(stubs: tuple[dict[str, str], Path], tmp_path: Path) -> None:
    """A ca path that is no file is refused."""
    env, log = stubs
    missing = tmp_path / "missing.pem"
    result = run_recipe(env, "x.example", "lakehouse", "compose", str(missing))
    assert result.returncode == 2
    assert f"ca file '{missing}' not found" in result.stderr
    assert "uv" not in read_log(log)


def test_lakehouse_skips_integration(stubs: tuple[dict[str, str], Path]) -> None:
    """Profile lakehouse passes -m "not integration" to pytest."""
    env, log = stubs
    result = run_recipe(env, "x.example", "lakehouse")
    assert result.returncode == 0, result.stderr
    assert pytest_args(log).endswith("--tb=short -m not integration")


def test_integratie_runs_all_markers(stubs: tuple[dict[str, str], Path]) -> None:
    """Profile integratie passes no -m to pytest."""
    env, log = stubs
    result = run_recipe(env, "x.example", "integratie")
    assert result.returncode == 0, result.stderr
    assert " -m " not in f" {pytest_args(log)} "


def test_integratie_sends_soap_case(stubs: tuple[dict[str, str], Path]) -> None:
    """Profile integratie on compose sends SOAP case valid, lakehouse does not."""
    env, log = stubs
    assert run_recipe(env, "x.example", "integratie").returncode == 0
    assert any("soap-stub send valid" in line for line in read_log(log) if line.startswith("docker "))
    log.unlink()
    assert run_recipe(env, "x.example", "lakehouse").returncode == 0
    assert not any(line.startswith("docker ") for line in read_log(log))


def test_integratie_kubernetes_skips_soap(stubs: tuple[dict[str, str], Path]) -> None:
    """Profile integratie on kubernetes reports NOT RUN and exits 0."""
    env, log = stubs
    result = run_recipe(env, "x.example", "integratie", "kubernetes")
    assert result.returncode == 0, result.stderr
    assert "NOT RUN: SOAP case valid, the soap-stub is a Compose run only" in result.stderr
    assert "SRDP_TESTSET_TARGET=kubernetes" in read_log(log)
    assert not any(line.startswith("docker ") for line in read_log(log))


def test_empty_ca_keeps_trust_store(stubs: tuple[dict[str, str], Path]) -> None:
    """Without ca SSL_CERT_FILE stays unset and mkcert is not called."""
    env, log = stubs
    result = run_recipe({**env, "SSL_CERT_FILE": "/synthetic/ca.pem"}, "x.example", "lakehouse")
    assert result.returncode == 0, result.stderr
    lines = read_log(log)
    assert "SSL_CERT_FILE=unset" in lines
    assert "PY_SSL_CERT_FILE=unset" in lines
    assert not any(line.startswith("mkcert") for line in lines)


def test_ca_sets_ssl_cert_file(stubs: tuple[dict[str, str], Path], tmp_path: Path) -> None:
    """A ca file becomes SSL_CERT_FILE for pytest only."""
    env, log = stubs
    ca = tmp_path / "ca.pem"
    ca.write_text("synthetic")
    result = run_recipe(env, "x.example", "lakehouse", "compose", str(ca))
    assert result.returncode == 0, result.stderr
    lines = read_log(log)
    assert "SSL_CERT_FILE=unset" in lines
    assert f"PY_SSL_CERT_FILE={ca}" in lines


def test_domain_reaches_pytest(stubs: tuple[dict[str, str], Path]) -> None:
    """The domain argument becomes SRDP_DOMAIN."""
    env, log = stubs
    assert run_recipe(env, "cloud.example", "lakehouse").returncode == 0
    assert "SRDP_DOMAIN=cloud.example" in read_log(log)


def test_demo_runs_before_cloudrun(stubs: tuple[dict[str, str], Path]) -> None:
    """Pytest gets e2e/test_demo.py before e2e/test_cloudrun.py."""
    env, log = stubs
    assert run_recipe(env, "x.example", "lakehouse").returncode == 0
    args = pytest_args(log)
    assert args.index("e2e/test_demo.py") < args.index("e2e/test_cloudrun.py")
