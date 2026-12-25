# SPDX-License-Identifier: MPL-2.0
"""Render the Beelink stack with the comparison overlay and check who reaches Lakekeeper and what `parity` gets."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.deploy.test_compose import COMPOSE_FILE, render_project
from tests.deploy.test_compose_beelink import PLATFORM_REQUIRED_ENV, beelink_files, unlabelled_mounts
from tests.deploy.test_compose_iceberg import CLIENTS, ICEBERG_ENV, LAKEKEEPER_SERVICES

from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup import lakekeeper as lakekeeper_init
from srdp.setup.lake_locations import LakeLocations, check_lake_locations
from srdp.setup.lakekeeper import LakekeeperInitSettings, LakekeeperSetup, check_authz_backend

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker compose")

OVERLAY_FILE = COMPOSE_FILE.parent / "docker-compose.lake-compare.yml"
NETWORK = "lake-compare"
WAREHOUSE = "lake-compare"
# Each secret of the stack with a value of its own, so a test can tell which service holds it.
SECRETS = {
    name: f"synthetic-{name}".lower()
    for name in (
        *(name for name in (*PLATFORM_REQUIRED_ENV, *ICEBERG_ENV) if "PASSWORD" in name or "SECRET" in name),
        "DAGSTER_POSTGRESQL_PASSWORD",
        "DUCKLAKE_PG_READER_PASSWORD",
        "DUCKLAKE_PG_WRITER_PASSWORD",
        "DUCKLAKE_S3_READER_SECRET",
        "DUCKLAKE_S3_WRITER_SECRET",
    )
}
# The stack stays on DuckLake, and the backend comes from the overlay itself.
COMPARE_ENV = {**PLATFORM_REQUIRED_ENV, **ICEBERG_ENV, **SECRETS, "LAKE_FORMAT": "ducklake"}
# The only secrets that a comparison run needs.
PARITY_SECRETS = {
    "DUCKLAKE_PG_WRITER_PASSWORD",
    "DUCKLAKE_S3_WRITER_SECRET",
    "ICEBERG_S3_WRITER_SECRET",
    "HR_SOURCE_PASSWORD",
    "KAFKA_CDC_READER_PASSWORD",
}
DOCKERFILE = Path(__file__).resolve().parents[2] / "projects" / "hr" / "Dockerfile"
Services = dict[str, Any]


@pytest.fixture(autouse=True)
def _own_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the variables of the host out of each render."""
    for name in (*COMPARE_ENV, "LAKEKEEPER_AUTHZ_BACKEND", "ICEBERG_S3_PREFIX", "DUCKLAKE_STORAGE_BACKEND"):
        monkeypatch.delenv(name, raising=False)


def render(tmp_path: Path, *profiles: str, **env: str) -> Services:
    """Return the services of the Beelink stack with the overlay loaded last."""
    files = (*beelink_files(), OVERLAY_FILE)
    return render_project(tmp_path, {**COMPARE_ENV, **env}, *profiles, files=files)["services"]


@pytest.fixture
def compare(tmp_path: Path) -> Services:
    """The stack with the overlay and the one-off service of the comparison."""
    return render(tmp_path, "iceberg", "s3", "parity")


def use_env(monkeypatch: pytest.MonkeyPatch, service: dict[str, Any]) -> None:
    """Give this process the environment of a service."""
    for name, value in service["environment"].items():
        monkeypatch.setenv(name, str(value))


def members(services: Services) -> set[str]:
    """Return the services on the network of the comparison."""
    return {name for name, service in services.items() if NETWORK in (service.get("networks") or {})}


def test_compare_overlay_hides_lakekeeper_from_apps(compare: Services) -> None:
    """Lakekeeper and OpenFGA are on lake-compare alone, with only their database, their storage and parity."""
    assert members(compare) == LAKEKEEPER_SERVICES | {"postgres", "garage", "parity"}
    for name in LAKEKEEPER_SERVICES:
        assert set(compare[name]["networks"]) == {NETWORK}, name
        assert not compare[name].get("ports"), name
    assert set(compare["parity"]["networks"]) == {"db", NETWORK}
    for name in ("postgres", "garage"):
        assert "db" in compare[name]["networks"], name


