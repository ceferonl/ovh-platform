# SPDX-License-Identifier: MPL-2.0
"""Judge a PostgreSQL cluster dump and the output of its restore."""

import re
from collections.abc import Mapping, Sequence
from datetime import datetime

from srdp.backup.job import COMPLETE_LINE, is_complete

__all__ = [
    "COMPLETE_LINE",
    "DumpError",
    "is_complete",
    "lake_path",
    "load_script",
    "pick_dump",
    "require_data_path",
    "unexpected_errors",
]

ALLOWED_ERRORS: tuple[str, ...] = ("current user cannot be dropped", 'role "postgres" already exists')
# SQL for psql, which fills in the variables `new` and `old` from its -v options.
UPDATE_DATA_PATH = "UPDATE public.ducklake_metadata SET value = :'new' WHERE key = 'data_path' AND value = :'old';"
# psql writes this after the last statement of a dump, so a load that ended early shows.
LOADED_LINE = "restore-test-loaded"
# psql reports its own errors as `psql: error:` or `psql:<file>:<line>: error:`.
ERROR_LINE = re.compile(r"ERROR:|FATAL:|PANIC:|^psql:.*\berror:")


class DumpError(RuntimeError):
    """A dump or the data path in it cannot be used."""


def unexpected_errors(stderr: str) -> list[str]:
    """Return the error lines of psql that do not end in an allowed text."""
    return [line for line in stderr.splitlines() if ERROR_LINE.search(line) and not line.endswith(ALLOWED_ERRORS)]


def load_script(dump: bytes) -> bytes:
    """Return the script for psql that loads a dump and then writes `LOADED_LINE` to stdout."""
    return dump + f"\n\\echo {LOADED_LINE}\n".encode()


def pick_dump(files: Mapping[str, datetime], job_started: datetime) -> str:
    """Return the newest dump that was written after the backup job started.

    Args:
        files: Modification time per file name.
        job_started: Start time of the backup job.

    Returns:
        The file name.

    Raises:
        DumpError: No file is as new as the job.
    """
    fresh = {name: written for name, written in files.items() if written >= job_started}
    if not fresh:
        msg = f"no dump written since {job_started.isoformat()} among: {', '.join(sorted(files))}"
        raise DumpError(msg)
    return max(fresh, key=fresh.__getitem__)


def lake_path(bucket: str, prefix: str) -> str:
    """Return the DuckLake data path for a bucket and a prefix."""
    return f"s3://{bucket}/{prefix}/"


def require_data_path(rows: Sequence[str], old: str) -> None:
    """Check that the catalog holds exactly one data path, equal to the old one.

    Args:
        rows: The data path values in the catalog.
        old: The data path before the restore.

    Raises:
        DumpError: There is not exactly one row, or it holds another path.
    """
    if list(rows) != [old]:
        msg = f"expected one data_path row equal to {old!r}, found {list(rows)!r}"
        raise DumpError(msg)
