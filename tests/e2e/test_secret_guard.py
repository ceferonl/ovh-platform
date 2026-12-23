"""Offline tests for the secret checks in `e2e/secret_guard.py`."""

import html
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
    """Covers: finds known value in text."""
    assert guard.scan(f"before {FAKE} after", "p") == [Finding("KEY", "p")]


def test_clean_text_has_no_finding(guard):
    """Covers: clean text has no finding."""
    assert guard.scan("nothing here", "p") == []


def test_finds_value_split_over_lines(guard):
    """Covers: finds value split over lines."""
    assert guard.scan(FAKE[:9] + "\n  " + FAKE[9:], "p") == [Finding("KEY", "p")]


def test_finds_value_in_url_encoded_form():
    """Covers: finds value in url encoded form."""
    value = FAKE + "+/="
    url = f"https://dagster.d.test/runs?x={quote(value, safe='')}"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_encoded_in_url_path():
    """Covers: finds value encoded in url path."""
    value = FAKE + "+/="
    url = f"https://dagster.d.test/{quote(value, safe='')}/x"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_in_plain_url(guard):
    """Covers: finds value in plain url."""
    assert Finding("KEY", "u") in guard.scan_url(f"https://d.test/{FAKE}", "u")


def test_finding_hides_value(guard):
    """Covers: finding hides value."""
    findings = guard.scan(FAKE, "p")
    assert FAKE not in str(findings[0])
    assert FAKE not in repr(findings)
    assert str(findings[0]) == "KEY in p"


def test_short_value_is_ignored():
    """Covers: short value is ignored."""
    guard = SecretGuard({"FLAG": "true", "LONG": FAKE})
    assert guard.scan("true true", "p") == []
    assert guard.ignored_names == ("FLAG",)
    assert len("true") < MIN_KNOWN_LENGTH


def test_value_at_minimum_length_is_scanned():
    """Covers: value at minimum length is scanned."""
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
    """Covers: patterns found."""
    findings = SecretGuard({}).scan(text, "p")
    assert [f.name for f in findings] == [name]


def test_bearer_placeholder_allowed():
    """Covers: bearer placeholder allowed."""
    assert SecretGuard({}).scan('curl -H "Authorization: Bearer $TOKEN"', "p") == []


def test_short_bearer_value_allowed():
    """Covers: short bearer value allowed."""
    assert SecretGuard({}).scan("Bearer abc", "p") == []


def test_scan_bytes_finds_value(guard):
    """Covers: scan bytes finds value."""
    assert guard.scan_bytes(b"\x00" + FAKE.encode() + b"\x00", "f") == [Finding("KEY", "f")]


def test_scan_bytes_finds_pattern():
    """Covers: scan bytes finds pattern."""
    data = b"\xff\xfe" + FAKE_JWT.encode() + b"\x00"
    assert [f.name for f in SecretGuard({}).scan_bytes(data, "f")] == ["jwt"]


def test_scan_url_checks_query_values():
    """Covers: scan url checks query values."""
    guard = SecretGuard({"KEY": FAKE})
    url = "https://d.test/x?a=" + quote(FAKE, safe="")
    assert guard.scan_url(url, "u") == [Finding("KEY", "u")]


def test_scan_url_finds_query_pattern(guard):
    """Covers: scan url finds query pattern."""
    assert Finding("query state", "u") in guard.scan_url("https://d.test/?state=abc", "u")


def test_with_values_keeps_old(guard):
    """Covers: with values keeps old."""
    token = "tok" + "en" + "-" + "y" * 12
    extended = guard.with_values({"TOKEN": token})
    assert {f.name for f in extended.scan(FAKE + token, "p")} == {"KEY", "TOKEN"}
    assert guard.scan(token, "p") == []


def test_with_values_keeps_ignored_names():
    """Covers: with values keeps ignored names."""
    guard = SecretGuard({"FLAG": "true"}).with_values({"OTHER": "no"})
    assert guard.ignored_names == ("FLAG", "OTHER")


def test_load_env_keeps_secret_keys(tmp_path: Path):
    """Covers: load env keeps secret keys."""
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
    """Covers: load env skips empty value."""
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=\n", encoding="utf-8")
    assert load_known_secrets(env, []) == {}


def test_load_secret_file_keeps_all(tmp_path: Path):
    """Covers: load secret file keeps all."""
    env = tmp_path / ".env"
    env.write_text("SRDP_DOMAIN=demo.test\n", encoding="utf-8")
    secrets = tmp_path / "demo-viewer.secrets"
    secrets.write_text(f"VIEWER_LOGIN_NAME=kijker\nVIEWER_PASSWORD={FAKE}\nEMPTY=\n", encoding="utf-8")
    known = load_known_secrets(env, [secrets])
    assert known == {"demo-viewer:VIEWER_LOGIN_NAME": "kijker", "demo-viewer:VIEWER_PASSWORD": FAKE}


def test_missing_file_names_path(tmp_path: Path):
    """Covers: missing file names path."""
    missing = tmp_path / "missing.secrets"
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match=r"missing\.secrets"):
        load_known_secrets(env, [missing])


def test_missing_env_names_path(tmp_path: Path):
    """Covers: missing env names path."""
    with pytest.raises(FileNotFoundError, match=r"no-such\.env"):
        load_known_secrets(tmp_path / "no-such.env", [])


@pytest.mark.parametrize("environ", [{"DEBUG": "pw:api"}, {"PWDEBUG": "1"}])
def test_debug_env_stops(environ):
    """Covers: debug env stops."""
    with pytest.raises(UnsafeEnvironmentError):
        check_debug_env(environ)


def test_empty_debug_env_passes():
    """Covers: empty debug env passes."""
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
    """Covers: unsafe navigation stops."""
    with pytest.raises(NavigationError):
        check_navigation(url, "d.test")


