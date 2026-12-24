# SPDX-License-Identifier: MPL-2.0
"""Pure functions of the Iceberg on S3 spike (#369): redaction, paths, the reader policy and outcomes.

Uses the standard library only.
"""

import json
import re
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from itertools import pairwise, takewhile
from typing import Literal

Outcome = Literal["werkt", "werkt met omweg", "faalt"]
Layout = Literal["default", "hash"]
Placement = Literal["table-prefix", "table-prefix-hash", "elsewhere"]
Writer = Literal["pyiceberg", "duckdb", "trino", "flink"]
TableName = Literal["own", "other"]
Row = tuple[int, str, str, int]
ChecksumClient = Literal["duckdb", "pyiceberg-pyarrow", "pyiceberg-fsspec", "trino", "flink"]
ChecksumStep = Literal["small", "multipart", "read", "delete"]
ObjectKind = Literal["data", "delete", "manifest", "manifest-list", "metadata-json", "statistics", "other"]

LAYOUTS: tuple[Layout, ...] = ("default", "hash")
TABLE_NAMES: tuple[TableName, ...] = ("own", "other")
# The ids of the synthetic rows that each writer adds to a table.
WRITERS: dict[Writer, tuple[int, ...]] = {
    "pyiceberg": (1, 2, 3, 4),
    "duckdb": (5, 6),
    "trino": (7, 8),
    "flink": (9, 10),
}
CHECKSUM_CLIENTS: tuple[ChecksumClient, ...] = ("duckdb", "pyiceberg-pyarrow", "pyiceberg-fsspec", "trino", "flink")
WRITE_STEPS: tuple[ChecksumStep, ...] = ("small", "multipart")
# The mode that sets the checksum algorithm in the S3 file system of Trino.
TRINO_MODE = "crc32"
DATA_FILE_SUFFIX = ".parquet"
# The S3 operations that a reader needs on its own table, and those that the owner needs on the bucket.
READER_OPERATIONS = ("GET", "HEAD", "LIST")
OWNER_OPERATIONS = ("PUT", "GET", "HEAD", "LIST", "DELETE")
# A policy counts as active after this many seconds without a refusal.
# After a policy change, OVHcloud allows and refuses the requests of a key in turn.
ACTIVE_SECONDS = 180
SPIKE_BUCKET_PREFIX = "srdp-iceberg-s3-spike-"
KEY_PLACEHOLDER = "<key>"
NO_UNCOMMITTED = "no uncommitted files seen"
# The final state of a Flink job that ran until the spike cancelled it.
JOB_CANCELED = "CANCELED"
JOB_UNKNOWN = "UNKNOWN"
REQUEST_ATTEMPTS = 3
# An OVHcloud access key id is 32 characters of lowercase hex.
OVH_KEY_ID = re.compile(r"[0-9a-f]{32}")
# The hash directories that Iceberg and PyIceberg add for object storage.
OBJECT_HASH = re.compile(r"(?:^|/)(?:[01]{4}/){3}[01]{8}(?:/|$)")
RUN_PREFIX = re.compile(r"w/([^/]+)/")
# A status such as "HTTP 403" or "Status Code: 403". A bare 403 can be part of a key name.
STATUS_403 = r"(?i:\bHTTP(?:/[\d.]+)?(?: error| status)?|\bstatus[ _]?code|\bstatus)[\"']?\s*[:=]?\s*403\b"
REFUSAL = re.compile(rf"{STATUS_403}|AccessDenied|ACCESS_DENIED|Forbidden")
MULTIPART_ETAG = re.compile(r'-\d+"?$')
# The message of a cause in a Java stack trace. A JSON body escapes the newline and the tab.
# The cause of a suppressed exception is indented, so it does not match.
JAVA_CAUSE = re.compile(r"(?:^|\n|\\n)Caused by: (.*?)(?:\n|\\n)(?:\t|\\t)+(?:at |\.\.\. )", re.DOTALL)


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
class AccessCount:
    """Allowed, denied and erroneous reads of a set of objects."""

    allowed: int
    denied: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class WrittenFiles:
    """The keys that a write to a table added to the bucket, inside and outside the table prefix."""

    table: TableName
    table_prefix: str
    keys: frozenset[str]


