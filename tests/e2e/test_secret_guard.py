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
    labelled_uuid,
    load_known_secrets,
    private_findings,
    probe_page,
    probe_value,
)

FAKE = "nep" + "geheim" + "-" + "x" * 12
FAKE_JWT = "eyJ" + "a" * 20 + "." + "b" * 20


@pytest.fixture
def guard() -> SecretGuard:
    return SecretGuard({"KEY": FAKE})


def test_finds_known_value_in_text(guard):
    """A known value inside longer text gives one finding that names its key and place."""
    assert guard.scan(f"before {FAKE} after", "p") == [Finding("KEY", "p")]


def test_clean_text_has_no_finding(guard):
    """Text without any known value or pattern gives no finding."""
    assert guard.scan("nothing here", "p") == []


def test_finds_value_split_over_lines(guard):
    """A known value broken over two lines by a newline and spaces is still found."""
    assert guard.scan(FAKE[:9] + "\n  " + FAKE[9:], "p") == [Finding("KEY", "p")]


def test_finds_value_in_url_encoded_form():
    """A known value with `+/=` percent-encoded in a query is found by `scan_url`."""
    value = FAKE + "+/="
    url = f"https://dagster.d.test/runs?x={quote(value, safe='')}"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_encoded_in_url_path():
    """A known value percent-encoded in a URL path is found by `scan_url`."""
    value = FAKE + "+/="
    url = f"https://dagster.d.test/{quote(value, safe='')}/x"
    assert SecretGuard({"KEY": value}).scan_url(url, "u") == [Finding("KEY", "u")]


def test_finds_value_in_plain_url(guard):
    """A known value written plainly in a URL path is found by `scan_url`."""
    assert Finding("KEY", "u") in guard.scan_url(f"https://d.test/{FAKE}", "u")


def test_finding_hides_value(guard):
    """A finding shows name and place in str and repr, and never the secret value."""
    findings = guard.scan(FAKE, "p")
    assert FAKE not in str(findings[0])
    assert FAKE not in repr(findings)
    assert str(findings[0]) == "KEY in p"


def test_short_value_is_ignored():
    """A value shorter than the minimum gives no finding and is listed in ignored_names."""
    guard = SecretGuard({"FLAG": "true", "LONG": FAKE})
    assert guard.scan("true true", "p") == []
    assert guard.ignored_names == ("FLAG",)
    assert len("true") < MIN_KNOWN_LENGTH


def test_value_at_minimum_length_is_scanned():
    """A value of exactly the minimum length is scanned and not listed as ignored."""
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
    """Each secret pattern (JWT, bearer, private key, query parameters) gives one finding with its name."""
    findings = SecretGuard({}).scan(text, "p")
    assert [f.name for f in findings] == [name]


def test_bearer_placeholder_allowed():
    """The text `Bearer $TOKEN` is a placeholder and gives no finding."""
    assert SecretGuard({}).scan('curl -H "Authorization: Bearer $TOKEN"', "p") == []


def test_short_bearer_value_allowed():
    """A Bearer value shorter than eight characters gives no finding."""
    assert SecretGuard({}).scan("Bearer abc", "p") == []


def test_scan_bytes_finds_value(guard):
    """A known value between NUL bytes is found by `scan_bytes`."""
    assert guard.scan_bytes(b"\x00" + FAKE.encode() + b"\x00", "f") == [Finding("KEY", "f")]


def test_scan_bytes_finds_pattern():
    """A JWT in bytes with undecodable prefix bytes is found by `scan_bytes`."""
    data = b"\xff\xfe" + FAKE_JWT.encode() + b"\x00"
    assert [f.name for f in SecretGuard({}).scan_bytes(data, "f")] == ["jwt"]


def test_scan_url_checks_query_values():
    """A known value percent-encoded in a query value is found by `scan_url`."""
    guard = SecretGuard({"KEY": FAKE})
    url = "https://d.test/x?a=" + quote(FAKE, safe="")
    assert guard.scan_url(url, "u") == [Finding("KEY", "u")]


def test_scan_url_finds_query_pattern(guard):
    """A `state` query parameter in a URL gives a `query state` finding."""
    assert Finding("query state", "u") in guard.scan_url("https://d.test/?state=abc", "u")


def test_with_values_keeps_old(guard):
    """`with_values` returns a guard that finds old and new values, and leaves the original unchanged."""
    token = "tok" + "en" + "-" + "y" * 12
    extended = guard.with_values({"TOKEN": token})
    assert {f.name for f in extended.scan(FAKE + token, "p")} == {"KEY", "TOKEN"}
    assert guard.scan(token, "p") == []


