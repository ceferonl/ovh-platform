# SPDX-License-Identifier: MPL-2.0
"""Spike #369: the pure functions of spikes/iceberg-s3/cases.py.

The test loads only cases.py.
"""

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = ROOT / "spikes" / "iceberg-s3" / "cases.py"
BUCKET = "srdp-iceberg-s3-spike-ab12"
OWN = "w/r1/ns-1/tbl-1"
HASH = "0101/0110/1001/10110010"
OVH_KEY_ID = "0123456789abcdef0123456789abcdef"
PYARROW_REFUSAL = (
    "When reading information for key 'x/y' in bucket 'bkt': "
    "AWS Error ACCESS_DENIED during HeadObject operation: No response body."
)


def load_cases() -> ModuleType:
    """Import cases.py of the spike by its file path."""
    spec = importlib.util.spec_from_file_location("iceberg_s3_cases", CASES_FILE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["iceberg_s3_cases"] = module
    spec.loader.exec_module(module)
    return module


cases = load_cases()


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("w/r1/ns-1/tbl-1/data/a.parquet", "table-prefix"),
        ("w/r1/ns-1/tbl-1/metadata/v1.json", "table-prefix"),
        (f"w/r1/ns-1/tbl-1/data/{HASH}/a.parquet", "table-prefix-hash"),
        (f"shared/r1/{HASH}/ns-1/tbl-1/a.parquet", "elsewhere"),
        ("w/r1/ns-1/tbl-10/data/a.parquet", "elsewhere"),
        ("w/r1/ns-1/tbl-1/data/x0101/0110/1001/10110010/a.parquet", "table-prefix"),
    ],
)
def test_placement(key: str, expected: str) -> None:
    """A key is under the table, under a hash in the table or elsewhere."""
    assert cases.placement(key, OWN) == expected


def test_table_properties_per_layout() -> None:
    """Only the hash layout sets a property."""
    assert cases.table_properties("default") == {}
    assert cases.table_properties("hash") == {"write.object-storage.enabled": "true"}


def test_reader_policy_own_prefix() -> None:
    """The policy names only the own table prefix."""
    assert cases.reader_policy(OWN) == {
        "objects": ["w/r1/ns-1/tbl-1/*"],
        "list_prefixes": ["w/r1/ns-1/tbl-1/", "w/r1/ns-1/tbl-1/*"],
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (PYARROW_REFUSAL, True),
        ("HTTP Error: HTTP GET error (HTTP 403 Forbidden)", True),
        ("An error occurred (AccessDenied) when calling the GetObject operation", True),
        ("PermissionError: Forbidden", True),
        ("S3Exception: denied (Service: S3, Status Code: 403, Request ID: x)", True),
        ("HTTP 404 NoSuchKey", False),
        ("HTTP 404 NoSuchKey: s3://bkt/data/00000-403-6f1c.parquet", False),
        ("HTTP 404 NoSuchKey: s3://bkt/data/403/a.parquet", False),
        ("Value for x-amz-checksum-mode header is invalid", False),
    ],
)
def test_is_refusal(text: str, expected: bool) -> None:  # noqa: FBT001
    """Only a 403 or an access denied code is a refusal."""
    assert cases.is_refusal(text) is expected


def test_access_works_when_only_own() -> None:
    """A reader that reads all own files and no other file works."""
    result = cases.access_result("hash", "boto3", cases.AccessCount(5, 0, ()), cases.AccessCount(0, 4, ()))
    assert result.outcome == "werkt"
    assert result.detail == "own allowed=5 denied=0, other allowed=0 denied=4"
    assert result.part == "layout"
    assert result.case == "hash boto3 reader"


@pytest.mark.parametrize(
    ("own", "other"),
    [
        ((5, 0, ()), (1, 3, ())),
        ((3, 2, ()), (0, 4, ())),
        ((5, 0, ()), (0, 0, ())),
        ((0, 0, ()), (0, 4, ())),
        ((5, 0, ()), (0, 3, ("HTTP 404 NoSuchKey",))),
        ((5, 0, ("HTTP 500 InternalError",)), (0, 4, ())),
    ],
    ids=["reads-other", "misses-own", "no-outside", "no-inside", "other-error", "own-error"],
)
def test_access_fails(
    own: tuple[int, int, tuple[str, ...]],
    other: tuple[int, int, tuple[str, ...]],
) -> None:
    """A wrong, missing or erroneous measurement fails, and the detail has every error."""
    result = cases.access_result("default", "duckdb", cases.AccessCount(*own), cases.AccessCount(*other))
    assert result.outcome == "faalt"
    for error in (*own[2], *other[2]):
        assert error in result.detail


