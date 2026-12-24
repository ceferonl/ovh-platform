"""Check that every image points both lake formats at its baked DuckDB extensions."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILES = [
    "deploy/docker/srdp-setup.Dockerfile",
    "projects/cbs-example/Dockerfile",
    "projects/cbs-example/api/Dockerfile",
    "projects/cbs-example/notebooks/Dockerfile",
    "projects/cbs-example/streamlit/Dockerfile",
    "projects/hr/Dockerfile",
    "projects/hr/api/Dockerfile",
    "projects/hr/report/Dockerfile",
    "services/duckdb-ui/Dockerfile",
]


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_both_formats_use_baked_extensions(dockerfile: str) -> None:
    """A format without its variable downloads extensions when the container starts."""
    text = (REPO_ROOT / dockerfile).read_text()

    directories = dict(re.findall(r"(DUCKLAKE|ICEBERG)_EXTENSION_DIRECTORY=(\S+)", text))

    assert directories == {"DUCKLAKE": "/opt/duckdb/extensions", "ICEBERG": "/opt/duckdb/extensions"}
