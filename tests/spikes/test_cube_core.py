# SPDX-License-Identifier: MPL-2.0
"""Spike #155: Cube Core as semantic layer on the HR tables."""

import logging
import os
import shutil
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

import pytest

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "spikes" / "cube-core" / "compose.yml"
SECRETS_FILE = Path.home() / ".config" / "srdp-hhs" / "cube-spike.secrets"
DOCKER = shutil.which("docker")
LOOPBACK = "127.0.0.1"
DEFAULT_ROUTE = "a1"
DEFAULT_REFERENCE_DATE = "2027-01-04"
MASK = "***"
FORBIDDEN_DATA_ROOT = "/tmp"  # noqa: S108
FTE_QUANTUM = Decimal("0.0001")
NO_FIGURES = (0, Decimal("0.0000"))


class UnitFigures(NamedTuple):
    """Headcount figures of one organisational unit."""

    active_employees: int
    total_fte: Decimal


def _secret_env() -> dict[str, str]:
    """Read the spike secret file into environment variables."""
    pairs = (line.split("=", 1) for line in SECRETS_FILE.read_text().splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def mask_secrets(text: str) -> str:
    """Replace every value of the secret file in the text by ***.

    Args:
        text: Output that may contain a secret.

    Returns:
        The text without any secret value.
    """
    for value in sorted(_secret_env().values(), key=len, reverse=True):
        if value:
            text = text.replace(value, MASK)
    return text


def compose(*args: str, env: Mapping[str, str] | None = None) -> str:
    """Run docker compose on the spike file and return stdout; fail the test on a non-zero exit.

    Args:
        *args: Arguments of docker compose.
        env: Extra environment variables, which win over the secrets.

    Returns:
        Standard output of the command.
    """
    defaults = {"CUBE_SPIKE_ROUTE": DEFAULT_ROUTE, "CUBE_SPIKE_REFERENCE_DATE": DEFAULT_REFERENCE_DATE}
    full_env = {**defaults, **os.environ, **_secret_env(), **(env or {})}
    result = subprocess.run(  # noqa: S603
        [DOCKER or "docker", "compose", "-f", str(COMPOSE_FILE), *args],
        capture_output=True, text=True, env=full_env, check=False,
    )  # fmt: skip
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


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Start the spike Postgres and remove the stack afterwards; yield the data directory."""
    if os.environ.get("SRDP_SPIKE_CUBE") != "1":
        pytest.skip("set SRDP_SPIKE_CUBE=1, see just spike-cube-test")
    if DOCKER is None:
        pytest.skip("needs the docker CLI")
    if not SECRETS_FILE.exists():
        pytest.skip(f"needs {SECRETS_FILE}, see just spike-cube-test")
    data_dir = tmp_path_factory.mktemp("cube-data")
    if data_dir.as_posix().startswith(FORBIDDEN_DATA_ROOT):
        pytest.fail(f"data directory {data_dir} is under /tmp, run through just spike-cube-test")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CUBE_SPIKE_DATA_DIR", str(data_dir))
        try:
            compose("up", "-d", "--wait", "postgres")
            yield data_dir
        finally:
            logger.info("removing the spike stack")
            compose("down", "-v", "--remove-orphans")


def to_fte(value: float | Decimal) -> Decimal:
    """Round an FTE value to four decimals.

    Args:
        value: FTE as a double from Cube or a Decimal from platinum.

    Returns:
        The value as a Decimal with four decimals.
    """
    return Decimal(str(value)).quantize(FTE_QUANTUM)


def _rounded(figures: UnitFigures) -> UnitFigures:
    return UnitFigures(figures.active_employees, to_fte(figures.total_fte))


def compare_figures(platinum: Mapping[str, UnitFigures], cube: Mapping[str, UnitFigures]) -> list[str]:
    """Compare Cube figures with platinum figures, exactly.

    A unit missing at Cube is correct only when platinum has no employees and no FTE.

    Args:
        platinum: Figures per unit from the platinum table.
        cube: Figures per unit from the Cube SQL API.

    Returns:
        One text per difference, empty when both sides are equal.
    """
    differences: list[str] = []
    for unit, raw in sorted(platinum.items()):
        expected = _rounded(raw)
        if unit not in cube:
            if expected != UnitFigures(*NO_FIGURES):
                differences.append(f"{unit}: missing at Cube, platinum has {expected}")
            continue
        actual = _rounded(cube[unit])
        if actual != expected:
            differences.append(f"{unit}: platinum {expected}, Cube {actual}")
    differences.extend(f"{unit}: only at Cube, {cube[unit]}" for unit in sorted(set(cube) - set(platinum)))
    return differences


def cube_rows(rows: Iterable[tuple[str, int, float]]) -> dict[str, UnitFigures]:
    """Turn SQL API rows into figures per unit.

    Args:
        rows: Tuples of unit, active employees and total FTE.

    Returns:
        Figures per unit, with the FTE rounded to four decimals.
    """
    return {unit: UnitFigures(count, to_fte(fte)) for unit, count, fte in rows}


def test_compare_equal_is_empty() -> None:
    """Equal figures on both sides give no difference."""
    same = {"OU1": UnitFigures(3, Decimal("2.5000"))}
    assert compare_figures(same, same) == []


def test_compare_flags_fte_diff() -> None:
    """A total_fte off by 0.0001 is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal("12.3000"))}
    cube = {"OU1": UnitFigures(3, Decimal("12.3001"))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_flags_count_diff() -> None:
    """A different active_employees is a difference."""
    platinum = {"OU1": UnitFigures(3, Decimal(1))}
    cube = {"OU1": UnitFigures(4, Decimal(1))}
    assert len(compare_figures(platinum, cube)) == 1


def test_compare_rounds_double() -> None:
    """A double sum like 0.1 + 0.2 equals 0.3000 after rounding."""
    platinum = {"OU1": UnitFigures(1, Decimal("0.3000"))}
    assert compare_figures(platinum, cube_rows([("OU1", 1, 0.1 + 0.2)])) == []


def test_compare_missing_zero_ok() -> None:
    """A unit missing at Cube is fine when platinum has 0 and 0."""
    assert compare_figures({"OU1": UnitFigures(0, Decimal(0))}, {}) == []


def test_compare_flags_missing_unit() -> None:
    """A unit missing at Cube with figures in platinum is a difference."""
    assert compare_figures({"OU1": UnitFigures(1, Decimal(1))}, {}) != []


def test_compare_flags_extra_unit() -> None:
    """A unit only at Cube is a difference."""
    assert compare_figures({}, {"OU9": UnitFigures(0, Decimal(0))}) != []


def test_postgres_only_on_loopback(stack: Path) -> None:
    """The spike Postgres is published on 127.0.0.1 only."""
    assert published_port("postgres", 5432) > 0