def test_rows_differ_per_writer_and_table() -> None:
    """Each writer adds its own rows to each table, four for PyIceberg and two for the others."""
    counts = {writer: len(cases.rows_of(writer, "own")) for writer in cases.WRITERS}
    assert counts == {"pyiceberg": 4, "duckdb": 2, "trino": 2, "flink": 2}
    rows = [row for writer in cases.WRITERS for table in ("own", "other") for row in cases.rows_of(writer, table)]
    assert len(set(rows)) == 20
    assert len({row[0] for writer in cases.WRITERS for row in cases.rows_of(writer, "own")}) == 10


def test_sql_values() -> None:
    """Rows become the tuples of a VALUES clause."""
    assert cases.sql_values([(1, "a", "b", 7), (2, "c", "d", 8)]) == "(1, 'a', 'b', 7), (2, 'c', 'd', 8)"


def test_run_id_of() -> None:
    """The run id is the first directory of the warehouse."""
    assert cases.run_id_of("w/20261224-174933/ns-1/tbl-1") == "20261224-174933"
    with pytest.raises(ValueError, match="shared/r1"):
        cases.run_id_of("shared/r1/tbl-1")


def written(*keys: str) -> object:
    """Build the new keys of a write to the table ``own``."""
    return cases.WrittenFiles("own", OWN, frozenset(keys))


def test_write_shows_each_data_file() -> None:
    """A write in the table works, and the detail has the placement and the path of each data file."""
    result = cases.write_result(
        "hash", "trino", written(f"{OWN}/data/{HASH}/a.parquet", f"{OWN}/data/b.parquet", f"{OWN}/metadata/m.avro")
    )
    assert (result.part, result.case, result.outcome) == ("layout", "hash trino write", "werkt")
    assert result.detail == f"own: table-prefix-hash data/{HASH}/a.parquet, table-prefix data/b.parquet"


@pytest.mark.parametrize("stray", [f"shared/{HASH}/a.parquet", "w/r1/ns-1/tbl-2/metadata/m.avro"])
def test_write_elsewhere_fails(stray: str) -> None:
    """Any new file outside the table fails, and the detail has its full key."""
    result = cases.write_result("hash", "trino", written(f"{OWN}/data/a.parquet", stray))
    assert result.outcome == "faalt"
    assert f"elsewhere {stray}" in result.detail


def test_write_without_data_file_fails() -> None:
    """A write that adds only metadata fails."""
    result = cases.write_result("default", "flink", written(f"{OWN}/metadata/m.avro"))
    assert result.outcome == "faalt"
    assert result.detail == "own: no new data file"


def policy_rounds(*errors: dict[str, str]) -> list[object]:
    """Build one round per second, each with the errors of its operations."""
    return [cases.PolicyRound(float(index), round_errors) for index, round_errors in enumerate(errors)]


REFUSED = {"LIST": "HTTP 403"}
# One round per second, from the first allowed second to the one that completes the stretch.
STRETCH: list[dict[str, str]] = [{}] * (cases.ACTIVE_SECONDS + 1)


def test_policy_active_after_stretch() -> None:
    """A policy is active after an unbroken stretch of allowed rounds, counted from the last refusal."""
    assert cases.policy_active(policy_rounds(*STRETCH)) is True
    assert cases.policy_active(policy_rounds(REFUSED, *STRETCH)) is True
    assert cases.policy_active(policy_rounds(*STRETCH[1:])) is False
    assert cases.policy_active(policy_rounds({}, REFUSED, *STRETCH[1:])) is False
    assert cases.policy_active(policy_rounds(*STRETCH, REFUSED)) is False
    assert cases.policy_active([]) is False


def test_proven_policy_needs_one_round() -> None:
    """After an earlier full stretch one allowed round is enough, until a round is refused."""
    assert cases.policy_active(policy_rounds({}), proven=True) is True
    assert cases.policy_active([], proven=True) is False
    assert cases.policy_active(policy_rounds(REFUSED, {}), proven=True) is False
    assert cases.policy_active(policy_rounds(REFUSED, *STRETCH), proven=True) is True


def test_policy_result_active() -> None:
    """The detail has the time from which each operation stays allowed, and the number of rounds."""
    rounds = policy_rounds({"LIST": "HTTP 403", "HEAD": "HTTP 403"}, {}, REFUSED, *STRETCH)
    result = cases.policy_result("hash", cases.READER_OPERATIONS, rounds)
    assert (result.part, result.case, result.outcome) == ("layout", "hash policy active", "werkt")
    assert result.detail == (
        f"allowed without interruption since: GET 0.0 s, HEAD 1.0 s, LIST 3.0 s of waiting ({len(rounds)} rounds)"
    )


