"""Offline tests for the browser-free part of `e2e/entra_session.py`."""

import base64
import json
import re
from collections.abc import Mapping
from pathlib import Path

import pytest
from entra_session import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_SETTINGS,
    Check,
    EntraCheckSettings,
    StepFailedError,
    StepResult,
    StepStatus,
    TokenPage,
    browser_env,
    check_role,
    check_signed_in,
    exit_code,
    load_entra_user,
    parse_token_page,
    report_lines,
    run_steps,
    settings_failure_results,
    settings_reason,
    stuck_reason,
)
from pydantic import SecretStr, ValidationError

PROJECT_ID = "42"
ROLES_CLAIM = f"urn:zitadel:iam:org:project:{PROJECT_ID}:roles"
USER = "hr-demo@example.test"


def make_jwt(payload: Mapping[str, object]) -> str:
    """Build a synthetic unsigned JWT."""
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{body}.sig"


def _page(user: str = USER) -> TokenPage:
    return TokenPage(signed_in_as=user, token=SecretStr(make_jwt({ROLES_CLAIM: {"hr-reader": {}}})))


def _write_secrets(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ca_file = tmp_path / "ca.pem"
    ca_file.write_text("synthetic")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SRDP_DOMAIN", "srdp.example.test")
    monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
    monkeypatch.delenv("SRDP_PROJECT_ID", raising=False)


def test_entra_user_from_secrets_file(tmp_path: Path) -> None:
    """A 600 file with both keys gives the user and the password."""
    path = _write_secrets(
        tmp_path / "entra-user.secrets",
        "ENTRA_USER_HR_DEMO=hr-demo@example.test\nENTRA_PASSWORD_HR_DEMO=synthetic-pw\n",
    )
    user = load_entra_user(path)
    assert user.user == "hr-demo@example.test"
    assert user.password.get_secret_value() == "synthetic-pw"


def test_entra_user_rejects_open_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 644 secrets file raises PermissionError before the file is read."""

    def fail_read(_path: Path) -> dict[str, str]:
        raise AssertionError

    monkeypatch.setattr("entra_session.read_env_file", fail_read)
    path = _write_secrets(
        tmp_path / "entra-user.secrets",
        "ENTRA_USER_HR_DEMO=u\nENTRA_PASSWORD_HR_DEMO=p\n",
        mode=0o644,
    )
    with pytest.raises(PermissionError):
        load_entra_user(path)


def test_entra_user_missing_file(tmp_path: Path) -> None:
    """A missing secrets file raises FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_entra_user(tmp_path / "absent.secrets")


def test_entra_user_names_missing_key(tmp_path: Path) -> None:
    """A file without the password raises KeyError with the key name."""
    path = _write_secrets(tmp_path / "entra-user.secrets", "ENTRA_USER_HR_DEMO=u\n")
    with pytest.raises(KeyError, match="ENTRA_PASSWORD_HR_DEMO"):
        load_entra_user(path)


def test_settings_read_project_id_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SRDP_PROJECT_ID the project ID comes from deploy/docker/.env."""
    _env(monkeypatch, tmp_path)
    env_file = tmp_path / "deploy/docker/.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SRDP_PROJECT_ID=123456789\n")
    settings = EntraCheckSettings()
    assert settings.project_id == "123456789"
    assert settings.api_url == "https://api.srdp.example.test"


def test_settings_project_id_env_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SRDP_PROJECT_ID wins over the .env file."""
    _env(monkeypatch, tmp_path)
    env_file = tmp_path / "deploy/docker/.env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SRDP_PROJECT_ID=123456789\n")
    monkeypatch.setenv("SRDP_PROJECT_ID", "987654321")
    assert EntraCheckSettings().project_id == "987654321"


def test_settings_reason_names_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ValidationError reason names the fields and no input."""
    _env(monkeypatch, tmp_path)
    monkeypatch.delenv("SRDP_DOMAIN")
    monkeypatch.setenv("SRDP_PROJECT_ID", "secret-looking-value")
    with pytest.raises(ValidationError) as caught:
        EntraCheckSettings()
    reason = settings_reason(caught.value)
    assert "domain" in reason
    assert "secret-looking-value" not in reason


def test_settings_reject_missing_ca_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A CA file that does not exist gives a ValidationError that names SSL_CERT_FILE."""
    _env(monkeypatch, tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))
    with pytest.raises(ValidationError) as caught:
        EntraCheckSettings()
    assert "SSL_CERT_FILE" in settings_reason(caught.value)


