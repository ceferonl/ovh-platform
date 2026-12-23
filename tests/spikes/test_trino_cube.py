# SPDX-License-Identifier: MPL-2.0
"""Spike #226: Cube on Trino, with the HR tables as Iceberg in Lakekeeper."""

import logging
import os
import shutil
import subprocess
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

import pytest
from pydantic import BaseModel, SecretStr

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "spikes" / "trino-cube" / "compose.yml"
SECRETS_DIR = Path.home() / ".config" / "srdp-hhs"
SECRETS_FILE = SECRETS_DIR / "trino-spike.secrets"
OVH_SECRETS_FILE = SECRETS_DIR / "iceberg-spike.secrets"
OVH_TFSTATE_FILE = SECRETS_DIR / "ovhcloud-iceberg-spike.tfstate"
DOCKER = shutil.which("docker")
LOOPBACK = "127.0.0.1"
MASK = "***"
DEFAULT_TRINO_IMAGE = "dhi.io/trino:484-compat@sha256:31919c97029e3910368d3dd1f3818de545659ecfb3ffad69c6e946a6d77c4a6e"
TRINO_IMAGE_BEFORE = (
    "docker.io/trinodb/trino:479@sha256:6af989b0846d5cc48d8b4aa4e46036cd0d766910b671e076bf756e19ff6fcd58"
)
LOCAL = "local"
OVH = "ovh"
TARGETS = frozenset({LOCAL, OVH})
LOCAL_BUCKET = "trino-spike"
LOCAL_ENDPOINT_IN_STACK = "http://silo:9000"
LOCAL_REGION = "local-01"
SILO_PORT = 9000
WAREHOUSE_PREFIX = "trino-spike"
# Suffix of ICEBERG_SPIKE_S3_<suffix> in the secret file of #94, and the tfstate output of the same key.
OVH_KEYS: dict[str, str] = {
    "BUCKET": "bucket",
    "ENDPOINT": "s3_endpoint",
    "REGION": "s3_region",
    "ACCESS_KEY_ID": "access_key_id",
    "SECRET_ACCESS_KEY": "secret_access_key",
}
TARGET_SECRET_KEYS = ("TRINO_SPIKE_S3_ACCESS_KEY_ID", "TRINO_SPIKE_S3_SECRET_ACCESS_KEY")


class Target(NamedTuple):
    """S3 location and keys of one storage target."""

    name: str
    endpoint_in_stack: str
    endpoint_on_host: str
    region: str
    bucket: str
    access_key_id: SecretStr
    secret_access_key: SecretStr


class TfOutput(BaseModel):
    """One output of an OpenTofu state file."""

    value: str


class TfState(BaseModel):
    """The outputs of an OpenTofu state file."""

    outputs: dict[str, TfOutput] = {}