@dataclass(frozen=True)
class PolicyRound:
    """One try of every operation that the policy of a key must allow.

    ``waited`` is in seconds since the first round, and ``errors`` has the redacted error text per operation.
    """

    waited: float
    errors: dict[str, str]


@dataclass(frozen=True)
class ReadAttempt:
    """What one read with a reader key gave.

    ``complete`` tells that the read gave exactly what the owner wrote.
    ``error`` is the redacted error text, and ``refused`` tells that the full text is a refusal.
    """

    found: int
    complete: bool
    error: str | None
    refused: bool


@dataclass(frozen=True)
class StoredObject:
    """The key, the size in bytes and the ETag of an object in the bucket."""

    key: str
    size: int
    etag: str


@dataclass(frozen=True)
class StepEvidence:
    """What one maintenance step did to the bucket.

    ``leftover`` counts the keys that the step had to remove and that are still in the bucket.
    """

    diff: ListingDiff
    leftover: int
    dangling: int
    neighbour_dangling: int
    error: str | None


@dataclass(frozen=True)
class StepKeys:
    """The keys around one maintenance step.

    ``before`` and ``after`` are the listings, and ``due`` has the keys that the step had to remove.
    ``own`` and ``neighbour`` have the keys that each table refers to after the step, none for a dropped table.
    ``delete_files`` has the keys of the delete files of the own table, also those without a reference.
    """

    before: frozenset[str]
    after: frozenset[str]
    due: frozenset[str]
    own: frozenset[str]
    neighbour: frozenset[str]
    delete_files: frozenset[str]


@dataclass(frozen=True)
class TableView:
    """The keys under a table in the listing, and the keys to which the table refers, at about the same moment."""

    listed: frozenset[str]
    referenced: frozenset[str]


@dataclass(frozen=True)
class RaceFiles:
    """What an orphan cleanup did to the files of a job that was writing.

    ``uncommitted`` has the data files that were not committed at the cleanup, and ``removed`` those that are gone.
    ``dangling`` has every key to which the table refers in the end and that is gone, also a manifest.
    """

    uncommitted: frozenset[str]
    removed: frozenset[str]
    dangling: frozenset[str]


@dataclass(frozen=True)
class RaceEnd:
    """The final state of the job, the redacted error of the scan or None, and the redacted text of other errors."""

    job: str
    scan_error: str | None
    errors: tuple[str, ...] = ()


def redact(text: str, values: set[str]) -> str:
    """Replace every known value and every 32-character lowercase hex string by ``<key>``.

    Args:
        text: The text to log.
        values: Access key ids, or other values, that the text must not show.

    Returns:
        The text without the values.
    """
    for value in sorted((value for value in values if value), key=len, reverse=True):
        text = text.replace(value, KEY_PLACEHOLDER)
    return OVH_KEY_ID.sub(KEY_PLACEHOLDER, text)


def clip(text: str, values: set[str], limit: int) -> str:
    """Redact the text, put it on one line and cut it to the limit, in that order.

    Args:
        text: The text to log.
        values: Access key ids, or other values, that the text must not show.
        limit: The maximum length of the result.

    Returns:
        The redacted text on one line, at most ``limit`` characters long.
    """
    return " ".join(redact(text, values).split())[:limit]


def root_cause(text: str) -> str:
    """Return the message of the deepest ``Caused by`` in a Java stack trace, or the text when it has none.

    Args:
        text: A stack trace, plain or inside a JSON body.

    Returns:
        The message without the stack frames. It is not redacted.
    """
    causes = JAVA_CAUSE.findall(text)
    return causes[-1] if causes else text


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


def key_of(location: str, bucket: str) -> str:
    """Return the object key of an ``s3://`` location in the bucket.

    Args:
        location: The location, such as ``s3://bucket/x/y``.
        bucket: The bucket that the location must be in.

    Returns:
        The key without the scheme and the bucket.

    Raises:
        ValueError: The location is not in the bucket.
    """
    prefix = f"s3://{bucket}/"
    if not location.startswith(prefix):
        msg = f"location {location!r} is not in bucket {bucket!r}"
        raise ValueError(msg)
    return location.removeprefix(prefix)


def table_properties(layout: Layout) -> dict[str, str]:
    """Return the table properties of a layout."""
    return {"write.object-storage.enabled": "true"} if layout == "hash" else {}