def test_lakekeeper_checks_no_token(compare: Services) -> None:
    """Lakekeeper has no issuer, and lakekeeper-init and parity send no login."""
    assert not [name for name in compare["lakekeeper"]["environment"] if "OPENID" in name]
    for name in ("lakekeeper-init", "parity"):
        assert compare[name]["environment"]["ICEBERG_AUTHORIZATION"] == "false", name


def test_every_part_runs_on_allowall(compare: Services) -> None:
    """Setup judges the backend that Lakekeeper runs with, and refuses it while srdp.toml asks for authorization."""
    for name in ("lakekeeper-migrate", "lakekeeper"):
        assert compare[name]["environment"]["LAKEKEEPER__AUTHZ_BACKEND"] == "allowall", name
    for name in ("srdp-setup", "lakekeeper-init"):
        assert compare[name]["environment"]["LAKEKEEPER_AUTHZ_BACKEND"] == "allowall", name

    backend = compare["srdp-setup"]["environment"]["LAKEKEEPER_AUTHZ_BACKEND"]
    with pytest.raises(ValueError, match="authorization is true"):
        check_authz_backend(LakekeeperSetup(authorization=True), backend)


def test_stack_stays_on_ducklake(compare: Services) -> None:
    """Setup and each client of the lake keep DuckLake, and only parity reads the comparison warehouse."""
    for name in ("srdp-setup", *CLIENTS):
        assert compare[name]["environment"]["LAKE_FORMAT"] == "ducklake", name
    users = {n for n, s in compare.items() if (s.get("environment") or {}).get("ICEBERG_WAREHOUSE") == WAREHOUSE}
    assert users == {"lakekeeper-init", "parity"}