def test_navigation_message_hides_query():
    """Covers: navigation message hides query."""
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
    """Covers: allowed screen passes."""
    check_navigation(url, "d.test")


def _report(**tags: str) -> MediaReport:
    return MediaReport.model_validate({"format": {"tags": tags}, "streams": [{"tags": {"DURATION": "0:03"}}]})


def test_metadata_unknown_tag_flagged(guard):
    """Covers: metadata unknown tag flagged."""
    findings = check_media_metadata(_report(comment="x"), guard)
    assert findings == [Finding("tag comment", "format")]


def test_metadata_allowed_tags_pass(guard):
    """Covers: metadata allowed tags pass."""
    assert check_media_metadata(_report(encoder="Lavf", DURATION="1"), guard) == []


def test_metadata_without_tags_passes(guard):
    """Covers: metadata without tags passes."""
    report = MediaReport.model_validate({"format": {}, "streams": [{}]})
    assert check_media_metadata(report, guard) == []


def test_metadata_stream_tag_flagged(guard):
    """Covers: metadata stream tag flagged."""
    report = MediaReport.model_validate({"format": {}, "streams": [{"tags": {"title": "t"}}]})
    assert check_media_metadata(report, guard) == [Finding("tag title", "stream 0")]


def test_metadata_value_scanned(guard):
    """Covers: metadata value scanned."""
    findings = check_media_metadata(_report(ENCODER=FAKE), guard)
    assert findings == [Finding("KEY", "format tag ENCODER")]


def test_probe_value_is_random_and_prefixed():
    """Covers: probe value is random and prefixed."""
    first, second = probe_value(), probe_value()
    assert first.startswith("probe-")
    assert first != second
    assert len(first) == len("probe-") + 24


def test_probe_page_holds_value_in_text_and_input():
    """Covers: probe page holds value in text and input."""
    value = probe_value()
    page = probe_page(value)
    assert page.lstrip().lower().startswith("<!doctype html>")
    assert f"<p>{value}</p>" in page
    assert f'<input value="{value}"' in page


def test_whitespace_value_is_ignored():
    """A value that is only whitespace is not scanned and is named as ignored."""
    guard = SecretGuard({"W": " " * 8})
    assert guard.scan("anything", "p") == []
    assert guard.ignored_names == ("W",)


def test_double_encoded_url_value_found():
    """A value percent-encoded twice is found in a URL."""
    value = FAKE + "+/="
    url = f"https://dagster.d.test/{quote(quote(value, safe=''), safe='')}"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_triple_encoded_url_value_found():
    """A value percent-encoded three times is found in a URL."""
    value = FAKE + "+/="
    url = "https://dagster.d.test/" + quote(quote(quote(value, safe=""), safe=""), safe="")
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_patterns_ignore_case():
    """Bearer and query parameter names match in any case."""
    assert [f.name for f in SecretGuard({}).scan("bearer " + "c" * 20, "p")] == ["bearer"]
    assert [f.name for f in SecretGuard({}).scan("https://d.test/?Code=x", "p")] == ["query code"]


def test_bearer_placeholder_ignores_case():
    """The `$TOKEN` placeholder stays allowed after a lowercase `bearer`."""
    assert SecretGuard({}).scan("bearer $TOKEN", "p") == []


def test_fragment_parameter_found():
    """A token in the URL fragment is a finding in text and in a URL."""
    assert [f.name for f in SecretGuard({}).scan("https://d.test/x#access_token=x", "p")] == ["query access_token"]
    url = "https://d.test/x#id_token=x"
    assert Finding("query id_token", "u") in SecretGuard({}).scan_url(url, "u")


def test_fragment_value_found():
    """A known value in a URL fragment value is found."""
    url = "https://d.test/x#a=" + quote(FAKE, safe="")
    assert SecretGuard({"KEY": FAKE}).scan_url(url, "u") == [Finding("KEY", "u")]


@pytest.mark.parametrize(
    "url",
    [
        "https://dagster.d.test/runs#id_token=x",
        "https://dagster.d.test//oauth2/callback",
        "https://dagster.d.test/oauth2",
        "https://dagster.d.test/OAuth2/x",
        "https://dagster.d.test/%74oken",
        "https://dagster.d.test/a//token",
        "https://user:pw@dagster.d.test/runs",
        "https://user@dagster.d.test/runs",
        "https://dagster.d.test/runs?Access_Token=x",
    ],
)
def test_normalised_unsafe_navigation_stops(url):
    """Fragment, empty segment, encoded segment and userinfo do not hide a path."""
    with pytest.raises(NavigationError):
        check_navigation(url, "d.test")


def test_navigation_message_hides_userinfo():
    """The message names no user name or password."""
    pw = "p" * 12
    with pytest.raises(NavigationError) as err:
        check_navigation(f"https://kijker:{pw}@dagster.d.test/runs", "d.test")
    assert pw not in str(err.value)


def test_finds_html_escaped_value():
    """A value with `&` is found in its `&amp;` form."""
    value = "ab" * 4 + "&" + "cd" * 4
    assert SecretGuard({"KEY": value}).scan(f"<p>{html.escape(value)}</p>", "p") == [Finding("KEY", "p")]


def test_env_inline_comment_is_stripped(tmp_path: Path):
    """An unquoted inline comment is not part of the value."""
    env = tmp_path / ".env"
    env.write_text(f"API_TOKEN={FAKE} # note\nA_PASSWORD='{FAKE}2 # keep'\nB_PASSWORD={FAKE}#3\n", encoding="utf-8")
    assert load_known_secrets(env, []) == {
        "API_TOKEN": FAKE,
        "A_PASSWORD": FAKE + "2 # keep",
        "B_PASSWORD": FAKE + "#3",
    }
