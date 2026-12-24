# SPDX-License-Identifier: MPL-2.0
"""Spike #369: the pure functions of spikes/iceberg-s3/cases.py.

The test loads only cases.py.
"""

import importlib.util
import json
import sys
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
    for bucket in ("", cases.SPIKE_BUCKET_PREFIX, "srdp-hhs-iceberg-spike-ab12"):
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