def read_env_file(path: Path) -> dict[str, str]:
    """Read a file of KEY=value lines.

    Args:
        path: The file; a missing file gives no keys.

    Returns:
        Every key with its value.
    """
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def mask_secrets(text: str) -> str:
    """Replace every value of the spike secret file and the S3 keys of the active target by ***.

    The fixture ``stack`` puts the S3 keys of the active target in the environment.

    Args:
        text: Output that may contain a secret.

    Returns:
        The text without any secret value.
    """
    target_secrets = [os.environ.get(key, "") for key in TARGET_SECRET_KEYS]
    for value in sorted([*read_env_file(SECRETS_FILE).values(), *target_secrets], key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def read_ovh_keys() -> dict[str, str]:
    """Read the five S3 keys of the OVHcloud bucket of #94, from its secret file or else from its tfstate.

    Returns:
        Every key suffix with its value.

    Raises:
        LookupError: If a key is in neither file; the message names only the keys.
    """
    secrets = read_env_file(OVH_SECRETS_FILE)
    outputs = TfState.model_validate_json(OVH_TFSTATE_FILE.read_text()).outputs if OVH_TFSTATE_FILE.exists() else {}
    keys: dict[str, str] = {}
    for suffix, output in OVH_KEYS.items():
        fallback = outputs.get(output)
        keys[suffix] = secrets.get(f"ICEBERG_SPIKE_S3_{suffix}") or (fallback.value if fallback else "")
    missing = [f"ICEBERG_SPIKE_S3_{suffix}" for suffix, value in keys.items() if not value]
    if missing:
        msg = f"missing in {OVH_SECRETS_FILE} and {OVH_TFSTATE_FILE}: {', '.join(missing)}"
        raise LookupError(msg)
    return keys


def read_target(name: str) -> Target:
    """Read the storage target.

    The local target has no host endpoint yet; the fixture ``stack`` adds it after the start.

    Args:
        name: ``local`` (silo in the stack) or ``ovh`` (the bucket of #94).

    Returns:
        The target.

    Raises:
        ValueError: If the name is unknown.
    """
    if name == LOCAL:
        secrets = read_env_file(SECRETS_FILE)
        return Target(
            name=LOCAL,
            endpoint_in_stack=LOCAL_ENDPOINT_IN_STACK,
            endpoint_on_host="",
            region=LOCAL_REGION,
            bucket=LOCAL_BUCKET,
            access_key_id=SecretStr(secrets["TRINO_SPIKE_LOCAL_S3_ACCESS_KEY_ID"]),
            secret_access_key=SecretStr(secrets["TRINO_SPIKE_LOCAL_S3_SECRET_ACCESS_KEY"]),
        )
    if name == OVH:
        keys = read_ovh_keys()
        return Target(
            name=OVH,
            endpoint_in_stack=keys["ENDPOINT"],
            endpoint_on_host=keys["ENDPOINT"],
            region=keys["REGION"],
            bucket=keys["BUCKET"],
            access_key_id=SecretStr(keys["ACCESS_KEY_ID"]),
            secret_access_key=SecretStr(keys["SECRET_ACCESS_KEY"]),
        )
    msg = f"unknown target {name!r}, expected local or ovh"
    raise ValueError(msg)


def warehouse_name(target: Target) -> str:
    """Return the Lakekeeper warehouse of the target.

    Args:
        target: The storage target.

    Returns:
        ``trino-spike-<target>``.
    """
    return f"{WAREHOUSE_PREFIX}-{target.name}"


def target_env(target: Target) -> dict[str, str]:
    """Return the environment of the stack for the target.

    Args:
        target: The storage target.

    Returns:
        The five ``TRINO_SPIKE_S3_*`` variables and ``TRINO_SPIKE_WAREHOUSE``.
    """
    return {
        "TRINO_SPIKE_S3_BUCKET": target.bucket,
        "TRINO_SPIKE_S3_ENDPOINT": target.endpoint_in_stack,
        "TRINO_SPIKE_S3_REGION": target.region,
        "TRINO_SPIKE_S3_ACCESS_KEY_ID": target.access_key_id.get_secret_value(),
        "TRINO_SPIKE_S3_SECRET_ACCESS_KEY": target.secret_access_key.get_secret_value(),
        "TRINO_SPIKE_WAREHOUSE": warehouse_name(target),
    }


def run_compose(*args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run docker compose on the spike file and return the result, also on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        The finished process with its exit code, stdout and stderr.
    """
    full_env = {**os.environ, **read_env_file(SECRETS_FILE), **(env or {})}
    return subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), *args],
        capture_output=True, text=True, env=full_env, check=False,
    )  # fmt: skip


def compose(*args: str, env: Mapping[str, str] | None = None) -> str:
    """Run docker compose on the spike file and return stdout; fail the test on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        Standard output of the command.
    """
    result = run_compose(*args, env=env)
    if result.returncode != 0:
        detail = mask_secrets(result.stderr.strip())
        pytest.fail(f"docker compose {' '.join(args)} exited {result.returncode}: {detail}")
    return result.stdout


def published_port(service: str, port: int) -> int:
    """Return the host port of a published container port, which must be on loopback.

    Args:
        service: Compose service name.
        port: Container port.

    Returns:
        The host port number.
    """
    host, _, number = compose("port", service, str(port)).strip().rpartition(":")
    assert host == LOOPBACK, f"{service}:{port} is published on {host}, not on {LOOPBACK}"
    return int(number)


def trino_sql(query: str) -> list[list[str]]:
    """Run a query with the Trino CLI in the coordinator.

    Args:
        query: The SQL statement.

    Returns:
        Each output row, split on commas.

    Raises:
        AssertionError: If the CLI exits non-zero; the message holds the masked stderr.
    """
    result = run_compose("exec", "-T", "trino", "trino", "--output-format", "CSV_UNQUOTED", "--execute", query)
    if result.returncode != 0:
        msg = f"trino exited {result.returncode}: {mask_secrets(result.stderr.strip())}"
        raise AssertionError(msg)
    return [line.split(",") for line in result.stdout.splitlines()]


@pytest.fixture(scope="module")
def stack() -> Iterator[Target]:
    """Start the spike stack for the target in TRINO_SPIKE_TARGET and remove it afterwards; yield the target."""
    if os.environ.get("SRDP_SPIKE_TRINO") != "1":
        pytest.skip("set SRDP_SPIKE_TRINO=1, see just spike-trino-test")
    if DOCKER is None:
        pytest.skip("needs the docker CLI")
    if not SECRETS_FILE.exists():
        pytest.skip(f"needs {SECRETS_FILE}, see just spike-trino-test")
    name = os.environ.get("TRINO_SPIKE_TARGET", "")
    if name not in TARGETS:
        pytest.fail(f"set TRINO_SPIKE_TARGET to local or ovh, got {name!r}")
    target = read_target(name)
    profiles = ("--profile", LOCAL) if name == LOCAL else ()
    with pytest.MonkeyPatch.context() as patch:
        for key, value in target_env(target).items():
            patch.setenv(key, value)
        try:
            compose(*profiles, "up", "-d", "--wait")
            if name == LOCAL:
                endpoint_on_host = f"http://{LOOPBACK}:{published_port('silo', SILO_PORT)}"
                target = target._replace(endpoint_on_host=endpoint_on_host)
            yield target
        finally:
            logger.info("removing the spike stack")
            compose("--profile", LOCAL, "--profile", "clean", "down", "-v", "--remove-orphans")


def test_default_image_is_compose_default() -> None:
    """DEFAULT_TRINO_IMAGE is the default of TRINO_SPIKE_IMAGE in compose.yml."""
    assert f"${{TRINO_SPIKE_IMAGE:-{DEFAULT_TRINO_IMAGE}}}" in COMPOSE_FILE.read_text()


def test_ports_only_on_loopback(stack: Target) -> None:
    """Lakekeeper, Trino and the Cube SQL API publish only on 127.0.0.1."""
    for service, port in (("lakekeeper", 8181), ("trino", 8080), ("cube", 15432)):
        assert published_port(service, port) > 0