def test_policy_result_of_owner() -> None:
    """The result of the owner has its write operations too, and one round is enough for a proven policy."""
    result = cases.policy_result("owner", cases.OWNER_OPERATIONS, policy_rounds({}), proven=True)
    assert (result.case, result.outcome) == ("owner policy active", "werkt")
    assert result.detail == (
        "allowed without interruption since: PUT 0.0 s, GET 0.0 s, HEAD 0.0 s, LIST 0.0 s, DELETE 0.0 s "
        "of waiting (1 rounds)"
    )


def test_policy_result_inactive() -> None:
    """A policy that is not active fails with the errors of the last denied round."""
    result = cases.policy_result(
        "hash", cases.READER_OPERATIONS, policy_rounds({}, {"LIST": "HTTP 403 AccessDenied"}, {})
    )
    assert result.outcome == "faalt"
    assert result.detail == "not active after 2.0 s of waiting, last denied at 1.0 s: LIST HTTP 403 AccessDenied"


@pytest.mark.parametrize(
    ("attempt", "outcome", "detail"),
    [
        ((10, True, None, False), "werkt", "found=10"),
        ((8, False, None, False), "faalt", "found=8, differs from what the owner wrote"),
        ((0, True, None, False), "faalt", "found=0"),
        ((0, False, "HTTP 403", True), "faalt", "HTTP 403"),
    ],
    ids=["all", "incomplete", "empty", "refused"],
)
def test_own_read(attempt: tuple[int, bool, str | None, bool], outcome: str, detail: str) -> None:
    """A read of the own table works only when it gives everything."""
    result = cases.own_read_result("c", cases.ReadAttempt(*attempt))
    assert (result.part, result.case, result.outcome, result.detail) == ("layout", "c", outcome, detail)


@pytest.mark.parametrize(
    ("attempt", "own_readable", "outcome", "detail"),
    [
        ((0, False, "HTTP 403", True), True, "werkt", "refused: HTTP 403"),
        ((0, False, "HTTP 403", True), False, "faalt", "own not readable, so no proof: HTTP 403"),
        ((0, False, "HTTP 404", False), True, "faalt", "error without a refusal: HTTP 404"),
        ((0, False, None, False), True, "faalt", "not refused, found=0"),
        ((10, True, None, False), True, "faalt", "not refused, found=10"),
    ],
    ids=["refused", "own-unreadable", "other-error", "empty", "reads"],
)
def test_other_read(attempt: tuple[int, bool, str | None, bool], own_readable: bool, outcome: str, detail: str) -> None:  # noqa: FBT001
    """A read outside the own table works only as a refusal after the own table is readable."""
    result = cases.other_read_result("c", cases.ReadAttempt(*attempt), own_readable=own_readable)
    assert (result.part, result.case, result.outcome, result.detail) == ("layout", "c", outcome, detail)


def evidence(
    removed: int,
    *,
    leftover: int = 0,
    dangling: int = 0,
    neighbour_dangling: int = 0,
    error: str | None = None,
) -> object:
    """Build the evidence of a maintenance step that removed a number of keys."""
    diff = cases.diff_listing({f"k{index}" for index in range(removed)}, set())
    return cases.StepEvidence(diff, leftover, dangling, neighbour_dangling, error)


def test_maintenance_removed() -> None:
    """A removal that is expected and complete works."""
    result = cases.maintenance_result("c", evidence(2), expect_removed=True)
    assert result.outcome == "werkt"
    assert result.part == "maintenance"
    assert result.case == "c"
    assert result.detail == "removed=2 added=0 kept=0 leftover=0 dangling=0 neighbour_dangling=0"


def test_maintenance_leftover_fails() -> None:
    """A key that had to go and stayed fails."""
    result = cases.maintenance_result("c", evidence(2, leftover=1), expect_removed=True)
    assert result.outcome == "faalt"
    assert "leftover=1" in result.detail


def test_maintenance_unexpected() -> None:
    """A removal that is not expected fails."""
    result = cases.maintenance_result("c", evidence(1), expect_removed=False)
    assert result.outcome == "faalt"
    assert result.detail.endswith("(unexpected removal)")


def test_maintenance_nothing_removed() -> None:
    """No removal where one is expected fails."""
    result = cases.maintenance_result("c", evidence(0), expect_removed=True)
    assert result.outcome == "faalt"
    assert result.detail.endswith("(expected a removal)")


