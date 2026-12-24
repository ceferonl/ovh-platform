"""Tests for the pad C recipes in the Justfile."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HEADER = re.compile(r"^[a-z_-]+.*:", re.MULTILINE)


def _recipes() -> dict[str, str]:
    text = (REPO_ROOT / "Justfile").read_text()
    heads = [m for m in HEADER.finditer(text) if not re.match(r"[a-z_-]+\s*:=", m.group())]
    recipes = {}
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        recipes[re.split(r"[\s:]", head.group())[0]] = text[head.start() : end]
    return recipes


def test_no_padc_recipe_runs_helm() -> None:
    """No recipe that starts with padc runs helm install or helm upgrade."""
    recipes = {n: b for n, b in _recipes().items() if n.lstrip("_").startswith("padc")}
    assert "padc-oidc" in recipes
    for name, body in recipes.items():
        assert "helm install" not in body, name
        assert "helm upgrade" not in body, name


def test_padc_oidc_recipe_exists() -> None:
    """The padc-oidc recipe calls the padc_oidc module."""
    assert "srdp.setup.padc_oidc" in _recipes()["padc-oidc"]


def test_secret_paths_uses_apply_account_only() -> None:
    """padc-secret-paths runs okms_paths with the apply keys and drops plan keys and ESO tokens."""
    body = _recipes()["padc-secret-paths"]
    assert "srdp.setup.okms_paths" in body
    assert 'OVH_CLIENT_ID="${OVH_APPLY_CLIENT_ID:?' in body
    assert "{{_padc_prelude}}" in body
    for name in ("OVH_PLAN_CLIENT_SECRET", "TF_VAR_eso_okms_token", "TF_VAR_integration_eso_okms_token"):
        assert name in body.split("unset", 1)[1]
    assert "_padc-tofu" not in body
