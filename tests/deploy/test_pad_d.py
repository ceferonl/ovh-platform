# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu pieces of pad D, the integration cluster."""

import pytest
from tests.deploy.test_pad_c import PAD_C_DIR

pytestmark = pytest.mark.xdist_group("tofu")

ACCESS_MAIN = PAD_C_DIR / "access" / "main.tf"


def hcl_block(text: str, header: str) -> str:
    """Return the text of a top-level HCL block, from its header to the closing brace.

    Args:
        text: The HCL source.
        header: The exact header line start, such as `resource "x" "y"`.

    Returns:
        The block text up to the first `}` at column 0.

    Raises:
        ValueError: If the header is not in the text.
    """
    start = text.find(header)
    if start == -1:
        msg = f"block not found: {header}"
        raise ValueError(msg)
    end = text.find("\n}", start)
    return text[start : end + 2]


def test_integration_eso_reads_own_domain() -> None:
    """The integration ESO policy names only the integration OKMS domain."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_iam_policy" "eso_read_integration"')
    assert "ovh_okms.integration.iam.urn" in block
    assert "ovh_okms.this" not in block
    assert "okms:apikms:secret/create" not in block


@pytest.mark.parametrize("name", ["apply_secrets", "okms_plan"])
def test_apply_writes_both_domains(name: str) -> None:
    """The apply and plan OKMS policies cover the integration domain."""
    block = hcl_block(ACCESS_MAIN.read_text(), f'resource "ovh_iam_policy" "{name}"')
    assert "ovh_okms.integration.iam.urn" in block


def test_plan_state_reads_padd_key() -> None:
    """The plan S3 policy reads pad-d/<env>.tfstate and holds its lock."""
    block = hcl_block(ACCESS_MAIN.read_text(), 'resource "ovh_cloud_project_user_s3_policy" "plan_state"')
    assert "local.padd_state_key" in block
    assert "${local.padd_state_key}.tflock" in block