def test_init_makes_the_warehouse_of_parity(compare: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    """lakekeeper-init and parity name one warehouse at one place, which is not that of the stack on Iceberg."""
    use_env(monkeypatch, compare["parity"])
    parity, parity_s3 = IcebergSettings(), IcebergS3Settings()
    use_env(monkeypatch, compare["lakekeeper-init"])
    init, init_s3 = LakekeeperInitSettings(), IcebergS3Settings()

    assert (init.lakekeeper.warehouse, parity.warehouse) == (WAREHOUSE, WAREHOUSE)
    assert (init_s3.bucket, init_s3.prefix) == (parity_s3.bucket, parity_s3.prefix) == ("iceberg", WAREHOUSE)
    assert parity_s3.key_id == ICEBERG_ENV["ICEBERG_S3_WRITER_KEY_ID"]
    assert parity.catalog_url == "http://lakekeeper:8181/catalog"
    assert (parity.authorization, parity.client_id, parity.ca_cert_file) == (False, None, None)


def test_setup_judges_the_place_of_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """srdp-setup refuses a DuckLake location that holds the comparison warehouse."""
    shared = {"DUCKLAKE_STORAGE_BACKEND": "s3", "DUCKLAKE_S3_BUCKET": "iceberg", "DUCKLAKE_S3_PREFIX": WAREHOUSE}
    use_env(monkeypatch, render(tmp_path, "iceberg", "s3", **shared)["srdp-setup"])

    with pytest.raises(ValueError, match="another bucket or prefix"):
        check_lake_locations(LakeLocations())


def test_parity_never_starts_with_the_stack(tmp_path: Path) -> None:
    """The profiles of the comparison stack do not start parity, because it empties the lake."""
    assert "parity" not in render(tmp_path, "iceberg", "s3")


def test_parity_gets_only_its_secrets(compare: Services) -> None:
    """Parity holds the writers of both lakes and the two sources, and no ODS, event or Dagster password."""
    text = json.dumps(compare["parity"])
    held = {name for name, value in SECRETS.items() if value in text}
    assert held == PARITY_SECRETS
    names = {
        name for name in compare["parity"]["environment"] if name.startswith(("ODS_", "GOLD_", "UC3_", "DAGSTER_"))
    }
    assert names == set()


def test_parity_reads_the_sources_of_the_stack(compare: Services) -> None:
    """Parity uses the source database, the topics and the DuckLake volume of the code server."""
    code, parity = compare["dagster-code-hr"], compare["parity"]
    shared = ("HR_SOURCE_DSN", "HR_CDC_BOOTSTRAP_SERVERS", "HR_CDC_USERNAME", "HR_CDC_PASSWORD")
    ducklake = [name for name in code["environment"] if name.startswith("DUCKLAKE_")]
    assert ducklake
    for name in (*shared, *ducklake):
        assert parity["environment"][name] == code["environment"][name], name
    volumes = {mount["target"]: mount.get("source") for mount in parity["volumes"]}
    assert volumes["/data/ducklake"] == "ducklake-data"
    assert "/var/lib/dlt" not in volumes


def test_parity_runs_hardened_under_podman(compare: Services) -> None:
    """Parity runs read-only and without capabilities, with the mounts that rootless Podman accepts."""
    parity = compare["parity"]
    assert parity["read_only"] is True
    assert parity["cap_drop"] == ["ALL"]
    assert parity["security_opt"] == ["no-new-privileges:true"]
    assert not parity.get("ports")
    assert "container_name" not in parity
    assert not [mount for mount in parity["tmpfs"] if "uid=" in mount or "gid=" in mount]
    assert "/home/nonroot:mode=1777" in parity["tmpfs"]
    assert not unlabelled_mounts(compare)


def test_lakekeeper_settings_accept_the_overlay(compare: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    """lakekeeper-init accepts its settings, once srdp.toml turns authorization off."""
    use_env(monkeypatch, compare["lakekeeper-init"])
    settings = LakekeeperInitSettings()
    # Only srdp.toml can hold this value, and /etc/srdp/srdp.toml does not exist here.
    off = settings.lakekeeper.model_copy(update={"authorization": False, "url": "http://lakekeeper:8181"})

    lakekeeper_init._check_init(settings.model_copy(update={"lakekeeper": off}), IcebergSettings())


def test_parity_default_format_is_unset(compare: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    """Parity runs both formats, so its environment does not choose Iceberg."""
    use_env(monkeypatch, compare["parity"])
    assert LakeSettings().format == "ducklake"


def stage(name: str) -> str:
    """Return the instructions of one stage of the image, with each continued line joined."""
    text = DOCKERFILE.read_text().replace("\\\n", " ")
    [body] = re.findall(rf"^FROM \S+ AS {name}\n(.*?)(?=^FROM |\Z)", text, re.MULTILINE | re.DOTALL)
    return body


def venv_extras(name: str) -> set[str]:
    """Return the extras of the venv that a stage copies from its builder."""
    [builder] = re.findall(r"^COPY --from=(\S+) /app/\.venv ", stage(name), re.MULTILINE)
    [sync] = re.findall(r"^RUN uv sync (.*)$", stage(builder), re.MULTILINE)
    return set(re.findall(r"--extra (\S+)", sync))


def test_parity_shows_only_short_tracebacks(compare: Services) -> None:
    """A long traceback shows function arguments, such as the DSN of the source with its password."""
    [command] = re.findall(r"^CMD (.*)$", stage("parity"), re.MULTILINE)

    assert [part for part in json.loads(command) if part.startswith(("--tb", "-l", "--showlocals"))] == ["--tb=short"]
    assert compare["parity"].get("command") is None
    assert compare["parity"].get("entrypoint") is None


def test_parity_image_has_the_runtime_extras() -> None:
    """The comparison runs the assets of the code server, so it needs at least the same extras."""
    runtime = venv_extras("runtime")

    assert "ducklake" in runtime
    assert runtime <= venv_extras("parity")


def test_default_image_is_the_code_server() -> None:
    """The release workflow builds without a target, so the last stage is the runtime stage and adds nothing."""
    instructions = [line for line in DOCKERFILE.read_text().splitlines() if line and not line.startswith("#")]

    assert instructions[-1] == "FROM runtime"
    assert "etl.definitions" in stage("runtime")