def test_maintenance_metadata_only() -> None:
    """A step without a removal works when none is expected."""
    assert cases.maintenance_result("c", evidence(0), expect_removed=False).outcome == "werkt"


def test_maintenance_dangling_fails() -> None:
    """A referenced file that is gone fails."""
    result = cases.maintenance_result("c", evidence(2, dangling=1), expect_removed=True)
    assert result.outcome == "faalt"


def test_maintenance_neighbour_fails() -> None:
    """A missing file of the neighbour table fails."""
    result = cases.maintenance_result("c", evidence(2, neighbour_dangling=1), expect_removed=True)
    assert result.outcome == "faalt"
    assert "neighbour_dangling=1" in result.detail


def test_maintenance_error_fails() -> None:
    """An error fails and is the detail."""
    result = cases.maintenance_result("c", evidence(0, error="x"), expect_removed=True)
    assert result.outcome == "faalt"
    assert result.detail == "x"


def test_key_of_strips_the_bucket() -> None:
    """A location in the bucket gives its key."""
    assert cases.key_of(f"s3://{BUCKET}/x/y", BUCKET) == "x/y"


def test_key_of_refuses_other_bucket() -> None:
    """A location in another bucket raises."""
    with pytest.raises(ValueError, match="other"):
        cases.key_of("s3://other/x", BUCKET)


def test_empty_refusal() -> None:
    """Only a bucket with the own prefix and a suffix may be emptied."""
    assert cases.empty_refusal(BUCKET) is None
    for bucket in ("", cases.SPIKE_BUCKET_PREFIX, "platform-iceberg-spike-ab12"):
        reason = cases.empty_refusal(bucket)
        assert reason is not None
        assert reason.startswith("refuse:")


def test_redact_hides_keys() -> None:
    """A 32-hex key id and each given value become the placeholder."""
    out = cases.redact(f"id={OVH_KEY_ID} secret=s3cr3t other=t0ken", {"s3cr3t", "t0ken", ""})
    assert out == "id=<key> secret=<key> other=<key>"


def test_clip_redacts_and_cuts() -> None:
    """The text is redacted, on one line and cut to the limit."""
    assert cases.clip(f"a {OVH_KEY_ID}\nnext", set(), 9) == "a <key> n"


def test_multipart_etag() -> None:
    """A part count after a dash marks a multipart upload."""
    assert cases.is_multipart_etag('"abc-3"') is True
    assert cases.is_multipart_etag('"abc"') is False


def test_result_line_is_json() -> None:
    """The line is RESULT and the four fields as JSON."""
    line = cases.result_line(cases.Result("layout", "c", "werkt met omweg", "één"))
    assert line.startswith("RESULT ")
    assert "één" in line
    assert json.loads(line.removeprefix("RESULT ")) == {
        "part": "layout",
        "case": "c",
        "outcome": "werkt met omweg",
        "detail": "één",
    }


JAVA_TRACE = (
    "org.apache.flink.table.gateway.service.utils.SqlExecutionException: Failed to execute\n"
    "\tat org.apache.flink.A.run(A.java:1)\n"
    "Caused by: java.io.IOException: close failed\n"
    "\tat org.apache.flink.B.run(B.java:2)\n"
    "Caused by: software.amazon.awssdk.services.s3.model.S3Exception: denied (Status Code: 403)\n"
    "\tat software.amazon.C.run(C.java:3)\n"
    "\t... 12 more\n"
)
SUPPRESSED = (
    "\tSuppressed: java.lang.IllegalStateException: close twice\n"
    "\t\tat org.apache.flink.D.run(D.java:4)\n"
    "\tCaused by: java.io.EOFException: suppressed cause\n"
    "\t\tat org.apache.flink.E.run(E.java:5)\n"
    "\t\t... 3 more\n"
)
# The suppressed block comes before the deepest cause, and after it.
SUPPRESSED_TRACE = JAVA_TRACE.replace("Caused by: software", f"{SUPPRESSED}Caused by: software") + SUPPRESSED
JAVA_CAUSE = "software.amazon.awssdk.services.s3.model.S3Exception: denied (Status Code: 403)"


@pytest.mark.parametrize(
    "text",
    [
        JAVA_TRACE,
        json.dumps({"errors": [JAVA_TRACE]}),
        SUPPRESSED_TRACE,
        json.dumps({"errors": [SUPPRESSED_TRACE]}),
    ],
    ids=["plain", "json", "suppressed", "suppressed-json"],
)
def test_root_cause_of_java_trace(text: str) -> None:
    """The deepest cause is found in a plain trace and in one inside a JSON body."""
    assert cases.root_cause(text) == JAVA_CAUSE


