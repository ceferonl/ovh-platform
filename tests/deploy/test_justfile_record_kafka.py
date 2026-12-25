# SPDX-License-Identifier: MPL-2.0
"""Run the recipes of the Kafka videos with stub tools and a fake home, offline."""

import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from kafka_plan import producer_stop

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
TIMEOUT_SECONDS = 60
COMPOSE = "docs/research/2026-12-23-managed-kafka-ovhcloud/compose.yml"
QUERY = "SELECT probe_seq FROM employee WHERE id = 1"

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Give a fake home with made-up secrets of the spike."""
    folder = tmp_path / "home/.config/platform"
    (folder / "kafka-spike").mkdir(parents=True)
    (folder / "ovhcloud-dev.secrets").write_text("TF_VAR_service_name=dev-project\n")
    (folder / "ovhcloud-kafka-spike.secrets").write_text(
        "TF_VAR_service_name=spike-project\nTF_VAR_client_cidr=192.0.2.1/32\n"
    )
    return tmp_path / "home"


def write_stub(home: Path, tool: str, body: str) -> Path:
    """Write a shell script that stands in for a tool."""
    path = home.parent / "bin" / tool
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def run_recipe(home: Path, tool: str, stub: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a recipe in the repo root with one stub tool and the fake home."""
    assert JUST is not None
    path = write_stub(home, tool, stub)
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{path.parent}{os.pathsep}{os.environ['PATH']}",
        "SSL_CERT_FILE": "/synthetic/ca.pem",
    }
    return subprocess.run(  # noqa: S603
        [JUST, *args], cwd=REPO_ROOT, capture_output=True, text=True, env=env, check=False, timeout=TIMEOUT_SECONDS
    )


def show_recipe(recipe: str) -> str:
    """Return the text of a recipe."""
    assert JUST is not None
    return subprocess.run([JUST, "--show", recipe], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout  # noqa: S603


def test_counter_recipe_reads_the_source(home: Path) -> None:
    """The recipe runs the same query as probe-stop in the Compose project of the spike, and prints only its answer."""
    result = run_recipe(home, "docker", 'printf "%s\\n" "$@" > "$HOME/seen"; echo 118', "_kafka-spike-probe-seq")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "118\n"
    args = (home / "seen").read_text().splitlines()
    env_file = str(home / ".config/platform/kafka-spike/spike.env")
    assert args[:8] == ["compose", "-f", COMPOSE, "--env-file", env_file, "exec", "-T", "source"]
    assert args[-1] == QUERY
    assert QUERY in show_recipe("kafka-spike-run")


def test_counter_recipe_passes_the_error(home: Path) -> None:
    """Without a running source there is no number."""
    result = run_recipe(home, "docker", 'echo "source is down" >&2; exit 1', "_kafka-spike-probe-seq")

    assert result.returncode != 0
    assert result.stdout == ""
    assert "source is down" in result.stderr


RECORDER_STUB = """all="$*"
case "$all" in *"--group recording"*) ;; *) exit 0 ;; esac
echo "${SSL_CERT_FILE-unset} $PYTHONPATH ${all##*openlineage }" >> "$HOME/seen"
"""


@pytest.mark.parametrize("args", ["managed cluster", "strimzi broker retake", "managed finish"])
def test_recorder_gets_variant_and_stage(home: Path, args: str) -> None:
    result = run_recipe(home, "uv", RECORDER_STUB, "demo-record-kafka", *args.split())

    prefix = "unset projects/hr/src:e2e"
    assert result.returncode == 0, result.stderr
    assert (home / "seen").read_text().splitlines() == [
        f"{prefix} playwright install chromium",
        f"{prefix} python e2e/record_kafka.py {args}",
    ]


PROBE_STOP_DOCKER = """case "$*" in
  "kill --signal TERM kafka-spike-probe-produce") /bin/sleep 1.1; date -u +%Y-%m-%dT%H:%M:%SZ > "$HOME/killed" ;;
esac
"""


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")
def test_probe_stop_logs_the_producer_stop(home: Path) -> None:
    """The log has the moment just before the producer gets its signal, in the form that the recorder reads."""
    folder = home / ".config/platform"
    (folder / "kafka-spike/spike.env").touch()
    logs = folder / "kafka-spike-logs"
    logs.mkdir()
    (logs / "probe.run").write_text("20270115080000\n")
    write_stub(home, "sleep", "exit 0")

    before = datetime.now(tz=UTC).replace(microsecond=0)
    run_recipe(home, "docker", PROBE_STOP_DOCKER, "kafka-spike-run", "probe-stop")

    log = (logs / "run-probe-stop-20270115080000.log").read_text()
    assert log.index("producer stops at ") < log.index("OK stop producer")
    assert before <= producer_stop(log) < datetime.fromisoformat((home / "killed").read_text().strip())
