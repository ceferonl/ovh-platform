"""Browser-free part of `hhs-entra-check`.

Holds the settings, the secrets file of the Entra account, the parser of the `/token` page, the role check,
the step runner and the report.
"""

import base64
import binascii
import json
import re
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, FilePath, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from secret_guard import read_env_file

from oeapi import project_id_or_env_file

ENTRA_USER_KEY = "ENTRA_USER_HR_DEMO"
ENTRA_PASSWORD_KEY = "ENTRA_PASSWORD_HR_DEMO"  # noqa: S105  # key name, not a password
SECRETS_FILE_MODE = 0o600
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_SETTINGS = 2
ROLE = "hr-reader"
STEP_LOGIN = "login"
STEP_ROLE = "role"
STEP_CATALOG = "catalog"
COMPLETE_DATA_TEXT = "Complete your data"
FIRST_LOGIN_REASON = 'Zitadel shows "Complete your data": log in once by hand, see "Inloggen met Entra" in docs/reference/zitadel-entra.md'
_SIGNED_IN_RE = re.compile(r"Signed in as (\S+?)\.(?:\s|$)")
_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")


class EntraCheckSettings(BaseSettings):
    """Settings of the Entra login check, read from the environment.

    Attributes:
        domain: Base domain of the stack.
        ca_file: CA certificate of the stack, from `SSL_CERT_FILE`, or None to use the system trust store.
        entra_user_file: File with the Entra account of the HR demo user.
        project_id: Zitadel project ID. Falls back to `deploy/docker/.env`.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str
    ca_file: FilePath | None = Field(default=None, validation_alias="SSL_CERT_FILE")
    entra_user_file: Path = Field(default_factory=lambda: Path.home() / ".config/ovh-platform/entra-user.secrets")
    project_id: str = Field(default="", validate_default=True)

    @field_validator("project_id", mode="before")
    @classmethod
    def _project_id_from_env_file(cls, value: str) -> str:
        """Use the project ID of the Compose env file when the variable is empty."""
        return project_id_or_env_file(value)

    @property
    def api_url(self) -> str:
        """Base URL of the API."""
        return f"https://api.{self.domain}"


def browser_env(home: Path | None, environ: Mapping[str, str]) -> dict[str, str] | None:
    """Build the environment of the browser process.

    Args:
        home: Home folder with the trusted CA, or None to keep the process environment.
        environ: Environment of the current process.

    Returns:
        None when there is no home folder, otherwise a copy of `environ` with `HOME` set to it.
    """
    if home is None:
        return None
    return {**environ, "HOME": str(home)}


class EntraUser(BaseModel):
    """The Entra account the check logs in with."""

    user: str
    password: SecretStr


def load_entra_user(path: Path) -> EntraUser:
    """Read the Entra account from a secrets file.

    Args:
        path: File with `ENTRA_USER_HR_DEMO` and `ENTRA_PASSWORD_HR_DEMO`.

    Returns:
        The user name and the password.

    Raises:
        FileNotFoundError: The file is missing.
        PermissionError: The file mode is not 600.
        KeyError: A key is missing or empty. The message names the key and no value.
    """
    mode = path.stat().st_mode & 0o777
    if mode != SECRETS_FILE_MODE:
        msg = f"secrets file {path} has mode {mode:o}, expected 600"
        raise PermissionError(msg)
    values = read_env_file(path)
    for key in (ENTRA_USER_KEY, ENTRA_PASSWORD_KEY):
        if not values.get(key):
            raise KeyError(key)
    return EntraUser(user=values[ENTRA_USER_KEY], password=SecretStr(values[ENTRA_PASSWORD_KEY]))


def settings_reason(err: Exception) -> str:
    """Give a short reason for a settings or secrets error, without any input value.

    Args:
        err: The error from the settings or the secrets file.

    Returns:
        The field names of a validation error, the key of a missing key, or the error text.
    """
    if isinstance(err, ValidationError):
        names = dict.fromkeys(str(part) for error in err.errors() for part in error["loc"])
        return f"invalid settings: {', '.join(names)}"
    if isinstance(err, KeyError):
        return f"missing key {err.args[0]} in secrets file"
    return str(err)


class StepFailedError(RuntimeError):
    """A step of the check failed. The message is the reason for the report."""


class TokenPage(BaseModel):
    """What the `/token` page shows."""

    signed_in_as: str
    token: SecretStr


class StepStatus(StrEnum):
    """Outcome of one step."""

    OK = "ok"
    FAIL = "FAIL"
    SKIP = "SKIP"


class StepResult(BaseModel):
    """Result of one step, with the reason for the report."""

    name: str
    status: StepStatus
    reason: str


class Check(NamedTuple):
    """A step after the login. The action gets the token and gives the reason when ok."""

    name: str
    action: Callable[[str], str]


def parse_token_page(text: str) -> TokenPage:
    """Read the user and the token from the `innerText` of `/token`.

    Args:
        text: Visible text of the page.

    Returns:
        The signed-in user and the first JWT.

    Raises:
        StepFailedError: The page has no `Signed in as` line or no token.
    """
    token = _JWT_RE.search(text)
    if token is None:
        msg = "no access token on /token"
        raise StepFailedError(msg)
    user = _SIGNED_IN_RE.search(text)
    if user is None:
        msg = "no 'Signed in as' line on /token"
        raise StepFailedError(msg)
    return TokenPage(signed_in_as=user.group(1), token=SecretStr(token.group(0)))


def check_signed_in(page: TokenPage, user: str) -> str:
    """Check that the page shows the expected user, ignoring case.

    Args:
        page: The parsed token page.
        user: The expected user name.

    Returns:
        The reason for the report.

    Raises:
        StepFailedError: The page shows another user.
    """
    if page.signed_in_as.lower() != user.lower():
        msg = f"signed in as {page.signed_in_as}, expected {user}"
        raise StepFailedError(msg)
    return f"signed in as {page.signed_in_as}"


def check_role(token: str, project_id: str) -> str:
    """Check that the roles claim of the token holds the HR role.

    Args:
        token: The JWT.
        project_id: Zitadel project ID.

    Returns:
        The reason for the report.

    Raises:
        StepFailedError: The payload is not JSON, the claim is missing or the role is missing.
    """
    parts = token.split(".")
    not_json = "token payload is not JSON"
    if len(parts) < 2:  # header, payload
        raise StepFailedError(not_json)
    segment = parts[1]
    try:
        payload = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (binascii.Error, ValueError):
        raise StepFailedError(not_json) from None
    if not isinstance(payload, dict):
        raise StepFailedError(not_json)
    claim = f"urn:zitadel:iam:org:project:{project_id}:roles"
    if claim not in payload:
        msg = f"claim {claim} missing"
        raise StepFailedError(msg)
    roles = payload[claim]
    if not isinstance(roles, dict) or ROLE not in roles:
        msg = f"{ROLE} missing from roles"
        raise StepFailedError(msg)
    return f"{ROLE} in roles"


def stuck_reason(url: str, title: str) -> str:
    """Name the page the login got stuck on, with the host and title only.

    Args:
        url: Current page URL. Path, query and fragment are dropped.
        title: Page title.

    Returns:
        The reason for the report.
    """
    host = urlsplit(url).hostname or "unknown host"
    return f"stuck on {host}: {title!r}"


def settings_failure_results(reason: str) -> list[StepResult]:
    """Give the report of a run that stopped on its settings.

    Args:
        reason: Why the settings failed. It holds no input value.

    Returns:
        A failed `settings` step and a skipped step for login, role and catalog.
    """
    skipped = [
        StepResult(name=name, status=StepStatus.SKIP, reason="settings failed")
        for name in (STEP_LOGIN, STEP_ROLE, STEP_CATALOG)
    ]
    return [StepResult(name="settings", status=StepStatus.FAIL, reason=reason), *skipped]


def run_steps(login: Callable[[], TokenPage], user: str, checks: Sequence[Check]) -> list[StepResult]:
    """Run the login and the checks in order. After a failure the rest is skipped.

    Args:
        login: Logs in and gives the token page.
        user: The expected user name.
        checks: Steps that run on the token.

    Returns:
        One result per step.
    """
    results: list[StepResult] = []
    token = ""
    try:
        page = login()
        reason = check_signed_in(page, user)
        token = page.token.get_secret_value()
    except StepFailedError as err:
        results.append(StepResult(name=STEP_LOGIN, status=StepStatus.FAIL, reason=str(err)))
    else:
        results.append(StepResult(name=STEP_LOGIN, status=StepStatus.OK, reason=reason))
    for check in checks:
        failed = next((r for r in results if r.status is StepStatus.FAIL), None)
        if failed is not None:
            results.append(StepResult(name=check.name, status=StepStatus.SKIP, reason=f"{failed.name} failed"))
            continue
        try:
            reason = check.action(token)
        except StepFailedError as err:
            results.append(StepResult(name=check.name, status=StepStatus.FAIL, reason=str(err)))
        else:
            results.append(StepResult(name=check.name, status=StepStatus.OK, reason=reason))
    return results


def exit_code(results: Sequence[StepResult]) -> int:
    """Give the exit code of a run.

    Args:
        results: Results of all steps.

    Returns:
        `EXIT_OK` when every step is ok, else `EXIT_FAILED`.
    """
    return EXIT_OK if all(r.status is StepStatus.OK for r in results) else EXIT_FAILED


def report_lines(results: Sequence[StepResult], domain: str, code: int) -> list[str]:
    """Format the report: one line per step and a last line with domain and exit code.

    Args:
        results: Results of all steps.
        domain: Base domain of the stack.
        code: The exit code.

    Returns:
        The lines of the report.
    """
    lines = [f"{r.name}: {r.status} - {r.reason}" for r in results]
    lines.append(f"hhs-entra-check {domain}: exit {code}")
    return lines
