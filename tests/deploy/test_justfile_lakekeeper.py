# SPDX-License-Identifier: MPL-2.0
"""Check the recipe docker-lakekeeper with stub tools, offline."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
UV = shutil.which("uv")
CATALOG_URL = "http://lakekeeper:8181/catalog"
SERVICES = {
    "lakekeeper": {"environment": {"LAKEKEEPER__AUTHZ_BACKEND": "openfga"}},
    "lakekeeper-init": {"environment": {"ICEBERG_CATALOG_URL": CATALOG_URL}},
    "srdp-setup": {"environment": {"LAKE_FORMAT": "iceberg"}},
    "dagster-code": {"environment": {"ICEBERG_CATALOG_URL": CATALOG_URL, "LAKE_FORMAT": "iceberg"}},
    "api": {"environment": {"ICEBERG_CATALOG_URL": CATALOG_URL, "LAKE_FORMAT": "iceberg"}},
    "postgres": {"environment": None},
    "oauth2-proxy": {},
}
# The services that start again before the clients, in order.
RESTART = ["srdp-setup", "lakekeeper", "lakekeeper-init"]
CONFIG_FILES = "/stack/docker-compose.yml,/stack/docker-compose.platform.yml"
# The stub logs each call to docker with the variables that Compose needs, and answers from files.
STUB_DOCKER = """#!/bin/sh
echo "$* [$COMPOSE_FILE $SRDP_VERSION $SRDP_DOMAIN]" >> "$STUBS/log"
case "$*" in
  "ps -aq"*) cat "$STUBS/containers" ;;
  *config_files*) echo "$CONFIG_FILES" ;;
  *Config.Image*) echo "ghcr.io/srdp-hub/srdp-setup:1.2.3" ;;
  "compose config --format json") cat "$STUBS/config.json" ;;
  "compose config --services") cat "$STUBS/services" ;;
  "compose ps -aq lakekeeper-init") echo init-id ;;
  "compose ps -aq srdp-setup") echo setup-id ;;
  "wait init-id") cat "$STUBS/exit-code" ;;
  "wait setup-id") cat "$STUBS/setup-exit-code" ;;
  "compose up"*" srdp-setup") exit "$(cat "$STUBS/setup-up-code")" ;;
