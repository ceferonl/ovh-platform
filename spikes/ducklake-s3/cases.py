# SPDX-License-Identifier: MPL-2.0
"""Pure functions of the DuckLake on S3 spike (#368): redaction, listing diffs, outcomes and the client matrix.

Uses the standard library only.
"""

import json
import os
import re
from dataclasses import asdict, dataclass
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

Outcome = Literal["werkt", "werkt met omweg", "faalt"]
ClientName = Literal["dlt-s3fs", "boto3", "duckdb-httpfs", "polars"]
Label = Literal["lock", "newest"]

KEY_PLACEHOLDER = "<key>"
OVH_KEY_ID = re.compile(r"[0-9a-f]{32}")
SPIKE_BUCKET_PREFIX = "srdp-hhs-ducklake-s3-spike-"
PYTHON_VERSION = "3.13"
RETRIED_PREFIX = "retried: "
QUOTE_LENGTH = 200


@dataclass(frozen=True)
class Result:
    """Outcome of one case in one part of the spike."""

    part: str
    case: str
    outcome: Outcome
    detail: str


@dataclass(frozen=True)
class ListingDiff:
    """Difference between two listings of the bucket."""

    removed: frozenset[str]
    added: frozenset[str]
    kept: frozenset[str]


@dataclass(frozen=True)
class ClientRow:
    """One run of ``clients.py``: a client, its package pins and the checksum setting."""

    client: ClientName
    label: Label
    pins: tuple[str, ...]
    checksum_env: bool


def _rows(client: ClientName, lock: tuple[str, ...], newest: tuple[str, ...], *, both: bool) -> tuple[ClientRow, ...]:
    flags = (True, False) if both else (False,)
    return tuple(
        ClientRow(client=client, label=label, pins=pins, checksum_env=flag)
        for label, pins in (("lock", lock), ("newest", newest))
        for flag in flags
    )


CLIENT_MATRIX: tuple[ClientRow, ...] = (
    *_rows("dlt-s3fs", ("dlt[filesystem,parquet]==1.33.0", "s3fs"), ("dlt[filesystem,parquet]", "s3fs"), both=True),
    *_rows("boto3", ("boto3==1.43.117",), ("boto3",), both=True),
    *_rows("duckdb-httpfs", ("duckdb==2.0.0",), ("duckdb",), both=False),
    *_rows("polars", ("polars==2.1.0",), ("polars",), both=False),
)


def redact(text: str, key_ids: set[str]) -> str:
    """Replace every known key id and every 32-character lowercase hex string by ``<key>``.

    Args:
        text: The text to log.
        key_ids: Access key ids, or other values, that the text must not show.

    Returns:
        The text without the values.
    """
    for key_id in sorted((key for key in key_ids if key), key=len, reverse=True):
        text = text.replace(key_id, KEY_PLACEHOLDER)
    return OVH_KEY_ID.sub(KEY_PLACEHOLDER, text)


def clip(text: str, key_ids: set[str], limit: int) -> str:
    """Redact the text, put it on one line and cut it to the limit, in that order.

    Args:
        text: The text to log.
        key_ids: Access key ids, or other values, that the text must not show.
        limit: The maximum length of the result.

    Returns:
        The redacted text on one line, at most ``limit`` characters long.
    """
    return " ".join(redact(text, key_ids).split())[:limit]


def without_path_entry(path: str, directory: str) -> str:
    """Remove one directory from a ``PATH`` value.

    Args:
        path: The ``PATH`` value, entries joined by ``os.pathsep``.
        directory: The directory to remove.

    Returns:
        The ``PATH`` value without the entries equal to ``directory``.
    """
    return os.pathsep.join(entry for entry in path.split(os.pathsep) if entry != directory)


def virtual_host_endpoint(endpoint: str, bucket: str) -> str:
    """Return the endpoint URL with the bucket as first host label, for virtual-hosted style requests.

    Args:
        endpoint: The regional endpoint URL, without the bucket.
        bucket: The bucket name.

    Returns:
        The endpoint URL with the same scheme, port and path and ``<bucket>.`` before the host.
    """
    parts = urlsplit(endpoint)
    return urlunsplit(parts._replace(netloc=f"{bucket}.{parts.netloc}"))


def result_line(result: Result) -> str:
    """Return the log line of a result: ``RESULT`` and the result as JSON."""
    return f"RESULT {json.dumps(asdict(result), ensure_ascii=False)}"


def empty_refusal(bucket: str) -> str | None:
    """Return the reason to refuse emptying a bucket, or None when the bucket is a spike bucket.

    Args:
        bucket: The bucket name.

    Returns:
        None when the name is ``SPIKE_BUCKET_PREFIX`` plus at least one character, else a reason starting with ``refuse:``.
    """
    if bucket.startswith(SPIKE_BUCKET_PREFIX) and len(bucket) > len(SPIKE_BUCKET_PREFIX):
        return None
    return f"refuse: bucket {bucket!r} does not start with {SPIKE_BUCKET_PREFIX!r} plus a suffix"


