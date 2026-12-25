# SPDX-License-Identifier: MPL-2.0
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRDP = ROOT / "src" / "srdp"
HR_MODEL = ROOT / "projects" / "hr" / "src" / "hr_model"
FORBIDDEN = {"etl", "seed", "hr_model", "report", "api"}


def imported_roots(path: Path) -> set[str]:
    """Top-level package of every import in a Python file, also inside functions."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            roots.add(node.module.split(".")[0])
    return roots


def test_platform_imports_no_project() -> None:
    """No module in src/srdp imports a package of projects/."""
    found = {path.name: names for path in SRDP.rglob("*.py") if (names := imported_roots(path) & FORBIDDEN)}
    assert found == {}


def test_package_inits_import_no_extra() -> None:
    """The __init__ of each package loads no module that needs an extra."""
    extras = {"confluent_kafka", "dlt", "openlineage", "fastapi", "psycopg2", "jwt"}
    assert {str(p) for p in SRDP.rglob("__init__.py") if imported_roots(p) & extras} == set()


def test_hr_model_imports_no_etl() -> None:
    """hr_model imports no etl, Dagster, seed, report or api, because of the API image and the layering."""
    modules = list(HR_MODEL.rglob("*.py"))
    assert modules
    assert {
        path.name for path in modules if imported_roots(path) & {"etl", "dagster", "seed", "report", "api"}
    } == set()