def test_with_values_keeps_ignored_names():
    """`with_values` keeps the ignored names of both the old and the new values."""
    guard = SecretGuard({"FLAG": "true"}).with_values({"OTHER": "no"})
    assert guard.ignored_names == ("FLAG", "OTHER")


def test_load_env_keeps_secret_keys(tmp_path: Path):
    """Only .env keys that point to a secret are loaded, with quotes removed and comments skipped."""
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
    """A secret key with an empty value in .env is not loaded."""
    env = tmp_path / ".env"
    env.write_text("POSTGRES_PASSWORD=\n", encoding="utf-8")
    assert load_known_secrets(env, []) == {}


def test_load_secret_file_keeps_all(tmp_path: Path):
    """Every non-empty value of a secret file is loaded under the name `<stem>:<KEY>`."""
    env = tmp_path / ".env"
    env.write_text("SRDP_DOMAIN=demo.test\n", encoding="utf-8")
    secrets = tmp_path / "demo-viewer.secrets"
    secrets.write_text(f"VIEWER_LOGIN_NAME=kijker\nVIEWER_PASSWORD={FAKE}\nEMPTY=\n", encoding="utf-8")
    known = load_known_secrets(env, [secrets])
    assert known == {"demo-viewer:VIEWER_LOGIN_NAME": "kijker", "demo-viewer:VIEWER_PASSWORD": FAKE}


def test_missing_file_names_path(tmp_path: Path):
    """A missing secret file raises FileNotFoundError with the path in the message."""
    missing = tmp_path / "missing.secrets"
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match=r"missing\.secrets"):
        load_known_secrets(env, [missing])


def test_missing_env_names_path(tmp_path: Path):
    """A missing .env file raises FileNotFoundError with the path in the message."""
    with pytest.raises(FileNotFoundError, match=r"no-such\.env"):
        load_known_secrets(tmp_path / "no-such.env", [])


@pytest.mark.parametrize("environ", [{"DEBUG": "pw:api"}, {"PWDEBUG": "1"}])
def test_debug_env_stops(environ):
    """`DEBUG` or `PWDEBUG` with a value raises UnsafeEnvironmentError."""
    with pytest.raises(UnsafeEnvironmentError):
        check_debug_env(environ)


def test_empty_debug_env_passes():
    """An empty `DEBUG` value does not stop the run."""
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
        "https://d.test/",
        "https://d.test/oauth2/sign_in",
        "https://d.test/grafana-other/",
        "https://d.test/x/grafana/",
        "https://other.test/grafana/",
        "http://d.test/grafana/",
        "https://d.test/grafana/token",
    ],
)
def test_unsafe_navigation_stops(url):
    """A URL on auth, a token path, a token query parameter, plain http or another host raises NavigationError."""
    with pytest.raises(NavigationError):
        check_navigation(url, "d.test")


def test_navigation_message_hides_query():
    """The NavigationError message names host and first path segment, and never the query."""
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
        "https://d.test/grafana/d/api-gateway?viewPanel=panel-4",
        "about:blank",
    ],
)
def test_allowed_screen_passes(url):
    """The allowed screens and `about:blank` pass `check_navigation`."""
    check_navigation(url, "d.test")


def _report(**tags: str) -> MediaReport:
    return MediaReport.model_validate({"format": {"tags": tags}, "streams": [{"tags": {"DURATION": "0:03"}}]})


def test_metadata_unknown_tag_flagged(guard):
    """A format tag outside the allowed list gives a `tag comment` finding."""
    findings = check_media_metadata(_report(comment="x"), guard)
    assert findings == [Finding("tag comment", "format")]


def test_metadata_allowed_tags_pass(guard):
    """The allowed tags ENCODER and DURATION give no finding, in any letter case."""
    assert check_media_metadata(_report(encoder="Lavf", DURATION="1"), guard) == []


def test_metadata_without_tags_passes(guard):
    """A report without any tags gives no finding."""
    report = MediaReport.model_validate({"format": {}, "streams": [{}]})
    assert check_media_metadata(report, guard) == []


def test_metadata_stream_tag_flagged(guard):
    """A stream tag outside the allowed list gives a finding for that stream."""
    report = MediaReport.model_validate({"format": {}, "streams": [{"tags": {"title": "t"}}]})
    assert check_media_metadata(report, guard) == [Finding("tag title", "stream 0")]


