# SPDX-License-Identifier: MPL-2.0
"""Spike #164: the pure functions of spikes/storage-access/cases.py.

The test loads only cases.py, because spike.py needs boto3 and PyIceberg, which are not in uv.lock.
"""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

CASES_FILE = Path(__file__).resolve().parents[2] / "spikes" / "storage-access" / "cases.py"
OVH_KEY_ID = "0123456789abcdef0123456789abcdef"
TWO_LAYER_CASES = 12


def load_cases() -> ModuleType:
    """Import cases.py of the spike by its file path."""
    spec = importlib.util.spec_from_file_location("storage_access_cases", CASES_FILE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["storage_access_cases"] = module
    spec.loader.exec_module(module)
    return module


cases = load_cases()


def test_redact_hides_access_key_ids() -> None:
    """A known key id in the text becomes <key>."""
    assert cases.redact("denied for AKIA123 now", {"AKIA123"}) == "denied for <key> now"


def test_redact_hides_unknown_ovh_key_ids() -> None:
    """A 32-character lowercase hex string becomes <key>, also when the set does not name it."""
    assert cases.redact(f"key {OVH_KEY_ID} refused", set()) == "key <key> refused"


def test_redact_ignores_empty_key_ids() -> None:
    """An empty string in the set does not change the text."""
    assert cases.redact("nothing secret", {""}) == "nothing secret"


def test_prefix_expectations_cover_other_layers() -> None:
    """Two layers give 12 cases; only a key on its own layer is allowed."""
    expectations = cases.layer_policy_expectations(["bronze", "silver"])
    assert len(expectations) == TWO_LAYER_CASES
    assert {case.operation for case in expectations} == {"get", "put", "list"}
    assert {(case.key_layer, case.target_layer) for case in expectations} == {
        ("bronze", "bronze"),
        ("bronze", "silver"),
        ("silver", "bronze"),
        ("silver", "silver"),
    }
    for case in expectations:
        assert case.allowed is (case.key_layer == case.target_layer)


def test_classify_denied_as_expected_works() -> None:
    """A denied case with AccessDenied works; without an error it fails."""
    case = cases.PrefixCase(key_layer="bronze", target_layer="silver", operation="get", allowed=False)
    assert cases.classify(case, "AccessDenied").outcome == "werkt"
    assert cases.classify(case, None).outcome == "faalt"


def test_classify_allowed_case() -> None:
    """An allowed case works without an error and fails with AccessDenied."""
    case = cases.PrefixCase(key_layer="silver", target_layer="silver", operation="put", allowed=True)
    assert cases.classify(case, None).outcome == "werkt"
    assert cases.classify(case, "AccessDenied").outcome == "faalt"


def test_classify_other_error_fails() -> None:
    """A denied case with an error other than AccessDenied fails and names the code."""
    case = cases.PrefixCase(key_layer="bronze", target_layer="silver", operation="get", allowed=False)
    result = cases.classify(case, "NoSuchKey")
    assert result.outcome == "faalt"
    assert "NoSuchKey" in result.detail


def test_classify_names_part_and_case() -> None:
    """The result belongs to the prefix part and names key, operation and target."""
    case = cases.PrefixCase(key_layer="bronze", target_layer="silver", operation="list", allowed=False)
    result = cases.classify(case, "AccessDenied")
    assert result.part == "prefix"
    assert result.case == "bronze list silver"


def test_classify_whole_bucket_listing() -> None:
    """A case with an empty target layer names the whole bucket."""
    case = cases.PrefixCase(key_layer="gold", target_layer="", operation="list", allowed=False)
    assert cases.classify(case, "AccessDenied").case == "gold list <bucket>"


def test_isolation_403_works() -> None:
    """A read with the other key that S3 refuses with 403 proves the isolation."""
    result = cases.classify_isolation("HTTP Error: HTTP GET error on 's3://b/silver/x.parquet' (HTTP 403)")
    assert result.outcome == "werkt"


def test_isolation_read_succeeds_fails() -> None:
    """A read with the other key that succeeds fails the case."""
    result = cases.classify_isolation(None)
    assert result.outcome == "faalt"
    assert not result.detail.startswith("ongeldige meting")


def test_isolation_other_error_is_invalid() -> None:
    """Another error, such as a lock conflict, is an invalid measurement."""
    result = cases.classify_isolation("ResourceInUseException: Unique file handle conflict")
    assert result.outcome == "faalt"
    assert result.detail.startswith("ongeldige meting: ")


def test_result_line_is_json() -> None:
    """A result line starts with RESULT and holds part, case, outcome and detail."""
    line = cases.result_line(cases.Result(part="sts", case="get_caller_identity", outcome="faalt", detail="x"))
    assert line.startswith("RESULT ")
    assert json.loads(line.removeprefix("RESULT ")) == {
        "part": "sts",
        "case": "get_caller_identity",
        "outcome": "faalt",
        "detail": "x",
    }


CLIP_LIMIT = 400
STRADDLE_OFFSET = 390
KNOWN_KEY_ID = "AKIASTRADDLEKEY0123456789"
SCRIPT_START = 1_000.0


def assert_no_fragment(text: str, key: str) -> None:
    """Assert that no 8-character fragment of the key is in the text."""
    for start in range(len(key) - 7):
        assert key[start : start + 8] not in text


def test_clip_redacts_key_across_limit() -> None:
    """A known key that straddles the limit leaves no fragment after clipping."""
    text = "x" * STRADDLE_OFFSET + KNOWN_KEY_ID + " tail"
    clipped = cases.clip(text, {KNOWN_KEY_ID}, CLIP_LIMIT)
    assert len(clipped) <= CLIP_LIMIT
    assert_no_fragment(clipped, KNOWN_KEY_ID)


def test_clip_redacts_ovh_key_across_limit() -> None:
    """An unknown 32-hex key that straddles the limit leaves no fragment after clipping."""
    text = "x" * STRADDLE_OFFSET + OVH_KEY_ID + " tail"
    clipped = cases.clip(text, set(), CLIP_LIMIT)
    assert len(clipped) <= CLIP_LIMIT
    assert_no_fragment(clipped, OVH_KEY_ID)


def test_clip_puts_text_on_one_line() -> None:
    """Clipping joins the lines and the runs of spaces of the text."""
    assert cases.clip("a\n  b\tc", set(), CLIP_LIMIT) == "a b c"


def test_revoke_clock_uses_revoked_at() -> None:
    """A valid revocation time is the start of the clock."""
    assert cases.revoke_clock("990", SCRIPT_START) == (990.0, True)


def test_revoke_clock_falls_back_to_start() -> None:
    """A missing or invalid revocation time falls back to the script start."""
    assert cases.revoke_clock(None, SCRIPT_START) == (SCRIPT_START, False)
    assert cases.revoke_clock("", SCRIPT_START) == (SCRIPT_START, False)
    assert cases.revoke_clock("soon", SCRIPT_START) == (SCRIPT_START, False)


SPIKE_BUCKET = "srdp-hhs-storage-access-spike-1a2b3c4d"
ICEBERG_BUCKET = "srdp-hhs-iceberg-spike-4a0b4a9c"


def test_empty_refusal_allows_own_bucket() -> None:
    """A spike bucket with the spike prefix that differs from the other bucket may be emptied."""
    assert cases.empty_refusal(SPIKE_BUCKET, ICEBERG_BUCKET) is None


def test_empty_refusal_foreign_prefix() -> None:
    """A bucket without the spike prefix is refused, and the reason names it."""
    reason = cases.empty_refusal(ICEBERG_BUCKET, "other-bucket")
    assert reason is not None
    assert ICEBERG_BUCKET in reason


def test_empty_refusal_same_bucket() -> None:
    """A spike bucket equal to the other bucket is refused, also with the spike prefix."""
    assert cases.empty_refusal(SPIKE_BUCKET, SPIKE_BUCKET) is not None


def test_empty_refusal_bare_prefix() -> None:
    """The bare prefix without a suffix is refused."""
    assert cases.empty_refusal("srdp-hhs-storage-access-spike-", ICEBERG_BUCKET) is not None


def test_key_refusal_codes() -> None:
    """Only the three S3 codes for a bad or denied key count as a refusal of a revoked key."""
    for code in ("InvalidAccessKeyId", "SignatureDoesNotMatch", "AccessDenied"):
        assert cases.is_key_refusal(code)
    for code in ("HTTP 404", "NoSuchBucket", "SlowDown", "HTTP 503", ""):
        assert not cases.is_key_refusal(code)