def placement(key: str, table_prefix: str) -> Placement:
    """Return where an object key lies relative to a table.

    Args:
        key: The object key.
        table_prefix: The key prefix of the table, without a slash at the end.

    Returns:
        ``table-prefix-hash`` for a key under the table with hash directories, ``table-prefix`` for another
        key under the table, else ``elsewhere``.
    """
    directory = f"{table_prefix}/"
    if not key.startswith(directory):
        return "elsewhere"
    return "table-prefix-hash" if OBJECT_HASH.search(key.removeprefix(directory)) else "table-prefix"


def run_id_of(table_prefix: str) -> str:
    """Return the run id in the key prefix ``w/<run_id>/...`` of a table.

    Raises:
        ValueError: The prefix is not in a warehouse of the spike.
    """
    match = RUN_PREFIX.match(table_prefix)
    if match is None:
        msg = f"table prefix {table_prefix!r} does not start with w/<run_id>/"
        raise ValueError(msg)
    return match[1]


def rows_of(writer: Writer, table: TableName) -> list[Row]:
    """Return the synthetic rows ``(id, org, name, scale)`` that a writer adds to a table."""
    return [(row_id, f"org-{table}", f"{writer}-{row_id}", 6 + row_id) for row_id in WRITERS[writer]]


def sql_values(rows: list[Row]) -> str:
    """Return the tuples of a VALUES clause for synthetic rows, which hold no quote."""
    return ", ".join(f"({row_id}, '{org}', '{name}', {scale})" for row_id, org, name, scale in rows)


def write_result(layout: Layout, writer: Writer, written: WrittenFiles) -> Result:
    """Judge where the files of one write are.

    Args:
        layout: The layout of the table.
        writer: The engine that wrote.
        written: The new keys of the write.

    Returns:
        ``werkt`` when the write added a data file and no file outside the table, else ``faalt``. The detail has
        the placement and the path of each data file and of each file outside the table.
    """
    places = {key: placement(key, written.table_prefix) for key in sorted(written.keys)}
    shown = [
        f"{place} {key.removeprefix(f'{written.table_prefix}/')}"
        for key, place in places.items()
        if key.endswith(DATA_FILE_SUFFIX) or place == "elsewhere"
    ]
    has_data = any(key.endswith(DATA_FILE_SUFFIX) for key in places)
    if not has_data:
        shown.append("no new data file")
    outcome: Outcome = "werkt" if has_data and "elsewhere" not in places.values() else "faalt"
    detail = f"{written.table}: {', '.join(shown)}"
    return Result(part="layout", case=f"{layout} {writer} write", outcome=outcome, detail=detail)


def reader_policy(table_prefix: str) -> dict[str, list[str]]:
    """Return the object patterns and list prefixes of a reader of one table.

    Args:
        table_prefix: The key prefix of the table, without a slash at the end.

    Returns:
        The ``objects`` and the ``list_prefixes`` of the policy.
    """
    return {"objects": [f"{table_prefix}/*"], "list_prefixes": [f"{table_prefix}/", f"{table_prefix}/*"]}


def is_refusal(text: str) -> bool:
    """Return whether an error text reports that the service refuses the access."""
    return REFUSAL.search(text) is not None


def access_result(layout: Layout, engine: str, own: AccessCount, other: AccessCount) -> Result:
    """Judge the reads of one reader key on its own table and on another table.

    Args:
        layout: The layout of the tables.
        engine: The client that read.
        own: The reads inside the own table.
        other: The reads outside the own table.

    Returns:
        ``werkt`` when every own read is allowed, every other read is denied, both sets have reads and
        there is no error, else ``faalt``.
    """
    detail = f"own allowed={own.allowed} denied={own.denied}, other allowed={other.allowed} denied={other.denied}"
    errors = (*own.errors, *other.errors)
    if errors:
        detail = f"{detail}; errors: {'; '.join(errors)}"
    only_own = own.allowed > 0 and own.denied == 0 and other.allowed == 0 and other.denied > 0
    outcome: Outcome = "werkt" if only_own and not errors else "faalt"
    return Result(part="layout", case=f"{layout} {engine} reader", outcome=outcome, detail=detail)


