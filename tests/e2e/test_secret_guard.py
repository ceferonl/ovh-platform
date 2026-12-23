"""Offline tests for the secret checks in `e2e/secret_guard.py`."""

from pathlib import Path
from urllib.parse import quote

import pytest
from secret_guard import (
    MIN_KNOWN_LENGTH,
    Finding,
    MediaReport,
    NavigationError,
    SecretGuard,
    UnsafeEnvironmentError,
    check_debug_env,
    check_media_metadata,
    check_navigation,
    load_known_secrets,
    probe_page,
    probe_value,
)

FAKE = "nep" + "geheim" + "-" + "x" * 12
FAKE_JWT = "eyJ" + "a" * 20 + "." + "b" * 20


@pytest.fixture
def guard() -> SecretGuard:
    return SecretGuard({"KEY": FAKE})


def test_finds_known_value_in_text(guard):
    assert guard.scan(f"before {FAKE} after", "p") == [Finding("KEY", "p")]


def test_clean_text_has_no_finding(guard):
    assert guard.scan("nothing here", "p") == []


def test_finds_value_split_over_lines(guard):
    assert guard.scan(FAKE[:9] + "\n  " + FAKE[9:], "p") == [Finding("KEY", "p")]


def test_finds_value_in_url_encoded_form():
    value = FAKE + "+/="
    url = f"https://dagster.d.test/runs?x={quote(value, safe='')}"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_encoded_in_url_path():
    value = FAKE + "+/="
    url = f"https://dagster.d.test/{quote(value, safe='')}/x"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_in_plain_url(guard):
    assert Finding("KEY", "u") in guard.scan_url(f"https://d.test/{FAKE}", "u")


def test_finding_hides_value(guard):
    findings = guard.scan(FAKE, "p")
    assert FAKE not in str(findings[0])
    assert FAKE not in repr(findings)
    assert str(findings[0]) == "KEY in p"


def test_short_value_is_ignored():
    guard = SecretGuard({"FLAG": "true", "LONG": FAKE})
    assert guard.scan("true true", "p") == []
    assert guard.ignored_names == ("FLAG",)
    assert len("true") < MIN_KNOWN_LENGTH


def test_value_at_minimum_length_is_scanned():
    value = "q" * MIN_KNOWN_LENGTH
    guard = SecretGuard({"EDGE": value})
    assert guard.scan(value, "p") == [Finding("EDGE", "p")]
    assert guard.ignored_names == ()


@pytest.mark.parametrize(
    ("text", "name"),
    [
        (FAKE_JWT, "jwt"),
        ("Bearer " + "c" * 20, "bearer"),
        ("-----BEGIN " + "PRIVATE KEY-----", "private key"),
        ("https://d.test/?code=x", "query code"),
        ("https://d.test/?a=1&id_token=x", "query id_token"),
    ],
)
def test_patterns_found(text, name):
    findings = SecretGuard({}).scan(text, "p")
    assert [f.name for f in findings] == [name]


def test_bearer_placeholder_allowed():
    assert SecretGuard({}).scan('curl -H "Authorization: Bearer $TOKEN"', "p") == []


def test_short_bearer_value_allowed():
    assert SecretGuard({}).scan("Bearer abc", "p") == []


def test_scan_bytes_finds_value(guard):
    assert guard.scan_bytes(b"\x00" + FAKE.encode() + b"\x00", "f") == [Finding("KEY", "f")]


def test_scan_bytes_finds_pattern():
    data = b"\xff\xfe" + FAKE_JWT.encode() + b"\x00"
    assert [f.name for f in SecretGuard({}).scan_bytes(data, "f")] == ["jwt"]


def test_scan_url_checks_query_values():
    guard = SecretGuard({"KEY": FAKE})
    url = "https://d.test/x?a=" + quote(FAKE, safe="")
    assert guard.scan_url(url, "u") == [Finding("KEY", "u")]


def test_scan_url_finds_query_pattern(guard):
    assert Finding("query state", "u") in guard.scan_url("https://d.test/?state=abc", "u")


def test_with_values_keeps_old(guard):
    token = "tok" + "en" + "-" + "y" * 12
    extended = guard.with_values({"TOKEN": token})
    assert {f.name for f in extended.scan(FAKE + token, "p")} == {"KEY", "TOKEN"}
    assert guard.scan(token, "p") == []


def test_with_values_keeps_ignored_names():
    guard = SecretGuard({"FLAG": "true"}).with_values({"OTHER": "no"})
    assert guard.ignored_names == ("FLAG", "OTHER")


