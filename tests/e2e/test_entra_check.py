"""Import boundary of the browser-free part of `hhs-entra-check`."""

import ast
from pathlib import Path


def test_session_module_has_no_browser_import() -> None:
    """entra_session imports neither playwright nor record."""
    source = (Path(__file__).parents[2] / "e2e" / "entra_session.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {
        alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    }
    names |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert not names & {"playwright", "record"}


def test_main_checks_debug_env_first() -> None:
    """main() calls check_debug_env before it reads the settings."""
    source = (Path(__file__).parents[2] / "e2e" / "entra_check.py").read_text(encoding="utf-8")
    main = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == "main")
    calls = [n.func.id for n in ast.walk(main) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert calls.index("check_debug_env") < calls.index("EntraCheckSettings")