def policy_active(rounds: list[PolicyRound], *, proven: bool = False) -> bool:
    """Return whether every operation is allowed without interruption for the last ``ACTIVE_SECONDS`` seconds.

    Args:
        rounds: The tries in order of time.
        proven: Whether the same policy was active before. One round is then enough, as long as no round has an error.
    """
    if proven and rounds and not any(tried.errors for tried in rounds):
        return True
    allowed = list(takewhile(lambda tried: not tried.errors, reversed(rounds)))
    return bool(allowed) and allowed[0].waited - allowed[-1].waited >= ACTIVE_SECONDS


def policy_result(name: str, operations: Collection[str], rounds: list[PolicyRound], *, proven: bool = False) -> Result:
    """Report when the policy of a key became active.

    Args:
        name: The layout of the reader, or ``owner``.
        operations: The operations of each round.
        rounds: The tries in order of time, at least one.
        proven: Whether the same policy was active before.

    Returns:
        ``werkt`` with the time from which each operation stays allowed, or ``faalt`` with the last errors.
    """
    case = f"{name} policy active"
    if not policy_active(rounds, proven=proven):
        waited = f"not active after {rounds[-1].waited:.1f} s of waiting"
        last = next((tried for tried in reversed(rounds) if tried.errors), None)
        errors = "" if last is None else "; ".join(f"{operation} {text}" for operation, text in last.errors.items())
        detail = waited if last is None else f"{waited}, last denied at {last.waited:.1f} s: {errors}"
        return Result(part="layout", case=case, outcome="faalt", detail=detail)
    since = dict.fromkeys(operations, rounds[0].waited)
    for tried, following in pairwise(rounds):
        since.update(dict.fromkeys(tried.errors, following.waited))
    shown = ", ".join(f"{operation} {waited:.1f} s" for operation, waited in since.items())
    detail = f"allowed without interruption since: {shown} of waiting ({len(rounds)} rounds)"
    return Result(part="layout", case=case, outcome="werkt", detail=detail)


def own_read_result(case: str, attempt: ReadAttempt) -> Result:
    """Judge a read that the policy of the reader allows.

    Returns:
        ``werkt`` when the read found something and is complete, else ``faalt``.
    """
    if attempt.error is not None:
        return Result(part="layout", case=case, outcome="faalt", detail=attempt.error)
    detail = f"found={attempt.found}"
    if not attempt.complete:
        detail = f"{detail}, differs from what the owner wrote"
    outcome: Outcome = "werkt" if attempt.found > 0 and attempt.complete else "faalt"
    return Result(part="layout", case=case, outcome=outcome, detail=detail)


def other_read_result(case: str, attempt: ReadAttempt, *, own_readable: bool) -> Result:
    """Judge a read outside the policy of the reader.

    Args:
        case: The name of the case.
        attempt: What the read gave.
        own_readable: Whether the same client read the own table with the same key first.

    Returns:
        ``werkt`` when the service refused the read and the own table is readable, else ``faalt``.
    """
    outcome: Outcome = "faalt"
    if attempt.error is None:
        detail = f"not refused, found={attempt.found}"
    elif not attempt.refused:
        detail = f"error without a refusal: {attempt.error}"
    elif not own_readable:
        detail = f"own not readable, so no proof: {attempt.error}"
    else:
        outcome = "werkt"
        detail = f"refused: {attempt.error}"
    return Result(part="layout", case=case, outcome=outcome, detail=detail)


def maintenance_result(case: str, evidence: StepEvidence, *, expect_removed: bool) -> Result:
    """Judge one maintenance step from its evidence.

    Args:
        case: The name of the case.
        evidence: What the step did to the bucket.
        expect_removed: Whether the step must remove objects.

    Returns:
        A ``maintenance`` result that fails on an error, on a leftover or dangling file, on no removal when
        one is expected and on a removal when none is allowed.
    """
    if evidence.error is not None:
        return Result(part="maintenance", case=case, outcome="faalt", detail=evidence.error)
    diff = evidence.diff
    detail = (
        f"removed={len(diff.removed)} added={len(diff.added)} kept={len(diff.kept)} leftover={evidence.leftover} "
        f"dangling={evidence.dangling} neighbour_dangling={evidence.neighbour_dangling}"
    )
    complete = not (evidence.leftover or evidence.dangling or evidence.neighbour_dangling)
    if expect_removed and not diff.removed:
        return Result(part="maintenance", case=case, outcome="faalt", detail=f"{detail} (expected a removal)")
    if not expect_removed and diff.removed:
        return Result(part="maintenance", case=case, outcome="faalt", detail=f"{detail} (unexpected removal)")
    return Result(part="maintenance", case=case, outcome="werkt" if complete else "faalt", detail=detail)