def test_settings_without_ca_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SSL_CERT_FILE the settings load and ca_file is None."""
    _env(monkeypatch, tmp_path)
    monkeypatch.delenv("SSL_CERT_FILE")
    monkeypatch.setenv("SRDP_PROJECT_ID", PROJECT_ID)
    assert EntraCheckSettings().ca_file is None


def test_browser_env_without_home_is_none() -> None:
    """Without a home folder browser_env returns None."""
    assert browser_env(None, {"PATH": "/usr/bin"}) is None


def test_browser_env_sets_home(tmp_path: Path) -> None:
    """With a home folder browser_env copies environ and sets HOME."""
    assert browser_env(tmp_path, {"PATH": "/usr/bin"}) == {"PATH": "/usr/bin", "HOME": str(tmp_path)}


def test_settings_failure_report() -> None:
    """A settings failure gives four lines and a verdict line with exit 2."""
    lines = report_lines(settings_failure_results("no file"), "srdp.example.test", EXIT_SETTINGS)
    assert lines == [
        "settings: FAIL - no file",
        "login: SKIP - settings failed",
        "role: SKIP - settings failed",
        "catalog: SKIP - settings failed",
        "hhs-entra-check srdp.example.test: exit 2",
    ]


def test_settings_reason_for_key_error() -> None:
    """A KeyError reason names the key."""
    assert settings_reason(KeyError("ENTRA_PASSWORD_HR_DEMO")) == "missing key ENTRA_PASSWORD_HR_DEMO in secrets file"


def test_token_page_gives_user_and_token() -> None:
    """The page text gives the signed-in user and the JWT."""
    jwt = make_jwt({"sub": "1"})
    text = f"SRDP API\nSigned in as HR-Demo@example.test.\nThis is your own token.\n{jwt}\n"
    page = parse_token_page(text)
    assert page.signed_in_as == "HR-Demo@example.test"
    assert page.token.get_secret_value() == jwt


def test_token_page_without_token() -> None:
    """The page without a token fails the step."""
    text = "SRDP API\nNo access token on this request. Reload after signing in via the hub.\n"
    with pytest.raises(StepFailedError, match="no access token"):
        parse_token_page(text)


def test_token_page_without_user() -> None:
    """The page without a signed-in line fails the step."""
    with pytest.raises(StepFailedError, match="no 'Signed in as' line"):
        parse_token_page(f"SRDP API\n{make_jwt({'sub': '1'})}\n")


def test_signed_in_ignores_case() -> None:
    """The user check ignores case."""
    page = TokenPage(signed_in_as="HR-Demo@Example.test", token=SecretStr("t"))
    assert check_signed_in(page, USER) == "signed in as HR-Demo@Example.test"


def test_signed_in_other_user_fails() -> None:
    """Another user fails the login step."""
    page = TokenPage(signed_in_as="other@example.test", token=SecretStr("t"))
    with pytest.raises(
        StepFailedError, match=re.escape("signed in as other@example.test, expected hr-demo@example.test")
    ):
        check_signed_in(page, USER)


def test_role_present() -> None:
    """A roles claim with hr-reader passes."""
    token = make_jwt({ROLES_CLAIM: {"hr-reader": {"1": "org"}}})
    assert check_role(token, PROJECT_ID) == "hr-reader in roles"


def test_role_missing() -> None:
    """A roles claim without hr-reader fails."""
    token = make_jwt({ROLES_CLAIM: {"other": {}}})
    with pytest.raises(StepFailedError, match="hr-reader missing from roles"):
        check_role(token, PROJECT_ID)


def test_role_claim_missing() -> None:
    """A token without the roles claim fails."""
    with pytest.raises(StepFailedError, match=f"claim {ROLES_CLAIM} missing"):
        check_role(make_jwt({"sub": "1"}), PROJECT_ID)


def test_role_reads_unpadded_payload() -> None:
    """A payload with -/_ and no padding still decodes."""
    payload = {ROLES_CLAIM: {"hr-reader": {}}, "pad": ">>>???~~~"}
    token = make_jwt(payload)
    segment = token.split(".")[1]
    assert len(segment) % 4 != 0
    assert "-" in segment or "_" in segment
    assert check_role(token, PROJECT_ID) == "hr-reader in roles"


def test_role_payload_not_json() -> None:
    """A payload that is no JSON fails without quoting it."""
    segment = base64.urlsafe_b64encode(b"secret-not-json").decode().rstrip("=")
    with pytest.raises(StepFailedError, match="token payload is not JSON") as caught:
        check_role(f"eyJhbGciOiJub25lIn0.{segment}.sig", PROJECT_ID)
    assert "secret" not in str(caught.value)


def test_role_token_without_payload() -> None:
    """A token without a middle segment fails the step."""
    with pytest.raises(StepFailedError, match="token payload is not JSON"):
        check_role("eyJhbGciOiJub25lIn0", PROJECT_ID)


def test_stuck_reason_drops_query() -> None:
    """The reason names host and title only."""
    reason = stuck_reason("https://login.microsoftonline.com/x/oauth2?code=abc#access_token=xyz", "Verify")
    assert reason == "stuck on login.microsoftonline.com: 'Verify'"


def test_stuck_reason_without_host() -> None:
    """A page without a host, such as about:blank, gives a fixed host name."""
    assert stuck_reason("about:blank", "") == "stuck on unknown host: ''"


def test_run_steps_all_ok() -> None:
    """All steps ok gives three ok results and exit 0."""
    results = run_steps(_page, USER, [Check("role", lambda _t: "r"), Check("catalog", lambda _t: "c")])
    assert [r.name for r in results] == ["login", "role", "catalog"]
    assert all(r.status is StepStatus.OK for r in results)
    assert exit_code(results) == EXIT_OK


def test_run_steps_skips_after_fail() -> None:
    """A failing role check skips catalog and exits 1."""
    called: list[str] = []

    def role(_token: str) -> str:
        msg = "hr-reader missing from roles"
        raise StepFailedError(msg)

    def catalog(_token: str) -> str:
        called.append("catalog")
        return "c"

    results = run_steps(_page, USER, [Check("role", role), Check("catalog", catalog)])
    assert [r.status for r in results] == [StepStatus.OK, StepStatus.FAIL, StepStatus.SKIP]
    assert results[1].reason == "hr-reader missing from roles"
    assert results[2].reason == "role failed"
    assert called == []
    assert exit_code(results) == EXIT_FAILED


def test_run_steps_login_fail_skips_all() -> None:
    """A failing login skips role and catalog."""
    called: list[str] = []

    def login() -> TokenPage:
        msg = "stuck on login.example.test: 'Verify'"
        raise StepFailedError(msg)

    def action(_token: str) -> str:
        called.append("x")
        return "r"

    results = run_steps(login, USER, [Check("role", action), Check("catalog", action)])
    assert [r.status for r in results] == [StepStatus.FAIL, StepStatus.SKIP, StepStatus.SKIP]
    assert results[0].reason == "stuck on login.example.test: 'Verify'"
    assert [r.reason for r in results[1:]] == ["login failed", "login failed"]
    assert called == []


def test_run_steps_other_user_fails() -> None:
    """A login as another user fails and skips the rest."""
    called: list[str] = []

    def action(_token: str) -> str:
        called.append("x")
        return "r"

    results = run_steps(lambda: _page("other@example.test"), USER, [Check("role", action), Check("catalog", action)])
    assert results[0].status is StepStatus.FAIL
    assert results[0].reason == "signed in as other@example.test, expected hr-demo@example.test"
    assert [(r.status, r.reason) for r in results[1:]] == [(StepStatus.SKIP, "login failed")] * 2
    assert called == []
    assert exit_code(results) == EXIT_FAILED


def test_report_lines_format() -> None:
    """Each step gets one line; the last line names domain and exit."""
    lines = report_lines(
        [
            StepResult(name="login", status=StepStatus.OK, reason="signed in as hr-demo@example.test"),
            StepResult(name="role", status=StepStatus.FAIL, reason="hr-reader missing from roles"),
            StepResult(name="catalog", status=StepStatus.SKIP, reason="role failed"),
        ],
        "srdp.example.test",
        1,
    )
    assert lines == [
        "login: ok - signed in as hr-demo@example.test",
        "role: FAIL - hr-reader missing from roles",
        "catalog: SKIP - role failed",
        "hhs-entra-check srdp.example.test: exit 1",
    ]


def test_report_has_no_token() -> None:
    """The report of a full run holds no part of the token."""
    results = run_steps(_page, USER, [Check("role", lambda t: check_role(t, PROJECT_ID))])
    text = "\n".join(report_lines(results, "srdp.example.test", exit_code(results)))
    assert "eyJ" not in text