esac
"""
# just itself runs uv to read srdp.toml, so only the step of local_secrets.py is a stub.
STUB_UV = """#!/bin/sh
case "$*" in *local_secrets.py*) echo "uv $*" >> "$STUBS/log" ;; *) exec "$REAL_UV" "$@" ;; esac
"""

pytestmark = pytest.mark.skipif(JUST is None or UV is None, reason="needs just and uv")


class Stack(NamedTuple):
    """The folder of the stubs and the environment of a run."""

    stubs: Path
    env: dict[str, str]

    def set_services(self, services: dict[str, dict]) -> None:
        """Give the Compose files these services."""
        (self.stubs / "config.json").write_text(json.dumps({"services": services}))
        (self.stubs / "services").write_text("".join(f"{name}\n" for name in services))

    def run(self, recipe: str = "docker-lakekeeper", **extra: str) -> subprocess.CompletedProcess[str]:
        """Run the recipe."""
        command = [str(JUST), "--justfile", str(REPO_ROOT / "Justfile"), recipe]
        return subprocess.run(  # noqa: S603  # fixed command with stub tools
            command, env={**self.env, **extra}, capture_output=True, text=True, check=False, timeout=60
        )

    def calls(self, part: str) -> list[str]:
        """Return the logged calls that hold this text."""
        return [line for line in (self.stubs / "log").read_text().splitlines() if part in line]


@pytest.fixture
def stack(tmp_path: Path) -> Stack:
    """A stack that runs Lakekeeper, with an init step that succeeds."""
    for name, text in (("docker", STUB_DOCKER), ("uv", STUB_UV), ("mkcert", "#!/bin/sh\necho /ca\n")):
        stub = tmp_path / name
        stub.write_text(text)
        stub.chmod(0o755)
    (tmp_path / "containers").write_text("lakekeeper-id\n")
    for code in ("exit-code", "setup-exit-code", "setup-up-code"):
        (tmp_path / code).write_text("0\n")
    ambient = {key: value for key, value in os.environ.items() if not key.startswith(("COMPOSE_", "SRDP_"))}
    env = {
        **ambient,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "STUBS": str(tmp_path),
        "REAL_UV": str(UV),
        "CONFIG_FILES": CONFIG_FILES,
    }
    stack = Stack(tmp_path, env)
    stack.set_services(SERVICES)
    return stack


def test_accounts_come_before_the_restart(stack: Stack) -> None:
    """The recipe stores the accounts, then starts srdp-setup, Lakekeeper, its init step and the clients in that order."""
    result = stack.run()

    assert result.returncode == 0, result.stderr
    log = (stack.stubs / "log").read_text().splitlines()
    assert "local_secrets.py lakekeeper-compose deploy/docker/.env srdp.localhost" in log[0]
    ups = [line.split(" [")[0] for line in log if line.startswith("compose up")]
    assert ups == [
        "compose up -d --no-deps --no-build srdp-setup",
        "compose up -d --no-deps --no-build --wait lakekeeper",
        "compose up -d --no-deps --no-build lakekeeper-init",
        "compose up -d --no-deps --no-build api dagster-code",
    ]


def test_restart_keeps_files_and_version(stack: Stack) -> None:
    """The clients keep the overlays and the image tag that the stack runs with."""
    stack.run()

    for call in stack.calls("compose up"):
        assert call.endswith("[/stack/docker-compose.yml:/stack/docker-compose.platform.yml 1.2.3 srdp.localhost]")


def test_given_compose_files_win(stack: Stack) -> None:
    """The Beelink recipe gives its own list of files."""
    stack.run(COMPOSE_FILE="a.yml:b.yml")

    assert stack.calls("compose up")
    assert all("[a.yml:b.yml " in call for call in stack.calls("compose up"))


def test_no_lakekeeper_means_no_restart(stack: Stack) -> None:
    """On DuckLake the recipe only stores the accounts."""
    (stack.stubs / "containers").write_text("")

    result = stack.run()

    assert result.returncode == 0, result.stderr
    assert stack.calls("lakekeeper-compose")
    assert not stack.calls("compose up")


def test_profile_off_means_no_restart(stack: Stack) -> None:
    """An old container of Lakekeeper does not bring the profile back."""
    stack.set_services({"postgres": {}, "dagster-code": SERVICES["dagster-code"]})

    result = stack.run()

    assert result.returncode == 0, result.stderr
    assert "profile iceberg is off" in result.stdout
    assert not stack.calls("compose up")


def test_no_clients_still_restarts_lakekeeper(stack: Stack) -> None:
    """Lakekeeper next to DuckLake has no clients, and still starts again with the new accounts."""
    stack.set_services({name: SERVICES[name] for name in ("lakekeeper", "lakekeeper-init", "postgres")})

    result = stack.run()

    assert result.returncode == 0, result.stderr
    assert "profile iceberg is off" not in result.stdout
    assert [call.split(" [")[0].split()[-1] for call in stack.calls("compose up")] == RESTART


def test_clients_on_ducklake_keep_running(stack: Stack) -> None:
    """Lakekeeper next to DuckLake starts again, and the clients on DuckLake, which also get its address, do not."""
    client = {"environment": {"ICEBERG_CATALOG_URL": CATALOG_URL, "LAKE_FORMAT": "ducklake"}}
    stack.set_services({**SERVICES, "dagster-code": client, "api": client})

    result = stack.run()

    assert result.returncode == 0, result.stderr
    assert [call.split(" [")[0].split()[-1] for call in stack.calls("compose up")] == RESTART


def test_beelink_fails_orphaned_runs_last(stack: Stack) -> None:
    """The Beelink recipe marks the runs that lost their process, after the code servers restarted."""
    result = stack.run("_beelink-lakekeeper")

    assert result.returncode == 0, result.stderr
    log = (stack.stubs / "log").read_text().splitlines()
    clients = next(i for i, line in enumerate(log) if line.startswith("compose up") and "dagster-code" in line)
    assert [i for i, line in enumerate(log) if line.startswith("exec -i")] == [len(log) - 1]
    assert clients < len(log) - 1


def test_beelink_failed_restart_keeps_runs(stack: Stack) -> None:
    """A restart that fails is reported, and no run is marked."""
    (stack.stubs / "exit-code").write_text("1\n")

    assert stack.run("_beelink-lakekeeper").returncode != 0
    assert not stack.calls("exec -i")


@pytest.mark.parametrize("code", ["setup-exit-code", "setup-up-code"])
def test_refused_setup_keeps_lakekeeper(stack: Stack, code: str) -> None:
    """When srdp-setup refuses the settings, or does not start, no Lakekeeper runs with them."""
    (stack.stubs / code).write_text("1\n")

    result = stack.run()

    assert result.returncode != 0
    assert "srdp-setup failed, so Lakekeeper did not restart." in result.stderr
    assert stack.calls("compose logs --tail 20 srdp-setup")
    assert [call.split(" [")[0].split()[-1] for call in stack.calls("compose up")] == ["srdp-setup"]


def test_failed_init_stops_the_clients(stack: Stack) -> None:
    """The recipe fails with the log of lakekeeper-init, stops Lakekeeper, and starts no client."""
    (stack.stubs / "exit-code").write_text("1\n")

    result = stack.run()

    assert result.returncode != 0
    assert stack.calls("compose logs --tail 20 lakekeeper-init")
    assert stack.calls("compose stop lakekeeper ")
    assert not stack.calls("dagster-code")