def object_kind(key: str, delete_files: Collection[str]) -> ObjectKind:
    """Return the kind of an object of a table.

    Args:
        key: The object key.
        delete_files: The keys that the manifests list as delete files, because their names look like data files.

    Returns:
        The kind, or ``other`` for a name that no Iceberg writer of the spike gives, such as a directory marker.
    """
    name = key.rpartition("/")[2]
    if key in delete_files:
        return "delete"
    if name.endswith(DATA_FILE_SUFFIX):
        return "data"
    if name.endswith(".metadata.json"):
        return "metadata-json"
    if name.endswith(".stats"):
        return "statistics"
    if name.endswith(".avro"):
        return "manifest-list" if name.startswith("snap-") else "manifest"
    return "other"


def step_evidence(keys: StepKeys, error: str | None) -> StepEvidence:
    """Compute what a maintenance step did from the keys around it.

    Args:
        keys: The keys around the step.
        error: The redacted text of the first error of the step, or None.
    """
    return StepEvidence(
        diff=diff_listing(set(keys.before), set(keys.after)),
        leftover=len(keys.due & keys.after),
        dangling=len(keys.own - keys.after),
        neighbour_dangling=len(keys.neighbour - keys.after),
        error=error,
    )


def objects_line(case: str, keys: StepKeys, table_prefix: str) -> str:
    """Return the log line with the number of objects per kind of one maintenance step.

    Args:
        case: The name of the case.
        keys: The keys around the step.
        table_prefix: The key prefix of the own table, without a slash at the end.

    Returns:
        ``OBJECTS``, the case and a JSON object. It counts the removed, added and leftover objects, the objects under
        the own table that it does not refer to after the step, and the missing objects of both tables. A kind without
        objects is absent. ``other`` has the names of the counted objects of that kind.
    """
    directory = f"{table_prefix}/"
    groups = {
        "removed": keys.before - keys.after,
        "added": keys.after - keys.before,
        "leftover": keys.due & keys.after,
        "unreferenced": {key for key in keys.after - keys.own if key.startswith(directory)},
        "dangling": keys.own - keys.after,
        "neighbour_dangling": keys.neighbour - keys.after,
    }
    counts = {
        name: dict(sorted(Counter(object_kind(key, keys.delete_files) for key in group).items()))
        for name, group in groups.items()
    }
    others = {key for group in groups.values() for key in group if object_kind(key, keys.delete_files) == "other"}
    return f"OBJECTS {case} {json.dumps({**counts, 'other': sorted(key.removeprefix(directory) for key in others)})}"


def orphan_keys(table_prefix: str) -> set[str]:
    """Return the keys of the orphans to plant, one in the data directory and one in hash directories."""
    return {f"{table_prefix}/data/orphan.parquet", f"{table_prefix}/data/0000/0000/0000/00000000/orphan.parquet"}


def orphans_line(case: str, planted: Collection[str], after: Collection[str], table_prefix: str) -> str:
    """Return the log line that tells for each planted orphan whether it is ``gone`` or ``left``."""
    states = {key.removeprefix(f"{table_prefix}/"): "left" if key in after else "gone" for key in sorted(planted)}
    return f"ORPHANS {case} {json.dumps(states)}"


def control_error(table: str, found: tuple[object, object], expected: tuple[int, int]) -> str | None:
    """Return why a table does not have the expected rows, or None when it has them.

    Args:
        table: The name of the table.
        found: The row count and the number of characters in a full scan of a text column.
        expected: The same two numbers for the expected rows.
    """
    if found == expected:
        return None
    return f"{table}: count={found[0]} scanned characters={found[1]}, expected {expected[0]} and {expected[1]}"


def expire_error(table: str, snapshots: Collection[int]) -> str | None:
    """Return why an expire is not complete, or None when at most one snapshot is left.

    Args:
        table: The name of the table.
        snapshots: The ids of the snapshots after the expire.
    """
    if len(snapshots) <= 1:
        return None
    return f"{table}: {len(snapshots)} snapshots left after the expire, expected 1"