def test_root_cause_without_trace() -> None:
    """A text without a cause stays as it is."""
    assert cases.root_cause("HTTP 400 bad warehouse") == "HTTP 400 bad warehouse"


def test_checksum_clients_per_mode() -> None:
    """The mode crc32 is a setting of Trino, so only Trino runs in it."""
    clients = ("duckdb", "pyiceberg-pyarrow", "pyiceberg-fsspec", "trino", "flink")
    assert [cases.checksum_clients(mode) for mode in ("default", "request", "both")] == [clients] * 3
    assert cases.checksum_clients("crc32") == ("trino",)


def test_checksum_case_name() -> None:
    """The case has the client, the step and the mode."""
    assert cases.checksum_case("trino", "small", "crc32") == "trino small mode=crc32"


@pytest.mark.parametrize(
    ("added", "outcome", "detail"),
    [
        ({f"{OWN}/data/a.parquet", f"{OWN}/metadata/m.avro"}, "werkt", "data files=1"),
        ({f"{OWN}/metadata/m.avro"}, "faalt", "data files=0"),
        (set(), "faalt", "data files=0"),
    ],
)
def test_small_needs_data_file(added: set[str], outcome: str, detail: str) -> None:
    """A write without a new data file is no proof."""
    result = cases.small_result("trino small mode=both", added)
    assert (result.part, result.outcome, result.detail) == ("checksums", outcome, detail)


def test_multipart_shows_part_count() -> None:
    """One multipart object is enough, and the detail has the size and the parts of each object."""
    objects = [cases.StoredObject("a.parquet", 9_000_000, '"abc-2"'), cases.StoredObject("b.parquet", 10, '"abc"')]
    result = cases.multipart_result("trino multipart mode=both", objects)
    assert result.outcome == "werkt"
    assert result.detail == "9000000 bytes in 2 parts, 10 bytes in a single PUT"


@pytest.mark.parametrize("objects", [[], [cases.StoredObject("b.parquet", 10, '"abc"')]])
def test_multipart_needs_multipart_etag(objects: list[object]) -> None:
    """Without a multipart object the step did not measure a multipart upload."""
    result = cases.multipart_result("duckdb multipart mode=both", objects)
    assert result.outcome == "faalt"
    assert result.detail.startswith("no multipart upload")


def test_read_needs_expected_totals() -> None:
    """The count and the scanned characters must both be right."""
    case = "flink read mode=both"
    assert cases.read_result(case, (12, 432), (12, 432)).outcome == "werkt"
    for found in ((11, 432), (12, 431), (12, None)):
        assert cases.read_result(case, found, (12, 432)).outcome == "faalt"


def test_delete_needs_every_object_gone() -> None:
    """The planted objects must be gone, and no other object may be."""
    case = "trino delete mode=both"
    planted = {"a", "b"}
    assert cases.delete_result(case, planted, cases.diff_listing({"a", "b", "c"}, {"c"})).outcome == "werkt"
    left = cases.delete_result(case, planted, cases.diff_listing({"a", "b", "c"}, {"b", "c"}))
    assert (left.outcome, left.detail) == ("faalt", "planted=2 left=1 other removed=0 added=0")
    other = cases.delete_result(case, planted, cases.diff_listing({"a", "b", "c"}, set()))
    assert (other.outcome, other.detail) == ("faalt", "planted=2 left=0 other removed=1 added=0")


def test_delete_shows_added_object() -> None:
    """An object that the delete leaves behind, such as a directory marker, is in the detail."""
    result = cases.delete_result("c", {"d/a"}, cases.diff_listing({"d/a"}, {"d/"}))
    assert (result.outcome, result.detail) == ("werkt", "planted=1 left=0 other removed=0 added=1")


def test_failed_step_shows_uploads() -> None:
    """The detail tells which data files the service took before the error."""
    case = "pyiceberg-pyarrow multipart mode=default"
    stored = [cases.StoredObject("a.parquet", 9_000_000, '"abc-2"')]
    result = cases.failed_result(case, "OSError: x", stored)
    assert (result.outcome, result.detail) == (
        "faalt",
        "OSError: x; data files stored before the error: 9000000 bytes in 2 parts",
    )
    assert cases.failed_result(case, "OSError: x", []).detail == "OSError: x"


