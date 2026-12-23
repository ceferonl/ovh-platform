# SPDX-License-Identifier: MPL-2.0
"""Check the env argument of the hhs-entra-check recipe with stub tools, offline."""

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
REAL_PYTHON = shutil.which("python") or shutil.which("python3")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def evaluate(variable: str) -> str:
    """Return the value of a Justfile variable."""
    assert JUST is not None
    result = subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--evaluate", variable],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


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
        "  *entra_check.py*)\n"
        '    echo "SRDP_DOMAIN=$SRDP_DOMAIN" >> "$STUB_LOG"\n'
        '    echo "ENTRA_CHECK_CA_FILE=$ENTRA_CHECK_CA_FILE" >> "$STUB_LOG"\n'
        '    echo "SSL_CERT_FILE=${SSL_CERT_FILE-unset}" >> "$STUB_LOG"\n'
        '    while [ "$1" != sh ]; do shift; done\n'
        '    exec "$@" ;;\n'
        "esac\n"
        f'exec {REAL_UV} "$@"\n',
    )
    write_stub(
        stub_dir / "mkcert",
        f'echo "mkcert $*" >> "$STUB_LOG"\nif [ "$1" = -CAROOT ]; then echo "{tmp_path}/caroot"; fi\n',
    )
    write_stub(stub_dir / "playwright", "exit 0\n")
    write_stub(
        stub_dir / "python",
        'if [ "$1" = e2e/entra_check.py ]; then\n'
        '  echo "PY_SSL_CERT_FILE=${SSL_CERT_FILE-unset}" >> "$STUB_LOG"\n'
        '  echo "PY_ARGS=$*" >> "$STUB_LOG"\n'
        "  exit 0\n"
        "fi\n"
        f'exec {REAL_PYTHON} "$@"\n',
    )
    env = {**os.environ, "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(log)}
    env.pop("SSL_CERT_FILE", None)
    return env, log


def run_recipe(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    """Run the hhs-entra-check recipe with the given arguments."""
    assert JUST is not None
    return subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--working-directory", str(REPO_ROOT), "hhs-entra-check", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def read_log(log: Path) -> list[str]:
    """Return the log lines, or an empty list when the log does not exist."""
    return log.read_text().splitlines() if log.exists() else []


def test_default_env_is_beelink(stubs: tuple[dict[str, str], Path]) -> None:
    """Without env the recipe uses the Beelink domain and the mkcert CA."""
    env, log = stubs
    result = run_recipe(env)
    assert result.returncode == 0, result.stderr
    ca = f"{log.parent}/caroot/rootCA.pem"
    lines = read_log(log)
    assert f"SRDP_DOMAIN={evaluate('domain')}" in lines
    assert f"ENTRA_CHECK_CA_FILE={ca}" in lines
    assert "SSL_CERT_FILE=unset" in lines
    assert "mkcert -CAROOT" in lines
    assert f"PY_SSL_CERT_FILE={ca}" in lines
    assert "PY_ARGS=e2e/entra_check.py" in lines


@pytest.mark.parametrize("env_name", ["dev", "stage", "prod"])
def test_padc_env_sets_no_ca(stubs: tuple[dict[str, str], Path], env_name: str) -> None:
    """A pad C env uses <env>.hhs.<zone>, an empty CA and no mkcert."""
    env, log = stubs
    result = run_recipe(env, env_name)
    assert result.returncode == 0, result.stderr
    lines = read_log(log)
    assert f"SRDP_DOMAIN={env_name}.hhs.{evaluate('padc_zone')}" in lines
    assert "ENTRA_CHECK_CA_FILE=" in lines
    assert not any(line.startswith("mkcert") for line in lines)
    assert "PY_SSL_CERT_FILE=unset" in lines


def test_padc_env_drops_ssl_cert_file(stubs: tuple[dict[str, str], Path]) -> None:
    """An SSL_CERT_FILE of the caller does not reach uv for env dev."""
    env, log = stubs
    result = run_recipe({**env, "SSL_CERT_FILE": "/synthetic/ca.pem"}, "dev")
    assert result.returncode == 0, result.stderr
    lines = read_log(log)
    assert "SSL_CERT_FILE=unset" in lines
    assert "PY_SSL_CERT_FILE=unset" in lines


@pytest.mark.parametrize("env_name", ["test", "", "Dev", "beelink2"])
def test_unknown_env_fails_before_uv(stubs: tuple[dict[str, str], Path], env_name: str) -> None:
    """An unknown env exits non-zero and never runs the check."""
    env, log = stubs
    result = run_recipe(env, env_name)
    assert result.returncode != 0
    assert f"unknown env '{env_name}'" in result.stderr
    assert not any(line.startswith("SRDP_DOMAIN=") for line in read_log(log))