def test_metadata_value_scanned(guard):
    """A known value inside an allowed tag gives a finding that names the key and the tag."""
    findings = check_media_metadata(_report(ENCODER=FAKE), guard)
    assert findings == [Finding("KEY", "format tag ENCODER")]


def test_probe_value_is_random_and_prefixed():
    """`probe_value` starts with `probe-`, has 24 hex characters and differs per call."""
    first, second = probe_value(), probe_value()
    assert first.startswith("probe-")
    assert first != second
    assert len(first) == len("probe-") + 24


def test_probe_page_holds_value_in_text_and_input():
    """`probe_page` is an HTML document with the value in body text and in an input value."""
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


def test_media_report_reads_format_duration():
    """A format section with a duration string keeps it next to its tags."""
    report = MediaReport.model_validate({"format": {"duration": "12.5", "tags": {}}})
    assert report.format.duration == "12.5"
    assert report.streams == []


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("mail iemand@example.org now", "email"),
        ("host 10.0.0.1 up", "ipv4"),
        ("255.255.255.0", "ipv4"),
        ("€ 12,50", "amount"),
        ("EUR 0.20", "amount"),
        ("total: EUR 1.11", "amount"),
        ("12,50 €", "amount"),
        ("id " + "0a" * 16, "account id"),
        ("tenant ID: 12345678-1234-1234-1234-123456789abc", "account id"),
        ("okmsId\n12345678-1234-1234-1234-123456789abc", "account id"),
        ("/project/12345678-1234-1234-1234-123456789abc", "account id"),
        ("reach 10.0.0.1.", "ipv4"),
        ("...10.0.0.1", "ipv4"),
        ("10.0.0.1:443", "ipv4"),
        ("1,11 euro", "amount"),
        ("12 euro", "amount"),
        ("€ -12,50", "amount"),
        ("EUR -1.11", "amount"),
        ("$ 12.50", "amount"),
        ("login xx1111111-ovh", "account id"),
        ("backup_xx1111111-ovh", "account id"),
        ("xx1111111-ovh_backup", "account id"),
        ("\u20ac \u221212,50", "amount"),
        ("EUR \u22121.11", "amount"),
        ("$ \u22121.50", "amount"),
        ("host 2001:db8::1.", "ipv6"),
        ("[2001:db8:0:1::2]:443", "ipv6"),
        ("addr:fe80::a:b", "ipv6"),
        ("2001:db8::1: refused", "ipv6"),
        ("2001:db8:1:2:3:4:5:6", "ipv6"),
    ],
)
def test_private_values_are_found(text: str, name: str) -> None:
    """Each kind of private value gives its name and place, and no value."""
    assert private_findings(text, "p") == [Finding(name, "p")]


@pytest.mark.parametrize(
    "text",
    [
        "1.13.13",
        "0.1.0-rc.5",
        "100042-1",
        "300.1.1.1",
        "1.2.3.4.5",
        "commit " + "0a" * 20,
        "https://dagster.d.test/runs/12345678-1234-1234-1234-123456789abc",
        "project " + "x" * 60 + " 12345678-1234-1234-1234-123456789abc",
        "@types/node actions@v4 pkg@1.2.3",
        "EUROPE 2026",
        "2026 EUROPE",
        "$ just demo",
        "echo $1 $2.",
        "12:30:45",
        "x::int and a::int",
        "std::string",
        "aa:bb:cc:dd:ee:ff",
        "europe-ovh",
        "abc12-ovh",
        "xx1111111-ovhx",
        "1\u22122",
    ],
)
def test_versions_are_allowed(text: str) -> None:
    """Versions, row ids, commit hashes and run ids give nothing."""
    assert private_findings(text, "p") == []


ID = "12345678-1234-1234-1234-123456789abc"


@pytest.mark.parametrize("label", ["Project ID", "Tenant", "OKMS domain"])
def test_field_uuid_gets_page_word(label: str) -> None:
    """A UUID in a field is an account ID when the page text names an account word."""
    joined = labelled_uuid(ID.upper(), f"{label}\n" + "x" * 100)

    assert joined is not None
    assert private_findings(joined, "p") == [Finding("account id", "p")]


@pytest.mark.parametrize(
    ("value", "page_text"),
    [(ID, "Run ID"), ("100042-1", "Project ID")],
    ids=["no-word", "no-uuid"],
)
def test_field_is_not_labelled(value: str, page_text: str) -> None:
    """Without both a UUID and an account word there is nothing to join."""
    assert labelled_uuid(value, page_text) is None
