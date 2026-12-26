# SPDX-License-Identifier: MPL-2.0
"""Readers for the text of a recipe in the Justfile and of a function in a shell script."""

import re
from pathlib import Path

JUSTFILE = Path(__file__).resolve().parents[1] / "Justfile"


def recipe_body(name: str) -> str:
    """Return the lines after `<name>:` in the Justfile up to the first empty line."""
    lines = JUSTFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"^{re.escape(name)}\b[^:]*:(?!=)", line))
    body: list[str] = []
    for line in lines[start + 1 :]:
        if not line.strip():
            break
        body.append(line)
    return "\n".join(body)


def script_function(script: Path, name: str) -> str:
    """Return the lines of `<name>() {` in the script up to the first line that is only `}`."""
    lines = script.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}() {{"))
    end = next(i for i in range(start, len(lines)) if lines[i] == "}")
    return "\n".join(lines[start : end + 1])
