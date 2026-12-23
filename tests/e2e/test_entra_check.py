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