def diff_listing(before: set[str], after: set[str]) -> ListingDiff:
    """Split two key listings into removed, added and kept keys.

    Args:
        before: Keys before the call.
        after: Keys after the call.

    Returns:
        The keys only in ``before``, only in ``after`` and in both.
    """
    return ListingDiff(
        removed=frozenset(before - after),
        added=frozenset(after - before),
        kept=frozenset(before & after),
    )


def maintenance_result(function: str, diff: ListingDiff, *, expect_removed: bool, error: str | None) -> Result:
    """Judge one DuckLake maintenance function from the bucket listing before and after.

    Args:
        function: The name of the maintenance function.
        diff: The listing difference around the call.
        expect_removed: Whether the function must remove objects.
        error: The error text of the call, or None.

    Returns:
        A ``maintenance`` result that fails on an error, on no removal when one is expected and on a removal when none is allowed.
    """
    if error is not None:
        return Result(part="maintenance", case=function, outcome="faalt", detail=error)
    detail = f"removed={len(diff.removed)} added={len(diff.added)} kept={len(diff.kept)}"
    if expect_removed and not diff.removed:
        return Result(part="maintenance", case=function, outcome="faalt", detail=f"{detail} (expected a removal)")
    if not expect_removed and diff.removed:
        return Result(part="maintenance", case=function, outcome="faalt", detail=f"{detail} (unexpected removal)")
    return Result(part="maintenance", case=function, outcome="werkt", detail=detail)


def error_summary(errors: list[str]) -> str:
    """Count the retried and the stayed errors and quote the first stayed one, else the first retried one.

    Args:
        errors: The writer errors. A conflict that the retry solved starts with ``retried: ``.

    Returns:
        The counts and the clipped quote, or an empty string for no errors.
    """
    if not errors:
        return ""
    retried = [error for error in errors if error.startswith(RETRIED_PREFIX)]
    stayed = [error for error in errors if not error.startswith(RETRIED_PREFIX)]
    first = clip((stayed or retried)[0], set(), QUOTE_LENGTH)
    return f"{len(retried)} retried, {len(stayed)} stayed; first: {first}"


def concurrency_result(
    case: str, rows: int, expected_rows: int, errors: list[str], *, rows_label: str = "rows"
) -> Result:
    """Judge one concurrency case from the row count and the writer errors.

    Args:
        case: The name of the case.
        rows: The number to compare, the row count or a sum.
        expected_rows: The number that both writers wrote together.
        errors: The writer errors. A conflict that the retry solved starts with ``retried: ``.
        rows_label: The name of the number in the detail.

    Returns:
        ``werkt`` for all rows and no error, ``werkt met omweg`` for all rows and only retried conflicts,
        and ``faalt`` for lost rows or for an error that stayed.
    """
    count = f"{rows_label}={rows}"
    summary = error_summary(errors)
    if rows != expected_rows:
        detail = f"{count} expected={expected_rows} errors={len(errors)}"
        return Result("concurrency", case, "faalt", f"{detail}; {summary}" if summary else detail)
    if not errors:
        return Result("concurrency", case, "werkt", count)
    if all(error.startswith(RETRIED_PREFIX) for error in errors):
        return Result("concurrency", case, "werkt met omweg", f"{count}; {len(errors)} conflicts solved by retry")
    return Result("concurrency", case, "faalt", f"{count}; errors={len(errors)}; {summary}")


def orphans(listed: set[str], cataloged: set[str]) -> frozenset[str]:
    """Return the objects on S3 that the catalog does not know."""
    return frozenset(listed - cataloged)


def dangling(listed: set[str], cataloged: set[str]) -> frozenset[str]:
    """Return the paths in the catalog that have no object on S3."""
    return frozenset(cataloged - listed)


def restore_result(
    scenario: str, *, rows_ok: bool, dangling_keys: frozenset[str], orphan_keys: frozenset[str]
) -> Result:
    """Judge one restore scenario from the row count, the dangling paths and the orphans.

    Args:
        scenario: The name of the scenario.
        rows_ok: Whether the restored table has the rows of the catalog moment.
        dangling_keys: Catalog paths without an object on S3.
        orphan_keys: Objects on S3 that the catalog does not know.

    Returns:
        ``werkt`` for right rows and no difference, ``werkt met omweg`` for right rows and only orphans
        (``delete_orphaned_files`` removes them), and ``faalt`` otherwise.
    """
    detail = f"rows_ok={rows_ok} dangling={len(dangling_keys)} orphans={len(orphan_keys)}"
    if rows_ok and not dangling_keys and not orphan_keys:
        return Result("restore", scenario, "werkt", detail)
    if rows_ok and not dangling_keys:
        return Result("restore", scenario, "werkt met omweg", f"{detail}; delete_orphaned_files removes the orphans")
    return Result("restore", scenario, "faalt", detail)


def uv_args(row: ClientRow) -> list[str]:
    """Return the ``uv run`` command that runs ``clients.py`` for one matrix row.

    Args:
        row: The matrix row.

    Returns:
        The command as an argument list.
    """
    pins = [f"--with={pin}" for pin in row.pins]
    return ["uv", "run", "--no-project", f"--python={PYTHON_VERSION}", *pins, "python", "clients.py", row.client]