def rewrite_error(table: str, before: Collection[int], after: Collection[int]) -> str | None:
    """Return that a rewrite did nothing, or None when it added a snapshot.

    Args:
        table: The name of the table.
        before: The ids of the snapshots before the rewrite.
        after: The ids of the snapshots after the rewrite.
    """
    return None if set(after) - set(before) else f"{table}: the rewrite added no snapshot"


def lost_keys(before: Collection[str] | None, after: Collection[str] | None) -> frozenset[str] | None:
    """Return the keys to which a table no longer refers after a step, or None when they are unknown.

    Args:
        before: The keys to which the table referred before the step, or None when the read failed.
        after: The keys to which the table refers after the step, or None when the read failed.
    """
    return None if before is None or after is None else frozenset(before) - frozenset(after)


def drop_error(table: str, *, exists: bool) -> str | None:
    """Return that a dropped table is still in the catalog, or None when it is gone."""
    return f"{table}: still in the catalog after the drop" if exists else None


def overreach_error(removed: Collection[str], table_prefix: str) -> str | None:
    """Return that a step removed objects outside its own table, or None when it did not.

    Args:
        removed: The removed keys.
        table_prefix: The key prefix of the own table, without a slash at the end.
    """
    outside = sorted(key for key in removed if not key.startswith(f"{table_prefix}/"))
    return f"removed {len(outside)} objects outside the table, such as {outside[0]}" if outside else None


def is_multipart_etag(etag: str) -> bool:
    """Return whether an ETag ends in a part count, as that of a multipart upload does."""
    return MULTIPART_ETAG.search(etag) is not None


def checksum_clients(mode: str) -> tuple[ChecksumClient, ...]:
    """Return the clients that a checksum mode measures."""
    return ("trino",) if mode == TRINO_MODE else CHECKSUM_CLIENTS


def checksum_case(client: ChecksumClient, step: ChecksumStep, mode: str) -> str:
    """Return the case name of one step of a client in a checksum mode."""
    return f"{client} {step} mode={mode}"


def data_files(keys: Collection[str]) -> set[str]:
    """Return the keys that are data files."""
    return {key for key in keys if key.endswith(DATA_FILE_SUFFIX)}


def upload_summary(objects: Collection[StoredObject]) -> str:
    """Return the size of each object and the number of parts of its upload."""
    return ", ".join(
        f"{stored.size} bytes in {stored.etag.strip('"').rpartition('-')[2]} parts"
        if is_multipart_etag(stored.etag)
        else f"{stored.size} bytes in a single PUT"
        for stored in objects
    )


def small_result(case: str, added: Collection[str]) -> Result:
    """Judge a small write by the keys that it added.

    Returns:
        ``werkt`` when the write added a data file, else ``faalt``.
    """
    count = len(data_files(added))
    return Result(part="checksums", case=case, outcome="werkt" if count else "faalt", detail=f"data files={count}")


def multipart_result(case: str, objects: Collection[StoredObject]) -> Result:
    """Judge a large write by the data files that it added.

    Returns:
        ``werkt`` when at least one data file came from a multipart upload, else ``faalt``.
    """
    summary = upload_summary(objects)
    if any(is_multipart_etag(stored.etag) for stored in objects):
        return Result(part="checksums", case=case, outcome="werkt", detail=summary)
    detail = f"no multipart upload: {summary or 'no new data file'}"
    return Result(part="checksums", case=case, outcome="faalt", detail=detail)


def read_result(case: str, found: tuple[object, object], expected: tuple[int, int]) -> Result:
    """Judge a read by the row count and by the number of characters in a full scan of the text column.

    Returns:
        ``werkt`` when both are as expected, else ``faalt``.
    """
    detail = f"count={found[0]} scanned characters={found[1]}"
    if found == expected:
        return Result(part="checksums", case=case, outcome="werkt", detail=detail)
    detail = f"{detail}, expected {expected[0]} and {expected[1]}"
    return Result(part="checksums", case=case, outcome="faalt", detail=detail)


def delete_result(case: str, planted: Collection[str], diff: ListingDiff) -> Result:
    """Judge a request that must delete the planted objects and no other object.

    Args:
        case: The name of the case.
        planted: The keys to delete.
        diff: The listings before and after the request.

    Returns:
        ``werkt`` when exactly the planted objects are gone, else ``faalt``. The detail also counts new objects.
    """
    left = len(diff.kept.intersection(planted))
    other = len(diff.removed.difference(planted))
    detail = f"planted={len(planted)} left={left} other removed={other} added={len(diff.added)}"
    return Result(part="checksums", case=case, outcome="faalt" if left or other else "werkt", detail=detail)


