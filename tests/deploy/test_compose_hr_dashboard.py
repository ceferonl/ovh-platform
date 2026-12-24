# SPDX-License-Identifier: MPL-2.0
"""Check that the HR overlay swaps the streamlit image for the HR report dashboard."""

from tests.deploy.test_compose_login import REPO_ROOT, hr_services

REPORT_DOCKERFILE = REPO_ROOT / "projects" / "hr" / "report" / "Dockerfile"


def test_streamlit_uses_the_hr_dashboard_image() -> None:
    """The HR overlay builds streamlit from projects/hr/report/Dockerfile."""
    streamlit = hr_services()["streamlit"]
    assert streamlit["build"]["dockerfile"] == "projects/hr/report/Dockerfile"
    assert streamlit["image"].endswith("/srdp-hr-dashboard:${SRDP_VERSION:-dev}")


def test_streamlit_overlay_keeps_the_reader_role() -> None:
    """The overlay sets no DUCKLAKE_PG_* or S3 writer key, so the base reader env stays."""
    env = hr_services()["streamlit"].get("environment", {})
    assert not {k for k in env if k.startswith(("DUCKLAKE_", "POSTGRES"))}


def test_report_dockerfile_installs_no_dev_group() -> None:
    """The Dockerfile syncs --no-dev with --extra ducklake --group streamlit and no --all-extras."""
    text = REPORT_DOCKERFILE.read_text()
    assert "uv sync --locked --no-dev --no-editable --extra ducklake --group streamlit" in text
    assert "--all-extras" not in text