def test_load_env_keeps_secret_keys(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text(
        f"ZITADEL_MASTERKEY={FAKE}\nPOSTGRES_PASSWORD='{FAKE}2'\nSRDP_DOMAIN=demo.test\n# comment\n\nGH_PAT={FAKE}3\nAPI_KEY={FAKE}4\n",
        encoding="utf-8",
    )
    known = load_known_secrets(env, [])
    assert known == {
        "ZITADEL_MASTERKEY": FAKE,
        "POSTGRES_PASSWORD": FAKE + "2",
        "GH_PAT": FAKE + "3",
        "API_KEY": FAKE + "4",
    }


def test_load_env_skips_empty_value(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=\n", encoding="utf-8")
    assert load_known_secrets(env, []) == {}


def test_load_secret_file_keeps_all(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text("SRDP_DOMAIN=demo.test\n", encoding="utf-8")
    secrets = tmp_path / "demo-viewer.secrets"
    secrets.write_text(f"VIEWER_LOGIN_NAME=kijker\nVIEWER_PASSWORD={FAKE}\nEMPTY=\n", encoding="utf-8")
    known = load_known_secrets(env, [secrets])
    assert known == {"demo-viewer:VIEWER_LOGIN_NAME": "kijker", "demo-viewer:VIEWER_PASSWORD": FAKE}


def test_missing_file_names_path(tmp_path: Path):
    missing = tmp_path / "missing.secrets"
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match=r"missing\.secrets"):
        load_known_secrets(env, [missing])


def test_missing_env_names_path(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match=r"no-such\.env"):
        load_known_secrets(tmp_path / "no-such.env", [])


@pytest.mark.parametrize("environ", [{"DEBUG": "pw:api"}, {"PWDEBUG": "1"}])
def test_debug_env_stops(environ):
    with pytest.raises(UnsafeEnvironmentError):
        check_debug_env(environ)


def test_empty_debug_env_passes():
    check_debug_env({"DEBUG": "", "HOME": "/x"})


@pytest.mark.parametrize(
    "url",
    [
        "https://auth.d.test/ui/login",
        "https://dagster.d.test/oauth2/callback",
        "https://duckdb.d.test/localToken",
        "https://dagster.d.test/x/TOKEN",
        "https://dagster.d.test/runs?access_token=abc",
        "http://dagster.d.test/runs",
        "https://other.test/runs",
    ],
)
def test_unsafe_navigation_stops(url):
    with pytest.raises(NavigationError):
        check_navigation(url, "d.test")


def test_navigation_message_hides_query():
    secret = "q" * 12
    with pytest.raises(NavigationError) as err:
        check_navigation(f"https://dagster.d.test/oauth2/cb?code={secret}", "d.test")
    assert secret not in str(err.value)
    assert "dagster.d.test" in str(err.value)
    assert "oauth2" in str(err.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://dagster.d.test/runs/abc",
        "https://marquez.d.test/lineage/dataset/x",
        "https://duckdb.d.test/",
        "about:blank",
    ],
)
def test_allowed_screen_passes(url):
    check_navigation(url, "d.test")


def _report(**tags: str) -> MediaReport:
    return MediaReport.model_validate({"format": {"tags": tags}, "streams": [{"tags": {"DURATION": "0:03"}}]})


def test_metadata_unknown_tag_flagged(guard):
    findings = check_media_metadata(_report(comment="x"), guard)
    assert findings == [Finding("tag comment", "format")]


def test_metadata_allowed_tags_pass(guard):
    assert check_media_metadata(_report(encoder="Lavf", DURATION="1"), guard) == []


def test_metadata_without_tags_passes(guard):
    report = MediaReport.model_validate({"format": {}, "streams": [{}]})
    assert check_media_metadata(report, guard) == []


def test_metadata_stream_tag_flagged(guard):
    report = MediaReport.model_validate({"format": {}, "streams": [{"tags": {"title": "t"}}]})
    assert check_media_metadata(report, guard) == [Finding("tag title", "stream 0")]


def test_metadata_value_scanned(guard):
    findings = check_media_metadata(_report(ENCODER=FAKE), guard)
    assert findings == [Finding("KEY", "format tag ENCODER")]


def test_probe_value_is_random_and_prefixed():
    first, second = probe_value(), probe_value()
    assert first.startswith("probe-")
    assert first != second
    assert len(first) == len("probe-") + 24


def test_probe_page_holds_value_in_text_and_input():
    value = probe_value()
    page = probe_page(value)
    assert page.lstrip().lower().startswith("<!doctype html>")
    assert f"<p>{value}</p>" in page
    assert f'<input value="{value}"' in page