def failed_result(case: str, error: str, stored: Collection[StoredObject] | None) -> Result:
    """Report a step that ended in an error.

    Args:
        case: The name of the case.
        error: The redacted error text.
        stored: The data files that the step added to the bucket before the error, or None when they are unknown.
    """
    summary = "unknown" if stored is None else upload_summary(stored)
    detail = f"{error}; data files stored before the error: {summary}" if summary else error
    return Result(part="checksums", case=case, outcome="faalt", detail=detail)


def uncommitted_files(view: TableView) -> frozenset[str]:
    """Return the data files in the listing to which the table does not refer."""
    return frozenset(data_files(view.listed - view.referenced))


def race_files(before: TableView, action: TableView, end: TableView) -> RaceFiles:
    """Decide which files were uncommitted at an orphan cleanup, which of them are gone and which references are broken.

    A job can commit or add a file between the first view and the cleanup. So a file that is still there and that is
    committed right after the cleanup does not count as uncommitted. A file that only the end shows as gone does count.

    Args:
        before: The table before the cleanup.
        action: The table right after the cleanup.
        end: The table after the job has ended.
    """
    seen = uncommitted_files(before)
    dangling = end.referenced - end.listed
    unseen = data_files(dangling - before.listed - before.referenced)
    return RaceFiles(
        uncommitted=(seen - (action.listed & action.referenced)) | unseen,
        removed=(seen - action.listed) | unseen,
        dangling=dangling,
    )


def race_result(case: str, files: RaceFiles, end: RaceEnd) -> Result:
    """Judge an orphan cleanup during the writes of a job.

    Args:
        case: The name of the case.
        files: What the cleanup did to the files.
        end: How the job and the scan ended.

    Returns:
        ``werkt`` when there was an uncommitted file, no reference is broken, the scan succeeds, the job ran until the
        spike cancelled it and there is no other error, else ``faalt``.
    """
    scan = "ok" if end.scan_error is None else "fout"
    detail = (
        f"uncommitted={len(files.uncommitted)} removed_uncommitted={len(files.removed)} "
        f"dangling={len(files.dangling)} scan={scan} job={end.job}"
    )
    errors = list(end.errors)
    if end.scan_error is not None:
        errors.append(f"scan: {end.scan_error}")
    if not files.uncommitted:
        errors.append(NO_UNCOMMITTED)
    works = not files.dangling and not errors and end.job == JOB_CANCELED
    return Result(part="race", case=case, outcome="werkt" if works else "faalt", detail="; ".join([detail, *errors]))


def retried[T](
    request: Callable[[], T], *, pause: Callable[[], object], report: Callable[[Exception], object]
) -> T | None:
    """Try a request ``REQUEST_ATTEMPTS`` times with a pause between the tries, and report each error.

    Returns:
        The answer, or None when every try fails.
    """
    for attempt in range(REQUEST_ATTEMPTS):
        if attempt:
            pause()
        try:
            return request()
        except Exception as err:  # noqa: BLE001 - the caller handles an error of its own that must survive
            report(err)
    return None


def cancel_and_wait(
    cancel: Callable[[], object],
    wait: Callable[[], str],
    *,
    pause: Callable[[], object],
    report: Callable[[Exception], object],
) -> str:
    """Cancel a job and wait until it ends. The cancel always goes first, and no error is raised.

    Args:
        cancel: Asks for the cancel. It can fail when the job has already ended.
        wait: Waits for the end of the job and returns its state.
        pause: Waits between two tries of the same request.
        report: Receives each error.

    Returns:
        The final state, or ``JOB_UNKNOWN`` when no wait succeeds.
    """
    retried(cancel, pause=pause, report=report)
    return retried(wait, pause=pause, report=report) or JOB_UNKNOWN


def wait_or_stop(wait: Callable[[], str], stop: Callable[[], object]) -> str:
    """Wait for the end of a job and return its state. On every error, stop the job and raise the error again."""
    try:
        return wait()
    except Exception:
        stop()
        raise
