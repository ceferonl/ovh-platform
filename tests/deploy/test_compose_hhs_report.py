# SPDX-License-Identifier: MPL-2.0
"""Check that the HHs overlay swaps the streamlit image for the HR report dashboard."""

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
HHS_COMPOSE = REPO_ROOT / "deploy" / "docker" / "docker-compose.hhs.yml"
REPORT_DOCKERFILE = REPO_ROOT / "projects" / "hhs-hr" / "report" / "Dockerfile"


def hhs_services() -> dict[str, Any]:
    """Load the services of the HHs overlay without interpolating it."""
    return yaml.safe_load(HHS_COMPOSE.read_text())["services"]


def test_streamlit_uses_the_hhs_report_image() -> None:
    """The HHs overlay builds streamlit from projects/hhs-hr/report/Dockerfile."""
    streamlit = hhs_services()["streamlit"]
    assert streamlit["build"]["dockerfile"] == "projects/hhs-hr/report/Dockerfile"
    assert streamlit["image"].endswith("/srdp-hhs-streamlit:${SRDP_VERSION:-dev}")


def test_streamlit_overlay_keeps_the_reader_role() -> None:
    """The overlay sets no DUCKLAKE_PG_* or S3 writer key, so the base reader env stays."""
    env = hhs_services()["streamlit"].get("environment", {})
    assert not {k for k in env if k.startswith(("DUCKLAKE_", "POSTGRES"))}


def test_report_dockerfile_installs_no_dev_group() -> None:
    """The Dockerfile syncs --no-dev with --extra ducklake --group streamlit and no --all-extras."""
    text = REPORT_DOCKERFILE.read_text()
    assert "uv sync --locked --no-dev --no-editable --extra ducklake --group streamlit" in text
    assert "--all-extras" not in text
