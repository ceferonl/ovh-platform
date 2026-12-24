# SPDX-License-Identifier: MPL-2.0
"""Offline tests of the Qlik gateway script, no container starts."""

import importlib
import json
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
import yaml
from pydantic import SecretStr
from tests.deploy.test_pinning import ComposeLoader

REPO_ROOT = Path(__file__).resolve().parents[2]
CUBE_SPIKE = REPO_ROOT / "spikes" / "cube-core"
GATEWAY_SPIKE = REPO_ROOT / "spikes" / "qlik-gateway"
AGENT = "direct-access-agent-1"


def _load(name: str, directory: Path) -> ModuleType:
    """Import a spike module from its directory."""
    sys.path.insert(0, str(directory))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(directory))


figures = _load("figures", CUBE_SPIKE)
run = _load("run", GATEWAY_SPIKE)
UnitFigures = figures.UnitFigures


def _paths(qlik_compose: Path) -> "run.GatewayPaths":
    return run.GatewayPaths(repo_root=REPO_ROOT, qlik_compose=qlik_compose)


def _secrets() -> "run.CubeSpikeSecrets":
    return run.CubeSpikeSecrets(
        pg_user="spike",
        pg_password=SecretStr("dummy-pg"),
        pg_writer_password=SecretStr("dummy-writer"),
        pg_reader_password=SecretStr("dummy-reader"),
        api_secret=SecretStr("dummy-api"),
    )


def _account() -> "run.QlikAccount":
    return run.QlikAccount(sql_user="qlik", sql_password=SecretStr("dummy-qlik"))


def _override(name: str) -> dict[str, dict[str, object]]:
    text = (GATEWAY_SPIKE / name).read_text()
    return yaml.load(text, Loader=ComposeLoader)["services"]  # noqa: S506


def test_gateway_files_need_download(tmp_path: Path) -> None:
    """A missing Qlik compose file raises FileNotFoundError with its path."""
    with pytest.raises(FileNotFoundError, match=r"missing\.yml"):
        run.gateway_files(_paths(tmp_path / "missing.yml"))


def test_reference_root_is_total() -> None:
    """The total row holds the root figures, 186 employees and 143.2 FTE."""
    reference = run.reference_figures(figures.build_tables())
    assert reference[run.TOTAL_KEY] == UnitFigures(186, Decimal("143.2000"))
    assert len(reference) == 22


def test_employees_not_additive() -> None:
    """The sum of active employees over the units exceeds the total of 186."""
    reference = run.reference_figures(figures.build_tables())
    units = [f.active_employees for key, f in reference.items() if key != run.TOTAL_KEY]
    assert sum(units) > 186


def test_parse_psql_unit_and_total() -> None:
    """Three-column rows key by unit, a two-column row keys as total."""
    assert run.parse_psql("OU1,3,2.5\n") == {"OU1": UnitFigures(3, Decimal("2.5000"))}
    assert run.parse_psql("186,143.2\n") == {run.TOTAL_KEY: UnitFigures(186, Decimal("143.2000"))}


def test_render_marks_difference() -> None:
    """A different count gives nee in the Gelijk column for that row."""
    table = run.render_comparison({"OU1": UnitFigures(3, Decimal(1))}, {"OU1": UnitFigures(4, Decimal(1))})
    assert "| active_employees | OU1 | 3 | 4 | nee |" in table
    assert "| total_fte | OU1 | 1.0000 | 1.0000 | ja |" in table


def test_render_puts_total_last() -> None:
    """The total row comes after the unit rows."""
    same = {"OU1": UnitFigures(1, Decimal(1)), run.TOTAL_KEY: UnitFigures(1, Decimal(1))}
    last = run.render_comparison(same, same).strip().splitlines()[-1]
    assert f"| {run.TOTAL_KEY} |" in last


def test_closed_report_empty() -> None:
    """No container left reports the route as closed."""
    assert run.closed_report([]) == (True, "qlik route: closed, 0 containers in project srdp-qlik-gateway")


