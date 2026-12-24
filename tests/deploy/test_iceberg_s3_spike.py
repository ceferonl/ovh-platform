"""Tests for the Compose project of the Iceberg on S3 spike (#369)."""

from pathlib import Path

import pytest
import yaml

SPIKE_DIR = Path(__file__).resolve().parents[2] / "spikes" / "iceberg-s3"
CHECKSUM_VARIABLES = ("AWS_REQUEST_CHECKSUM_CALCULATION", "AWS_RESPONSE_CHECKSUM_VALIDATION")
ENGINE_SERVICES = ("trino", "jobmanager", "taskmanager", "sql-gateway", "runner")


def read(name: str) -> str:
    """Return the text of a file of the spike."""
    return (SPIKE_DIR / name).read_text()


def compose() -> dict:
    """Return the parsed Compose file of the spike."""
    return yaml.safe_load(read("compose.yml"))


def test_compose_is_a_separate_project() -> None:
    """The project has its own name, publishes no port and joins no external network."""
    parsed = compose()
    assert parsed["name"] == "srdp-iceberg-s3-spike"
    assert not [name for name, service in parsed["services"].items() if "ports" in service]
    assert "networks" not in parsed


@pytest.mark.parametrize("service", ENGINE_SERVICES)
def test_checksum_variables_pass_through(service: str) -> None:
    """A null value passes the variable on only when it is set, so unset never becomes an empty string."""
    environment = compose()["services"][service]["environment"]
    for name in CHECKSUM_VARIABLES:
        assert name in environment
        assert environment[name] is None


def test_services_are_hardened() -> None:
    """Every service except the database forbids new privileges."""
    for name, service in compose()["services"].items():
        if name != "db":
            assert "no-new-privileges:true" in service.get("security_opt", []), name


def test_trino_uses_own_keys() -> None:
    """Trino takes no vended credentials and gets its checksum algorithm from the environment."""
    catalog = read("trino/catalog/iceberg.properties")
    assert "vended-credentials-enabled=false" in catalog
    assert "s3.checksum-algorithm=${ENV:ICEBERG_S3_SPIKE_TRINO_CHECKSUM}" in catalog


def test_no_reference_to_first_spike() -> None:
    """No file of the stack reads a variable of the spike of #94."""
    trino_files = [path for path in (SPIKE_DIR / "trino").rglob("*") if path.is_file()]
    assert trino_files
    for path in [SPIKE_DIR / "compose.yml", *trino_files]:
        assert "ICEBERG_SPIKE_" not in path.read_text(), path.name


def test_flink_image_has_no_kafka() -> None:
    """The Flink image holds the Iceberg jars without the CDC and lineage jars of #247."""
    dockerfile = read("flink/Dockerfile")
    assert "iceberg-aws-bundle-1.12.0.jar" in dockerfile
    assert "kafka" not in dockerfile.lower()
    assert "openlineage" not in dockerfile.lower()


@pytest.mark.parametrize("service", ["jobmanager", "taskmanager", "sql-gateway"])
def test_flink_finds_the_jobmanager(service: str) -> None:
    """Without the address the Flink image dials its own container ID, so no TaskManager registers."""
    assert compose()["services"][service]["environment"]["JOB_MANAGER_RPC_ADDRESS"] == "jobmanager"
