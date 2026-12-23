"""Create the Zitadel user that the recording logs in with, without admin rights."""

import logging
import os
import secrets
import string
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from secret_guard import read_env_file

logger = logging.getLogger(__name__)

VIEWER_USERNAME = "hhs-demo-viewer"
VIEWER_FILE = "demo-viewer.secrets"
SECRETS_DIR = Path("~/.config/srdp-hhs")
ADMIN_PAT_PATH = Path("deploy/zitadel-admin/admin.pat")
PASSWORD_LENGTH = 24
PASSWORD_SYMBOLS = "-_.!@%"  # noqa: S105  # allowed symbols, not a password
HTTP_TIMEOUT_SECONDS = 30
EXACT_MATCH = "TEXT_QUERY_METHOD_EQUALS"
SECRETS_FILE_MODE = 0o600


class ViewerApiError(RuntimeError):
    """The Zitadel API refused a call. The message names the method, the path and the status."""


class ViewerSettings(BaseSettings):
    """Settings of the viewer script.

    Attributes:
        domain: The base domain from `srdp.toml`, so Zitadel is `auth.<domain>`.
        admin_pat_path: The file with the Zitadel admin token.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str
    admin_pat_path: Path = ADMIN_PAT_PATH


class _ProfileBody(BaseModel):
    givenName: str = "Demo"  # noqa: N815  # Zitadel field name
    familyName: str = "Viewer"  # noqa: N815  # Zitadel field name


def generate_password() -> str:
    """Return a password with a letter of each case, a digit and a symbol.

    Returns:
        A string of `PASSWORD_LENGTH` characters. The symbols need no quoting in an env file.
    """
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    classes = (string.ascii_uppercase, string.ascii_lowercase, string.digits, PASSWORD_SYMBOLS)
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(PASSWORD_LENGTH))
        if all(set(password) & set(chars) for chars in classes):
            return password


def _post(client: httpx.Client, url: str, pat: SecretStr, body: dict) -> dict:
    """Post JSON with the admin token and return the JSON answer.

    Raises:
        ViewerApiError: The status is not a success. The message holds no body.
    """
    response = client.post(
        url,
        json=body,
        headers={"Authorization": f"Bearer {pat.get_secret_value()}"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.is_error:
        msg = f"Zitadel POST {urlsplit(url).path}: HTTP {response.status_code}"
        raise ViewerApiError(msg)
    return response.json()


def _has_login(secrets_file: Path) -> bool:
    """Tell whether the file holds a login name and a password."""
    if not secrets_file.is_file():
        return False
    values = read_env_file(secrets_file)
    return bool(values.get("VIEWER_LOGIN_NAME") and values.get("VIEWER_PASSWORD"))


def _write_secrets(secrets_file: Path, password: SecretStr) -> None:
    """Write the login to a file that only the owner reads."""
    secrets_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    content = f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD={password.get_secret_value()}\n"
    fd = os.open(secrets_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, SECRETS_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), SECRETS_FILE_MODE)
        handle.write(content)


def ensure_viewer(client: httpx.Client, auth_url: str, admin_pat: SecretStr, secrets_file: Path) -> None:
    """Make sure the viewer user exists and the secrets file holds its login.

    Args:
        client: The HTTP client.
        auth_url: The Zitadel URL, `https://auth.<domain>`.
        admin_pat: The admin token.
        secrets_file: The file for the login. A user with a file stays as it is.

    Raises:
        ViewerApiError: Zitadel refused a call.
    """
    search = {"queries": [{"userNameQuery": {"userName": VIEWER_USERNAME, "method": EXACT_MATCH}}]}
    found = _post(client, f"{auth_url}/v2/users", admin_pat, search).get("result") or []
    if found and _has_login(secrets_file):
        logger.info("The viewer %s exists and its file stays.", VIEWER_USERNAME)
        return
    password = SecretStr(generate_password())
    new_password = {"password": password.get_secret_value(), "changeRequired": False}
    if found:
        user_id = found[0]["userId"]
        _post(client, f"{auth_url}/v2/users/{user_id}/password", admin_pat, {"newPassword": new_password})
    else:
        domain = (urlsplit(auth_url).hostname or "").removeprefix("auth.")
        body = {
            "username": VIEWER_USERNAME,
            "profile": _ProfileBody().model_dump(),
            "email": {"email": f"{VIEWER_USERNAME}@{domain}", "isVerified": True},
            "password": new_password,
        }
        user_id = _post(client, f"{auth_url}/v2/users/human", admin_pat, body)["userId"]
    _post(client, f"{auth_url}/v2/users/{user_id}/mfa_init_skipped", admin_pat, {})
    _write_secrets(secrets_file, password)
    logger.info("The viewer %s is ready.", VIEWER_USERNAME)


def main() -> int:
    """Create the viewer on the stack of `SRDP_DOMAIN`.

    Returns:
        The exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # pydantic-settings reads `domain` from SRDP_DOMAIN, so ty sees a missing argument.
    settings = ViewerSettings()  # ty: ignore[missing-argument]
    pat = SecretStr(settings.admin_pat_path.read_text(encoding="utf-8").strip())
    secrets_file = SECRETS_DIR.expanduser() / VIEWER_FILE
    with httpx.Client() as client:
        ensure_viewer(client, f"https://auth.{settings.domain}", pat, secrets_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
