# lighthouse: python@v0.29.0-dev.183
"""Count string literals that are repeated within one file.

A literal that is compared, used as a dict key, used as a subscript, or matched in a `case`
is a name in disguise; repeating it three times in one file is duplication that a constant or
an enum would remove. `measure` sums, over all `*.py` files under the given directories, the
occurrences of every literal that appears at least `THRESHOLD` times in its file.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

THRESHOLD = 3


class RepeatedStringsError(Exception):
    """A file or the file listing could not be read; the message names the path."""


@dataclass(frozen=True)
class Measurement:
    total: int
    repeats: dict[str, dict[str, int]]  # path -> literal -> occurrences (>= THRESHOLD)


def _strings(node: ast.AST | None) -> Iterator[ast.Constant]:
    """Non-empty str constants of `node`, unpacking a tuple, list or set."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and node.value != "":
            yield node
    elif isinstance(node, ast.Tuple | ast.List | ast.Set):
        for element in node.elts:
            yield from _strings(element)


def _is_literal(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "Literal") or (
        isinstance(node, ast.Attribute) and node.attr == "Literal"
    )


def _skipped(tree: ast.AST) -> set[int]:
    """Ids of every constant inside an annotation or inside a `Literal[...]` subscript."""
    roots: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns:
            roots.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            roots.append(node.annotation)
        elif isinstance(node, ast.Subscript) and _is_literal(node.value):
            roots.append(node.slice)
    return {id(sub) for root in roots for sub in ast.walk(root)}


def _candidates(node: ast.AST) -> Iterator[ast.Constant]:
    if isinstance(node, ast.Compare):
        yield from _strings(node.left)
        for comparator in node.comparators:
            yield from _strings(comparator)
    elif isinstance(node, ast.Dict):
        for key in node.keys:  # a `**base` entry has the key None
            yield from _strings(key)
    elif isinstance(node, ast.Subscript):
        yield from _strings(node.slice)
    elif isinstance(node, ast.MatchValue):
        yield from _strings(node.value)
    elif isinstance(node, ast.MatchMapping):
        for key in node.keys:
            yield from _strings(key)


def count_literals(source: bytes | str, path: str = "<string>") -> Counter[str]:
    """Every counted literal of one file, without a threshold."""
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError, UnicodeDecodeError) as error:
        raise RepeatedStringsError(
            f"{path}: cannot parse ({type(error).__name__}: {error}) on Python {sys.version}; "
            f"run it under the Python of the project: "
            f"uv run python .lighthouse/scripts/quality/ratchet.py ..."
        ) from error
    skip = _skipped(tree)
    counts: Counter[str] = Counter()
    for node in ast.walk(tree):
        for constant in _candidates(node):
            if id(constant) not in skip:
                counts[str(constant.value)] += 1
    return counts


def _files(root: Path, dirs: Sequence[str]) -> list[str]:
    try:
        done = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "--",
                *dirs,
            ],
            capture_output=True,
            check=False,
        )
    except OSError as error:
        raise RepeatedStringsError(f"{root}: git ls-files could not run: {error}") from error
    if done.returncode != 0:
        raise RepeatedStringsError(
            f"{root}: git ls-files failed ({done.returncode}): {os.fsdecode(done.stderr).strip()}"
        )
    names = dict.fromkeys(
        n for n in map(os.fsdecode, done.stdout.split(b"\0")) if n.endswith(".py")
    )
    return [n for n in names if (root / n).is_file()]  # staged, then deleted: skip


def measure(root: Path, dirs: Sequence[str]) -> Measurement:
    repeats: dict[str, dict[str, int]] = {}
    for name in _files(root, dirs):
        try:
            data = (root / name).read_bytes()
        except OSError as error:
            raise RepeatedStringsError(f"{name}: cannot read: {error}") from error
        many = {lit: n for lit, n in count_literals(data, name).items() if n >= THRESHOLD}
        if many:
            repeats[name] = many
    total = sum(n for per_file in repeats.values() for n in per_file.values())
    return Measurement(total=total, repeats=repeats)


def locations(measurement: Measurement, limit: int) -> str:
    lines = [
        f"    {path}: {json.dumps(literal, ensure_ascii=False)} x{n}"
        for path in sorted(measurement.repeats)
        for literal, n in sorted(measurement.repeats[path].items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    shown = "\n".join(lines[:limit])
    if len(lines) > limit:
        shown += f"\n    … and {len(lines) - limit} more"
    return shown