def test_failed_step_keeps_error() -> None:
    """The error stays in the detail when the lookup of the stored files failed too."""
    detail = cases.failed_result("c", "OSError: x", None).detail
    assert detail == "OSError: x; data files stored before the error: unknown"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("data/a.parquet", "data"),
        (f"data/{HASH}/a.parquet", "data"),
        ("data/deletes.parquet", "delete"),
        ("metadata/7-m0.avro", "manifest"),
        ("metadata/snap-7-1-x.avro", "manifest-list"),
        ("metadata/00001-x.gz.metadata.json", "metadata-json"),
        ("metadata/00001-x.metadata.json", "metadata-json"),
        ("metadata/q-x.stats", "statistics"),
        ("data/", "other"),
    ],
)
def test_object_kind(name: str, expected: str) -> None:
    """The name gives the kind, except for a delete file, which is known from the manifests."""
    assert cases.object_kind(f"{OWN}/{name}", {f"{OWN}/data/deletes.parquet"}) == expected


def step_keys(**changes: frozenset[str]) -> object:
    """Build the keys around a step on a table with one referenced file that changes nothing."""
    keys = {
        "before": frozenset({f"{OWN}/data/a.parquet"}),
        "after": frozenset({f"{OWN}/data/a.parquet"}),
        "due": frozenset(),
        "own": frozenset({f"{OWN}/data/a.parquet"}),
        "neighbour": frozenset(),
        "delete_files": frozenset(),
    }
    return cases.StepKeys(**{**keys, **changes})


def test_step_without_change() -> None:
    """A step that changes nothing has only kept keys."""
    result = cases.step_evidence(step_keys(), None)
    assert result == cases.StepEvidence(
        cases.diff_listing({f"{OWN}/data/a.parquet"}, {f"{OWN}/data/a.parquet"}), 0, 0, 0, None
    )


def test_step_leftover_only_due() -> None:
    """Only a due key that is still in the bucket is a leftover."""
    kept = frozenset({"a", "b", "c"})
    result = cases.step_evidence(step_keys(before=kept | {"d"}, after=kept, due=frozenset({"a", "b", "d"})), None)
    assert result.leftover == 2


def test_step_dangling_per_table() -> None:
    """A reference without an object counts for the table that has it."""
    keys = step_keys(after=frozenset({"a"}), own=frozenset({"a", "b"}), neighbour=frozenset({"a", "c", "d"}))
    result = cases.step_evidence(keys, "x")
    assert (result.dangling, result.neighbour_dangling, result.error) == (1, 2, "x")


def test_objects_line_counts_kinds() -> None:
    """The line counts per kind what went, came, stayed too long, has no reference or is missing."""
    deletes = f"{OWN}/data/deletes.parquet"
    keys = step_keys(
        before=frozenset({f"{OWN}/data/a.parquet", f"{OWN}/data/b.parquet", deletes}),
        after=frozenset({f"{OWN}/data/a.parquet", deletes, f"{OWN}/data/", f"{OWN}x/data/z.parquet"}),
        due=frozenset({f"{OWN}/data/b.parquet", deletes}),
        own=frozenset({f"{OWN}/data/a.parquet", f"{OWN}/metadata/7-m0.avro"}),
        neighbour=frozenset({f"{OWN}x/data/z.parquet", f"{OWN}x/metadata/snap-1.avro"}),
        delete_files=frozenset({deletes}),
    )
    word, case, text = cases.objects_line("c", keys, OWN).split(" ", 2)
    assert (word, case) == ("OBJECTS", "c")
    assert json.loads(text) == {
        "removed": {"data": 1},
        "added": {"data": 1, "other": 1},
        "leftover": {"delete": 1},
        "unreferenced": {"delete": 1, "other": 1},
        "dangling": {"manifest": 1},
        "neighbour_dangling": {"manifest-list": 1},
        "other": ["data/"],
    }


def test_orphan_keys_in_both_layouts() -> None:
    """One orphan is directly in the data directory and one is in hash directories."""
    keys = cases.orphan_keys(OWN)
    assert {cases.placement(key, OWN) for key in keys} == {"table-prefix", "table-prefix-hash"}
    assert len(keys) == 2


def test_orphans_line_tells_each() -> None:
    """The line tells for each orphan whether it is gone."""
    first, second = sorted(cases.orphan_keys(OWN))
    line = cases.orphans_line("c", {first, second}, {first}, OWN)
    assert line == ('ORPHANS c {"data/0000/0000/0000/00000000/orphan.parquet": "left", "data/orphan.parquet": "gone"}')


@pytest.mark.parametrize(
    ("found", "expected"),
    [
        ((9, 48), None),
        ((10, 48), "count=10 scanned characters=48, expected 9 and 48"),
        ((9, None), "expected 9 and 48"),
    ],
)
def test_control_error(found: tuple[object, object], expected: str | None) -> None:
    """A control is an error when the count or the scan differs."""
    error = cases.control_error("by_trino", found, (9, 48))
    assert error is None if expected is None else expected in error