def test_closed_report_lists_names() -> None:
    """A remaining container reports open and names it."""
    ok, text = run.closed_report(["srdp-qlik-gateway-direct-access-agent-1"])
    assert not ok
    assert "direct-access-agent-1" in text


def test_context_repr_hides_secrets() -> None:
    """The repr of a context shows no password."""
    context = run.Context(
        paths=_paths(Path("qlik.yml")),
        env={"PGPASSWORD": "dummy-pg"},
        secret_values=["dummy-pg"],
        secrets=_secrets(),
        account=_account(),
    )
    assert "dummy-" not in repr(context)


def test_run_masked_hides_secret() -> None:
    """A failing command shows *** instead of the secret in stderr."""
    with pytest.raises(subprocess.CalledProcessError) as caught:
        run.run_masked(["sh", "-c", "echo s3cret >&2; exit 3"], {}, ["s3cret"])
    assert "s3cret" not in str(caught.value.stderr)
    assert "***" in str(caught.value.stderr)


def test_run_masked_passes_env() -> None:
    """The command sees the extra variables and keeps PATH."""
    assert run.run_masked(["sh", "-c", "echo $FOO"], {"FOO": "bar"}, []).strip() == "bar"


def test_compose_env_uses_qlik_user() -> None:
    """The Cube SQL user is the Qlik account, on route b."""
    env = run.compose_env(_secrets(), _account(), _paths(Path("unused.yml")))
    assert (env["CUBE_SPIKE_SQL_USER"], env["CUBE_SPIKE_ROUTE"]) == ("qlik", "b")
    assert env["CUBE_SPIKE_DATA_DIR"] == str(REPO_ROOT / ".data" / "qlik-gateway")


def test_gateway_publishes_no_port() -> None:
    """The gateway override resets ports and puts every gateway service on network spike."""
    services = _override("gateway.override.yml")
    assert set(services) == {AGENT, "dcaas-dg-1"}
    for service in services.values():
        assert service["ports"] == []
        assert service["networks"] == ["spike"]
        assert "@sha256:" in str(service["image"])
    environment = services[AGENT]["environment"]
    assert isinstance(environment, dict)
    assert environment["ALLOW_SOURCES"] == "cube"


def test_gateway_shares_selinux_level() -> None:
    """Both gateway services use the same fixed SELinux level, so they can read their shared volumes."""
    levels = [
        [option for option in service["security_opt"] if option.startswith("label=level:")]
        for service in _override("gateway.override.yml").values()
    ]
    assert levels == [["label=level:s0:c306,c317"]] * 2


def test_agent_tmp_starts_empty() -> None:
    """The agent gets an empty /tmp, without the root-owned files of its image."""
    assert _override("gateway.override.yml")[AGENT]["tmpfs"] == ["/tmp:notmpcopyup"]  # noqa: S108


def test_gateway_merged_config() -> None:
    """Merged with the Qlik file, every override service exists and no port is published."""
    paths = run.GatewayPaths(repo_root=REPO_ROOT, qlik_compose=run.default_qlik_compose())
    docker = shutil.which("docker")
    if docker is None or not paths.qlik_compose.exists():
        pytest.skip("needs the docker CLI and the Qlik compose file, see #317")
    env = run.compose_env(_secrets(), _account(), paths)
    files = [arg for path in run.gateway_files(paths) for arg in ("-f", str(path))]
    output = run.run_masked([docker, "compose", "-p", run.PROJECT, *files, "config", "--format", "json"], env, [])
    merged = json.loads(output)["services"]
    override = _override("gateway.override.yml")
    assert set(merged) - {"postgres", "cube"} == set(override)
    for name in override:
        assert merged[name].get("image")
        assert list(merged[name]["networks"]) == ["spike"]
    assert [name for name, service in merged.items() if service.get("ports")] == ["postgres"]


def test_cube_publishes_no_port() -> None:
    """The cube override resets the ports of service cube."""
    assert _override("cube.override.yml")["cube"]["ports"] == []
