# SPDX-License-Identifier: MPL-2.0
"""Spike #368: the pure functions of spikes/ducklake-s3/cases.py.

The test loads only cases.py.
"""

import importlib.util
import os
import sys
import tomllib
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = ROOT / "spikes" / "ducklake-s3" / "cases.py"
OVH_KEY_ID = "0123456789abcdef0123456789abcdef"
COMBINATIONS = {
    (client, label) for client in ("dlt-s3fs", "boto3", "duckdb-httpfs", "polars") for label in ("lock", "newest")
}
BOTH_CHECKSUM_CLIENTS = ("dlt-s3fs", "boto3")
MATRIX_ROWS = 12
LOCK_ROWS_WITH_LOCK_PIN = 4
LONG_HEX = "0123456789abcdef0123456789abcdef0123456789abcdef"


def load_cases() -> ModuleType:
    """Import cases.py of the spike by its file path."""
    spec = importlib.util.spec_from_file_location("ducklake_s3_cases", CASES_FILE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["ducklake_s3_cases"] = module
    spec.loader.exec_module(module)
    return module


cases = load_cases()


def locked_version(name: str) -> str:
    """Return the version of a package in uv.lock."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return next(p["version"] for p in lock["package"] if p["name"] == name)


def test_diff_listing_splits_keys() -> None:
    """Keys split into removed, added and kept."""
    diff = cases.diff_listing({"a", "b"}, {"b", "c"})
    assert diff.removed == {"a"}
    assert diff.added == {"c"}
    assert diff.kept == {"b"}


def test_maintenance_removed_as_expected() -> None:
    """A function that removes files as expected works."""
    diff = cases.ListingDiff(removed=frozenset({"x"}), added=frozenset(), kept=frozenset())
    result = cases.maintenance_result("ducklake_delete_orphaned_files", diff, expect_removed=True, error=None)
    assert result.outcome == "werkt"
    assert result.part == "maintenance"
    assert result.case == "ducklake_delete_orphaned_files"
    assert "removed=1" in result.detail


def test_maintenance_nothing_removed_fails() -> None:
    """A function that must remove files and removes none fails."""
    diff = cases.diff_listing({"a"}, {"a"})
    assert cases.maintenance_result("f", diff, expect_removed=True, error=None).outcome == "faalt"


def test_maintenance_unexpected_removal_fails() -> None:
    """A function that may not remove files and does fails."""
    diff = cases.diff_listing({"a"}, set())
    assert cases.maintenance_result("f", diff, expect_removed=False, error=None).outcome == "faalt"


def test_maintenance_error_fails() -> None:
    """An error fails the result and shows in the detail."""
    error = "Catalog Error: Table Function ... does not exist"
    diff = cases.diff_listing(set(), set())
    result = cases.maintenance_result("f", diff, expect_removed=True, error=error)
    assert result.outcome == "faalt"
    assert error in result.detail


def test_concurrency_all_rows_works() -> None:
    """All expected rows and no error works."""
    result = cases.concurrency_result("twee schrijvers insert", 200, 200, [])
    assert result.outcome == "werkt"
    assert result.part == "concurrency"
    assert result.case == "twee schrijvers insert"


def test_concurrency_lost_rows_fails() -> None:
    """Fewer rows than expected fails, also when every error was retried."""
    result = cases.concurrency_result("c", 190, 200, ["retried: conflict"])
    assert result.outcome == "faalt"
    assert "190" in result.detail


def test_concurrency_retried_conflict_is_detour() -> None:
    """All rows after retried conflicts is a detour, and the detail counts them."""
    result = cases.concurrency_result("c", 200, 200, ["retried: a", "retried: b"])
    assert result.outcome == "werkt met omweg"
    assert "2 conflicts solved by retry" in result.detail
    assert cases.concurrency_result("c", 200, 200, ["retried: a", "plain error"]).outcome == "faalt"


def test_concurrency_detail_quotes_first_stayed_error() -> None:
    """Lost rows name the retried and stayed counts and quote the first error that stayed."""
    errors = ["retried: conflict one", "TransactionException: stayed one", "IOException: stayed two"]
    detail = cases.concurrency_result("c", 190, 200, errors).detail
    assert "1 retried" in detail
    assert "2 stayed" in detail
    assert "TransactionException: stayed one" in detail
    assert "IOException: stayed two" not in detail


def test_concurrency_detail_quotes_retried_without_stayed() -> None:
    """Lost rows with only retried errors quote the first retried one, clipped."""
    detail = cases.concurrency_result("c", 190, 200, ["retried: " + "x" * 1000]).detail
    assert "1 retried" in detail
    assert "0 stayed" in detail
    assert len(detail) < 500


def test_concurrency_rows_label_names_the_sum() -> None:
    """The label of the count is replaceable, so an update case says ``sum_n``."""
    detail = cases.concurrency_result("c", 3400, 4000, [], rows_label="sum_n").detail
    assert detail.startswith("sum_n=3400 expected=4000")
    assert "rows=" not in detail


def test_virtual_host_endpoint_puts_bucket_first() -> None:
    """The bucket becomes the first host label and the scheme stays."""
    url = cases.virtual_host_endpoint("https://s3.gra.io.cloud.ovh.net", "my-bucket")
    assert url == "https://my-bucket.s3.gra.io.cloud.ovh.net"


def test_orphans_and_dangling() -> None:
    """Objects without catalog entry are orphans, entries without object dangle."""
    assert cases.orphans({"a", "b"}, {"b", "c"}) == {"a"}
    assert cases.dangling({"a", "b"}, {"b", "c"}) == {"c"}


def test_empty_refusal_own_bucket() -> None:
    """A bucket with the own prefix may be emptied."""
    assert cases.empty_refusal("srdp-hhs-ducklake-s3-spike-1a2b3c4d") is None


def test_empty_refusal_foreign_bucket() -> None:
    """A bucket of another spike is refused."""
    for bucket in ("srdp-hhs-storage-access-spike-1a2b3c4d", "srdp-hhs-iceberg-spike-4a0b4a9c"):
        reason = cases.empty_refusal(bucket)
        assert reason is not None
        assert reason.startswith("refuse:")


def test_empty_refusal_bare_prefix() -> None:
    """The bare prefix is refused."""
    reason = cases.empty_refusal(cases.SPIKE_BUCKET_PREFIX)
    assert reason is not None
    assert reason.startswith("refuse:")


def test_matrix_covers_clients() -> None:
    """The matrix has every client and label, with both checksum settings where needed."""
    matrix = cases.CLIENT_MATRIX
    assert len(matrix) == MATRIX_ROWS
    assert {(row.client, row.label) for row in matrix} == COMBINATIONS
    for client in BOTH_CHECKSUM_CLIENTS:
        for label in ("lock", "newest"):
            flags = {r.checksum_env for r in matrix if (r.client, r.label) == (client, label)}
            assert flags == {True, False}


def test_matrix_lock_pins_match_uv_lock() -> None:
    """The lock rows pin the version that uv.lock has."""
    expected = {"duckdb-httpfs": "duckdb", "polars": "polars", "dlt-s3fs": "dlt"}
    lock_rows = [row for row in cases.CLIENT_MATRIX if row.label == "lock" and row.client in expected]
    assert len(lock_rows) == LOCK_ROWS_WITH_LOCK_PIN
    for row in lock_rows:
        name = expected[row.client]
        assert any(pin.startswith(name) and pin.endswith(f"=={locked_version(name)}") for pin in row.pins)


def test_uv_args_runs_clients_py() -> None:
    """The uv command runs clients.py with the client and the pins."""
    row = next(r for r in cases.CLIENT_MATRIX if (r.client, r.label) == ("duckdb-httpfs", "lock"))
    args = cases.uv_args(row)
    assert args[-3:] == ["python", "clients.py", row.client]
    assert "--with=duckdb==2.0.0" in args


def test_clip_hides_key_in_output() -> None:
    """A key and a newline do not survive clip."""
    out = cases.clip(f"error {OVH_KEY_ID}\nnext", set(), 200)
    assert OVH_KEY_ID not in out
    assert "\n" not in out


def test_redact_masks_explicit_long_value() -> None:
    """A 48-hex value in key_ids is masked whole, which the 32-hex pattern alone cannot do."""
    out = cases.redact(f"value={LONG_HEX} end", {LONG_HEX})
    assert out == "value=<key> end"
    assert LONG_HEX[32:] not in out


def test_clip_cuts_at_limit() -> None:
    """The result is at most limit characters long."""
    assert cases.clip("a b " * 50, set(), 10) == "a b a b a "[:10]
    assert len(cases.clip("x" * 500, set(), 200)) == 200


def test_without_path_entry_removes_directory() -> None:
    """Only the entries equal to the directory leave PATH."""
    path = os.pathsep.join(["/venv/bin", "/usr/bin", "/venv/bin/sub"])
    assert cases.without_path_entry(path, "/venv/bin") == os.pathsep.join(["/usr/bin", "/venv/bin/sub"])


def test_restore_clean_works() -> None:
    """Right rows and no dangling or orphan keys works."""
    result = cases.restore_result("s", rows_ok=True, dangling_keys=frozenset(), orphan_keys=frozenset())
    assert (result.part, result.case, result.outcome) == ("restore", "s", "werkt")


def test_restore_orphans_is_detour() -> None:
    """Right rows and only orphans works with a detour."""
    result = cases.restore_result("s", rows_ok=True, dangling_keys=frozenset(), orphan_keys=frozenset({"a"}))
    assert result.outcome == "werkt met omweg"
    assert "orphans=1" in result.detail


def test_restore_dangling_fails() -> None:
    """A dangling key or wrong rows fails and shows both counts."""
    result = cases.restore_result("s", rows_ok=True, dangling_keys=frozenset({"a", "b"}), orphan_keys=frozenset({"c"}))
    assert result.outcome == "faalt"
    assert "dangling=2" in result.detail
    assert "orphans=1" in result.detail
    wrong = cases.restore_result("s", rows_ok=False, dangling_keys=frozenset(), orphan_keys=frozenset())
    assert wrong.outcome == "faalt"