def test_expire_leaves_one_snapshot() -> None:
    """An expire that leaves an old snapshot is not complete."""
    assert cases.expire_error("by_trino", {7}) is None
    assert cases.expire_error("by_trino", {5, 6, 7}) == "by_trino: 3 snapshots left after the expire, expected 1"


def test_rewrite_needs_new_snapshot() -> None:
    """A rewrite without a new snapshot did nothing, also when the table lost a snapshot."""
    assert cases.rewrite_error("by_trino", {1, 2}, {1, 2, 3}) is None
    for after in ({1, 2}, {2}):
        assert cases.rewrite_error("by_trino", {1, 2}, after) == "by_trino: the rewrite added no snapshot"


def test_lost_keys_need_both_reads() -> None:
    """The lost keys are unknown, and not empty, when a read before or after the step failed."""
    assert cases.lost_keys({"a", "b"}, {"b", "c"}) == {"a"}
    assert cases.lost_keys({"a"}, {"a"}) == frozenset()
    assert cases.lost_keys(None, {"a"}) is None
    assert cases.lost_keys({"a"}, None) is None


def test_drop_needs_table_gone() -> None:
    """A dropped table that the catalog still has is an error."""
    assert cases.drop_error("by_trino", exists=False) is None
    assert cases.drop_error("by_trino", exists=True) == "by_trino: still in the catalog after the drop"


def test_removal_outside_table() -> None:
    """A removed key outside the directory of the own table is an error, also with a longer name."""
    own = f"{OWN}/data/a.parquet"
    others = {f"{OWN}0/data/b.parquet", "w/r1/ns-1/tbl-2/data/c.parquet"}
    assert cases.overreach_error({own}, OWN) is None
    assert cases.overreach_error(set(), OWN) is None
    assert cases.overreach_error({own, *others}, OWN) == (
        f"removed 2 objects outside the table, such as {OWN}0/data/b.parquet"
    )


def table_view(listed: set[str], referenced: set[str]) -> object:
    """Return a view of a table with data files, named by one letter."""
    return cases.TableView(
        *(frozenset(f"{OWN}/data/{name}.parquet" for name in names) for names in (listed, referenced))
    )


def test_uncommitted_only_data_files() -> None:
    """A data file without a reference is uncommitted, and a manifest without one does not count."""
    data = f"{OWN}/data/b.parquet"
    listed = frozenset({f"{OWN}/data/a.parquet", data, f"{OWN}/metadata/flink-1.avro"})
    view = cases.TableView(listed, frozenset({f"{OWN}/data/a.parquet"}))
    assert cases.uncommitted_files(view) == {data}


@pytest.mark.parametrize(
    ("action", "end", "expected"),
    [
        # Nothing goes, and the job commits both files later.
        ((set("abc"), set("a")), (set("abcd"), set("abcd")), (2, 0, 0)),
        # Both files go, and the job still commits them.
        ((set("a"), set("a")), (set("ad"), set("abcd")), (2, 2, 2)),
        # Both files go, and the job fails before it commits them.
        ((set("a"), set("a")), (set("a"), set("a")), (2, 2, 0)),
        # The job commits b before the action, so only c is uncommitted at the action.
        ((set("ab"), set("ab")), (set("ab"), set("abc")), (1, 1, 1)),
        # The job commits b and c during the action, after the action removed them.
        ((set("a"), set("abc")), (set("a"), set("abc")), (2, 2, 2)),
        # The action removes x, which arrived after the listing before the action.
        ((set("abc"), set("a")), (set("abc"), set("abcx")), (3, 1, 1)),
        # The action removes a committed file, which is damage but not an uncommitted file.
        ((set("bc"), set("a")), (set("bc"), set("abc")), (2, 0, 1)),
    ],
)
def test_race_files(
    action: tuple[set[str], set[str]], end: tuple[set[str], set[str]], expected: tuple[int, int, int]
) -> None:
    """The state after the action decides which files were uncommitted, and the end state which references are broken."""
    files = cases.race_files(table_view(set("abc"), set("a")), table_view(*action), table_view(*end))
    assert (len(files.uncommitted), len(files.removed), len(files.dangling)) == expected


def test_race_missing_manifest_dangles() -> None:
    """A manifest that is gone is damage, and it is no uncommitted data file."""
    manifest = f"{OWN}/metadata/m0.avro"
    view = table_view(set("abc"), set("a"))
    end = cases.TableView(view.listed, view.referenced | {manifest})
    files = cases.race_files(view, view, end)
    assert files.dangling == {manifest}
    assert files.removed == frozenset()


