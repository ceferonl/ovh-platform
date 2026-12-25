# SPDX-License-Identifier: MPL-2.0
"""Check the recipe lake-parity with a stub docker: when it refuses, and what it does with the report."""

import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
CONFIG = (REPO_ROOT / "srdp.toml").read_text()
REPORT = "# DuckLake and Iceberg compared\n"
COMPOSE_FILES = "docker-compose.yml:docker-compose.lake-compare.yml"
ON_NETWORK = ("srdp-lakekeeper", "srdp-garage", "srdp-postgres")
# The stub logs each call and answers from files. `docker cp` copies the report when the run wrote one.
STUB_DOCKER = """#!/bin/sh
echo "$*" >> "$STUBS/log"
case "$*" in
  *"config --services") cat "$STUBS/services" ;;
  "ps "*network=srdp-lake-compare*) [ -f "$STUBS/on-network" ] || exit 1; cat "$STUBS/on-network" ;;
  "ps "*network=srdp-db*) [ -f "$STUBS/on-db" ] || exit 1; cat "$STUBS/on-db" ;;
  "inspect "*LAKE_FORMAT*" srdp-dagster-code-hr") [ -f "$STUBS/lake-format" ] || exit 1; cat "$STUBS/lake-format" ;;
  *" run "*) printf 'last line of the run'; exit "$(cat "$STUBS/run-code")" ;;
  "cp "*) for target; do :; done; cp "$STUBS/report.md" "$target" ;;
esac
"""

pytestmark = pytest.mark.skipif(JUST is None or shutil.which("uv") is None, reason="needs just and uv")


