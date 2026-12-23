"""Tests for the OpenTofu root of the storage access spike (#164)."""

import re
from pathlib import Path

SPIKE_DIR = Path(__file__).resolve().parents[2] / "deploy" / "opentofu" / "ovhcloud" / "storage-access-spike"


def read(name: str) -> str:
    """Return the text of a file in the spike root."""
    return (SPIKE_DIR / name).read_text()


def layer_policy() -> str:
    """Return the text of the layer policy resource."""
    found = re.search(r'resource "ovh_cloud_project_user_s3_policy" "layer" \{.*?\n\}', read("main.tf"), re.DOTALL)
    assert found
    return found[0]


def list_statement() -> str:
    """Return the text of the s3:ListBucket statement, the merge(...) call."""
    found = re.search(r"merge\(.*?\n      \),", layer_policy(), re.DOTALL)
    assert found
    return found[0]


def test_layer_policy_names_only_its_prefix() -> None:
    """The layer policy limits objects to the layer prefix and the listing to the same prefix."""
    policy = layer_policy()
    assert 'Resource = ["arn:aws:s3:::${local.bucket}/${each.key}/*"]' in policy
    listing = list_statement()
    assert re.search(r'Action\s*=\s*\["s3:ListBucket"\]', listing)
    assert re.search(r'Resource\s*=\s*\["arn:aws:s3:::\$\{local\.bucket\}"\]', listing)
    assert re.search(r'StringLike\s*=\s*\{\s*"s3:prefix"\s*=\s*\["\$\{each\.key\}/",\s*"\$\{each\.key\}/\*"\]', listing)


def test_layer_users_are_not_bucket_owner() -> None:
    """The bucket owner is the seed user."""
    main = read("main.tf")
    assert re.search(r"owner_user_id\s*=\s*ovh_cloud_project_user\.seed\.id", main)


def test_credentials_per_layer_and_generation() -> None:
    """The credential resource builds a map over layer and generation pairs."""
    found = re.search(r'resource "ovh_cloud_project_user_s3_credential" "layer" \{.*?\n\}', read("main.tf"), re.DOTALL)
    assert found
    assert re.search(
        r"for_each\s*=\s*\{\s*for pair in setproduct\(var\.layers, var\.key_generations\) : \"\$\{pair\[0\]\}_\$\{pair\[1\]\}\"",
        found[0],
    )


def test_list_condition_can_be_dropped() -> None:
    """The list condition depends on var.list_prefix_condition, which defaults to true."""
    listing = list_statement()
    assert re.search(r"(?<!!)\bvar\.list_prefix_condition\s*\?\s*\{\s*Condition\s*=.*\}\s*:\s*\{\}", listing, re.DOTALL)
    found = re.search(r'variable "list_prefix_condition" \{.*?\n\}', read("variables.tf"), re.DOTALL)
    assert found
    assert re.search(r"default\s*=\s*true", found[0])


def test_spike_bucket_differs_from_ducklake() -> None:
    """The spike bucket name starts with its own prefix."""
    assert re.search(r'bucket\s*=\s*"srdp-hhs-storage-access-spike-', read("main.tf"))