def race_files(uncommitted: int = 4, removed: int = 0, dangling: int = 0) -> object:
    """Return race files with the given counts."""
    return cases.RaceFiles(*(frozenset(map(str, range(count))) for count in (uncommitted, removed, dangling)))


def test_race_works_without_damage() -> None:
    """A race without a broken reference and with a good scan works."""
    result = cases.race_result("c", race_files(), cases.RaceEnd("CANCELED", None))
    assert (result.part, result.outcome) == ("race", "werkt")
    assert result.detail == "uncommitted=4 removed_uncommitted=0 dangling=0 scan=ok job=CANCELED"


@pytest.mark.parametrize(
    ("files", "end", "expected"),
    [
        (race_files(removed=4, dangling=4), cases.RaceEnd("CANCELED", None), "dangling=4 scan=ok job=CANCELED"),
        (race_files(), cases.RaceEnd("CANCELED", "HTTP 404"), "scan=fout job=CANCELED; scan: HTTP 404"),
        (race_files(removed=4), cases.RaceEnd("FAILED", None, ("job: gone",)), "scan=ok job=FAILED; job: gone"),
        (race_files(), cases.RaceEnd("FINISHED", None), "job=FINISHED"),
        (race_files(), cases.RaceEnd("CANCELED", None, ("action: refused",)), "job=CANCELED; action: refused"),
        (race_files(uncommitted=0), cases.RaceEnd("CANCELED", None), "job=CANCELED; no uncommitted files seen"),
    ],
)
def test_race_fails(files: object, end: object, expected: str) -> None:
    """A broken reference, a failed scan, a job that ends itself, an error or no uncommitted file fails the race."""
    result = cases.race_result("c", files, end)
    assert result.outcome == "faalt"
    assert result.detail.endswith(expected)


def scripted(calls: list[str], name: str, outcomes: list[str | Exception]) -> Callable[[], str]:
    """Return a request that logs its name in the calls and gives the next outcome each time."""
    waiting = iter(outcomes)

    def request() -> str:
        calls.append(name)
        outcome = next(waiting)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return request


@pytest.mark.parametrize(
    ("cancels", "waits", "expected_calls", "expected_state"),
    [
        (["ok"], ["CANCELED"], ["cancel", "wait"], "CANCELED"),
        # The first status request fails.
        (["ok"], [OSError("s1"), "CANCELED"], ["cancel", "wait", "pause", "wait"], "CANCELED"),
        # The first cancel fails, also with an error that is no OSError.
        ([ValueError("c1"), "ok"], ["CANCELED"], ["cancel", "pause", "cancel", "wait"], "CANCELED"),
        # The JobManager refuses each cancel, because the job has already ended.
        (
            [RuntimeError("c1"), RuntimeError("c2"), RuntimeError("c3")],
            ["FAILED"],
            ["cancel", "pause", "cancel", "pause", "cancel", "wait"],
            "FAILED",
        ),
        # No status request succeeds.
        (
            ["ok"],
            [OSError("s1"), OSError("s2"), OSError("s3")],
            ["cancel", "wait", "pause", "wait", "pause", "wait"],
            "UNKNOWN",
        ),
    ],
)
def test_cancel_then_wait(
    cancels: list[str | Exception], waits: list[str | Exception], expected_calls: list[str], expected_state: str
) -> None:
    """The cancel always goes first, each request is tried again, and every error is reported and not raised."""
    calls: list[str] = []
    errors: list[Exception] = []
    state = cases.cancel_and_wait(
        scripted(calls, "cancel", cancels),
        scripted(calls, "wait", waits),
        pause=lambda: calls.append("pause"),
        report=errors.append,
    )
    assert (state, calls) == (expected_state, expected_calls)
    assert errors == [outcome for outcome in (*cancels, *waits) if isinstance(outcome, Exception)]


@pytest.mark.parametrize("error", [TimeoutError("t"), RuntimeError("HTTP 500"), ValueError("no json")])
def test_failed_wait_stops_the_job(error: Exception) -> None:
    """Every error of the wait stops the job once and is raised again."""
    calls: list[str] = []
    with pytest.raises(type(error)) as raised:
        cases.wait_or_stop(scripted(calls, "wait", [error]), scripted(calls, "stop", ["CANCELED"]))
    assert raised.value is error
    assert calls == ["wait", "stop"]


def test_ended_job_is_not_stopped() -> None:
    """A wait that gives a state stops nothing."""
    calls: list[str] = []
    assert cases.wait_or_stop(scripted(calls, "wait", ["FAILED"]), scripted(calls, "stop", [])) == "FAILED"
    assert calls == ["wait"]
