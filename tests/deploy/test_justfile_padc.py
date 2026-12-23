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