class Checkout(NamedTuple):
    """A folder with srdp.toml and deploy/docker, as the owner clone has them, and the files of the stub."""

    root: Path
    stubs: Path

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        """Run the recipe of this repo in the folder."""
        ambient = {key: value for key, value in os.environ.items() if not key.startswith(("COMPOSE_", "SRDP_"))}
        paths = {"PATH": f"{self.stubs}:{os.environ['PATH']}", "STUBS": str(self.stubs)}
        command = [str(JUST), "--justfile", str(REPO_ROOT / "Justfile"), "--working-directory", str(self.root)]
        return subprocess.run(  # noqa: S603  # fixed command with a stub docker
            [*command, "lake-parity"],
            env={**ambient, **paths, "COMPOSE_FILE": COMPOSE_FILES, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def calls(self, part: str) -> list[str]:
        """Return the logged calls of docker that hold this text."""
        log = self.stubs / "log"
        return [line for line in log.read_text().splitlines() if part in line] if log.exists() else []

    def reports(self) -> list[Path]:
        """Return the reports that the recipe left in the folder."""
        return sorted((self.root / ".lighthouse" / "work").glob("parity-*.md"))


@pytest.fixture
def checkout(tmp_path: Path) -> Checkout:
    """A stack with the overlay, whose comparison finds two equal lakes."""
    root, stubs = tmp_path / "owner clone", tmp_path / "stubs"
    (root / "deploy" / "docker").mkdir(parents=True)
    stubs.mkdir()
    (stubs / "docker").write_text(STUB_DOCKER)
    (stubs / "docker").chmod(0o755)
    (stubs / "services").write_text("postgres\nparity\n")
    (stubs / "on-network").write_text("".join(f"{name}\n" for name in ON_NETWORK))
    (stubs / "on-db").write_text("srdp-postgres\nsrdp-kafka\n")
    (stubs / "lake-format").write_text("ducklake\n")
    (stubs / "run-code").write_text("0\n")
    (stubs / "report.md").write_text(REPORT)
    checkout = Checkout(root, stubs)
    set_authorization(checkout, "false")
    return checkout


def set_authorization(checkout: Checkout, value: str) -> None:
    """Write srdp.toml with this value of authorization in [setup.lakekeeper]."""
    head, table = CONFIG.split("[setup.lakekeeper]")
    lines = [f"authorization = {value}" if s.startswith("authorization") else s for s in table.splitlines()]
    (checkout.root / "srdp.toml").write_text("\n".join([f"{head}[setup.lakekeeper]", *lines[1:], ""]))


def test_equal_lakes_give_a_report(checkout: Checkout) -> None:
    """The recipe runs parity once, without other services, shows the report and removes the container."""
    result = checkout.run()

    assert result.returncode == 0, result.stderr
    [report] = checkout.reports()
    assert report.read_text() == REPORT
    assert f"last line of the run\n{REPORT}" in result.stdout
    assert str(report) in result.stdout
    [run] = checkout.calls(" run ")
    assert "--no-deps" in run
    assert run.endswith(" parity")
    name = run.split("--name ")[1].split()[0]
    assert checkout.calls("rm ") == [f"rm --force --volumes {name}"]


def test_authorization_on_stops_the_recipe(checkout: Checkout) -> None:
    """With authorization on, the recipe names the line of srdp.toml and does not touch the stack."""
    set_authorization(checkout, "true")

    result = checkout.run()

    assert result.returncode == 2
    assert "'authorization = false' in [setup.lakekeeper] of srdp.toml" in result.stderr
    assert checkout.calls("") == []


def test_stack_without_the_overlay_is_refused(checkout: Checkout) -> None:
    """Without the overlay in COMPOSE_FILE, the recipe names the file and runs nothing."""
    (checkout.stubs / "services").write_text("postgres\n")

    result = checkout.run()

    assert result.returncode == 2
    assert "docker-compose.lake-compare.yml" in result.stderr
    assert checkout.calls(" run ") == []


@pytest.mark.parametrize("missing", ON_NETWORK)
def test_service_off_the_network_is_refused(checkout: Checkout, missing: str) -> None:
    """A stack that started without the overlay or a profile is refused, with the missing container."""
    (checkout.stubs / "on-network").write_text("".join(f"{name}\n" for name in ON_NETWORK if name != missing))

    result = checkout.run()

    assert result.returncode == 2
    assert f"{missing} does not run on the network srdp-lake-compare" in result.stderr
    assert "COMPOSE_PROFILES" in result.stderr
    assert checkout.calls(" run ") == []


def test_stack_without_kafka_is_refused(checkout: Checkout) -> None:
    """A lakehouse stack has no Kafka, so the recipe refuses before the run empties a lake."""
    (checkout.stubs / "on-db").write_text("srdp-postgres\nsrdp-kafka-connect\n")

    result = checkout.run()

    assert result.returncode == 2
    assert "srdp-kafka does not run on the network srdp-db" in result.stderr
    assert "SRDP_STACK_PROFILE" in result.stderr
    assert checkout.calls(" run ") == []


@pytest.mark.parametrize(("lake_format", "shown"), [("iceberg", "'iceberg'"), ("", "''")])
def test_stack_on_another_format_is_refused(checkout: Checkout, lake_format: str, shown: str) -> None:
    """A code server that is not on DuckLake stops the recipe, with the value that it has."""
    (checkout.stubs / "lake-format").write_text(f"{lake_format}\n")

    result = checkout.run()

    assert result.returncode == 2
    assert f"srdp-dagster-code-hr runs with LAKE_FORMAT={shown}" in result.stderr
    assert "LAKE_FORMAT=ducklake" in result.stderr
    assert checkout.calls(" run ") == []


@pytest.mark.parametrize("answer", ["on-network", "on-db", "lake-format"])
def test_docker_error_is_no_refusal(checkout: Checkout, answer: str) -> None:
    """When docker cannot answer, the recipe stops without a claim about the stack."""
    (checkout.stubs / answer).unlink()

    result = checkout.run()

    assert result.returncode not in {0, 2}
    assert "does not run" not in result.stderr
    assert "runs with" not in result.stderr
    assert checkout.calls(" run ") == []


def test_difference_keeps_the_report(checkout: Checkout) -> None:
    """A failed comparison passes on its exit code, and its report is still shown and kept."""
    (checkout.stubs / "run-code").write_text("1\n")

    result = checkout.run()

    assert result.returncode == 1
    assert REPORT in result.stdout
    assert len(checkout.reports()) == 1
    assert len(checkout.calls("rm ")) == 1


@pytest.mark.parametrize("report", ["written", "missing"])
def test_code_2_of_the_run_becomes_1(checkout: Checkout, report: str) -> None:
    """Code 2 of pytest can come after the lake is empty, and 2 of the recipe means that nothing was emptied."""
    (checkout.stubs / "run-code").write_text("2\n")
    if report == "missing":
        (checkout.stubs / "report.md").unlink()

    result = checkout.run()

    assert result.returncode == 1
    assert len(checkout.calls(" run ")) == 1


@pytest.mark.parametrize("code", ["0", "3"])
def test_run_without_report_fails(checkout: Checkout, code: str) -> None:
    """Without a report the recipe fails, also when the run itself ended with 0."""
    (checkout.stubs / "report.md").unlink()
    (checkout.stubs / "run-code").write_text(f"{code}\n")

    result = checkout.run()

    assert result.returncode == max(int(code), 1)
    assert "before it wrote a report" in result.stderr
    assert checkout.reports() == []
