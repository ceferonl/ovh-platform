# SPDX-License-Identifier: MPL-2.0
"""Static checks of the data catalog spike (#168): the Compose file and the just recipes."""

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "datacatalogus" / "compose.yml"
JUSTFILE = REPO_ROOT / "Justfile"


def compose() -> dict:
    """Load the Compose file of the spike."""
    return yaml.safe_load(COMPOSE.read_text())


def recipe(name: str) -> str:
    """Return the text of a just recipe, from its header to the first empty line."""
    match = re.search(rf"^{re.escape(name)}[ :].*?(?=\n\s*\n|\Z)", JUSTFILE.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"recipe {name} not found"
    return match[0]


def test_compose_project_is_separate() -> None:
    """The spike runs as its own Compose project, apart from the demo stack."""
    assert compose()["name"] == "srdp-catalog-spike"


def test_compose_publishes_no_ports() -> None:
    """No spike service publishes a host port."""
    assert [n for n, s in compose()["services"].items() if "ports" in s] == []


def test_services_set_no_new_privileges() -> None:
    """Every spike service runs with no-new-privileges."""
    services = compose()["services"].values()
    assert all("no-new-privileges:true" in s.get("security_opt", []) for s in services)


def test_images_pinned_by_digest() -> None:
    """Every image of the spike carries a digest."""
    services = compose()["services"].items()
    assert [n for n, s in services if "image" in s and "@sha256:" not in s["image"]] == []


def test_compose_uses_no_demo_files() -> None:
    """No service extends or mounts a file of the demo stack."""
    text = COMPOSE.read_text()
    assert "deploy/docker" not in text
    assert "config/traefik" not in text
    assert "extends" not in text


def test_run_starts_from_fresh_install() -> None:
    """spike-catalog-run removes the volumes of an earlier run before it starts."""
    body = recipe("spike-catalog-run")
    assert "--profile openmetadata --profile datahub --profile run down -v --remove-orphans" in body


def test_run_rejects_unknown_catalog() -> None:
    """spike-catalog-run exits with 2 for a catalog other than the two names."""
    assert 'echo "catalog must be openmetadata or datahub" >&2; exit 2' in recipe("spike-catalog-run")


def test_down_removes_volumes_and_secret() -> None:
    """spike-catalog-down removes the volumes and the secret file."""
    body = recipe("spike-catalog-down")
    assert "down -v --remove-orphans" in body
    assert "rm -f" in body


def test_down_keeps_logs_and_exports() -> None:
    """spike-catalog-down removes .data/catalog-spike/run and never .data/catalog-spike/out."""
    body = recipe("spike-catalog-down")
    assert ".data/catalog-spike/run" in body
    assert ".data/catalog-spike/out" not in body


def test_compose_shares_no_names() -> None:
    """No service sets container_name, and no network or volume sets an explicit name."""
    spec = compose()
    assert [n for n, s in spec["services"].items() if "container_name" in s] == []
    assert [n for n, v in (spec.get("networks") or {}).items() if v and "name" in v] == []
    assert [n for n, v in (spec.get("volumes") or {}).items() if v and "name" in v] == []


def test_dagster_and_runner_mount_out() -> None:
    """Both dagster and runner mount the host folder .data/catalog-spike/out on /out."""
    services = compose()["services"]
    assert all(any(str(v).endswith(":/out") for v in services[n]["volumes"]) for n in ("dagster", "runner"))


def test_run_calls_om_ingest_and_mutation() -> None:
    """The run recipe registers OpenMetadata tables and mutates the source between the runner phases."""
    body = recipe("spike-catalog-run")
    assert body.count("run --rm dagster -m om_ingest") == 2
    assert "run --rm dagster -m seed mutate-fte" in body
    chain, edit, compare = (body.index(f"run {{{{catalog}}}} {phase}") for phase in ("chain", "edit", "compare"))
    assert chain < edit < compare


def test_dagster_starts_only_on_request() -> None:
    """Dagster has its own profile, so a catalog profile start leaves it out."""
    assert compose()["services"]["dagster"]["profiles"] == ["dagster"]


def test_run_starts_dagster_with_its_profile() -> None:
    """Every dagster call of the run recipe passes the dagster profile."""
    body = recipe("spike-catalog-run")
    assert 'dagster=("${compose[@]}" --profile dagster)' in body
    assert '"${compose[@]}" run --rm dagster' not in body
    assert '"${compose[@]}" up -d --wait dagster' not in body
