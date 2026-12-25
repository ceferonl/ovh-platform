"""Create the Zitadel user that the recording logs in with, without admin rights."""

import logging
import os
import secrets
import string
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_serializer
from pydantic_settings import BaseSettings, SettingsConfigDict
from record_session import NOISY_LOGGERS, VIEWER_FILE_MODE, VIEWER_LOGIN_KEY, VIEWER_PASSWORD_KEY, load_viewer

logger = logging.getLogger(__name__)

VIEWER_USERNAME = "demo-viewer"
VIEWER_FILE = "demo-viewer.secrets"
SECRETS_DIR = Path("~/.config/platform")
ADMIN_PAT_PATH = Path("deploy/zitadel-admin/admin.pat")
PASSWORD_LENGTH = 24
PASSWORD_SYMBOLS = "-_.!@%"  # noqa: S105  # allowed symbols, not a password
HTTP_TIMEOUT_SECONDS = 30
EXACT_MATCH = "TEXT_QUERY_METHOD_EQUALS"


class ViewerApiError(RuntimeError):
    """The Zitadel API refused a call. The message names the method, the path and the status."""


class ViewerAnswerError(ViewerApiError):
    """The Zitadel API answered with a shape that the script does not expect. The message holds no body."""


class ViewerSettings(BaseSettings):
    """Settings of the viewer script.

    Attributes:
        domain: The base domain from `srdp.toml`, so Zitadel is `auth.<domain>`.
        admin_pat_path: The file with the Zitadel admin token.
        secrets_dir: The folder that gets the login file `demo-viewer.secrets`.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str
    admin_pat_path: Path = ADMIN_PAT_PATH
    secrets_dir: Path = SECRETS_DIR


@dataclass(frozen=True)
class _ZitadelApi:
    """The HTTP client, the Zitadel URL and the admin token for the user API v2."""

    client: httpx.Client
    auth_url: str
    pat: SecretStr


class _UserNameQuery(BaseModel):
    userName: str  # noqa: N815  # Zitadel field name
    method: str = EXACT_MATCH


class _SearchQuery(BaseModel):
    userNameQuery: _UserNameQuery  # noqa: N815  # Zitadel field name


class _SearchBody(BaseModel):
    queries: list[_SearchQuery]


class _PasswordBody(BaseModel):
    password: SecretStr
    changeRequired: bool = False  # noqa: N815  # Zitadel field name

    @field_serializer("password", when_used="json")
    def _reveal_password(self, password: SecretStr) -> str:
        return password.get_secret_value()


class _SetPasswordBody(BaseModel):
    newPassword: _PasswordBody  # noqa: N815  # Zitadel field name


class _ProfileBody(BaseModel):
    givenName: str = "Demo"  # noqa: N815  # Zitadel field name
    familyName: str = "Viewer"  # noqa: N815  # Zitadel field name


class _EmailBody(BaseModel):
    email: str
    isVerified: bool = True  # noqa: N815  # Zitadel field name


class _CreateUserBody(BaseModel):
    username: str
    profile: _ProfileBody = Field(default_factory=_ProfileBody)
    email: _EmailBody
    password: _PasswordBody


class _EmptyBody(BaseModel):
    pass


class _Answer(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)


class _UserRef(_Answer):
    userId: str  # noqa: N815  # Zitadel field name


class _SearchAnswer(_Answer):
    result: list[_UserRef] = Field(default_factory=list)


class _CreatedAnswer(_Answer):
    userId: str  # noqa: N815  # Zitadel field name


class _EmptyAnswer(_Answer):
    pass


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


def _post[AnswerT: _Answer](api: _ZitadelApi, path: str, body: BaseModel, answer: type[AnswerT]) -> AnswerT:
    """Post a body as JSON with the admin token and validate the JSON answer.

    Args:
        api: The client, the Zitadel URL and the admin token.
        path: The API path, such as `/v2/users`.
        body: The request body.
        answer: The model of the answer.

    Returns:
        The answer as a model of type `answer`.

    Raises:
        ViewerApiError: The status is not a success. The message holds no body.
        ViewerAnswerError: The answer does not match `answer`. The message holds no body.
    """
    response = api.client.post(
        f"{api.auth_url}{path}",
        json=body.model_dump(mode="json"),
        headers={"Authorization": f"Bearer {api.pat.get_secret_value()}"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.is_error:
        msg = f"Zitadel POST {path}: HTTP {response.status_code}"
        raise ViewerApiError(msg)
    try:
        return answer.model_validate_json(response.content)
    except ValidationError as err:
        msg = f"Zitadel POST {path}: the answer does not match {answer.__name__}"
        raise ViewerAnswerError(msg) from err


def _find_users(api: _ZitadelApi, username: str) -> list[_UserRef]:
    """Return the users with exactly this username."""
    search = _SearchBody(queries=[_SearchQuery(userNameQuery=_UserNameQuery(userName=username))])
    return _post(api, "/v2/users", search, _SearchAnswer).result


def _delete(api: _ZitadelApi, path: str) -> None:
    """Send a DELETE with the admin token.

    Args:
        api: The client, the Zitadel URL and the admin token.
        path: The API path, such as `/v2/users/<id>`.

    Raises:
        ViewerApiError: The status is not a success. The message holds no body.
    """
    response = api.client.delete(
        f"{api.auth_url}{path}",
        headers={"Authorization": f"Bearer {api.pat.get_secret_value()}"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.is_error:
        msg = f"Zitadel DELETE {path}: HTTP {response.status_code}"
        raise ViewerApiError(msg)


def _stored_login(secrets_file: Path) -> str | None:
    """Return the login name in the file, or `None` when `load_viewer` does not accept the file."""
    try:
        return load_viewer(secrets_file).login_name
    except (FileNotFoundError, PermissionError, KeyError):
        return None


def _write_secrets(secrets_file: Path, password: SecretStr) -> None:
    """Write the login to a file that only the owner reads."""
    secrets_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    content = f"{VIEWER_LOGIN_KEY}={VIEWER_USERNAME}\n{VIEWER_PASSWORD_KEY}={password.get_secret_value()}\n"
    fd = os.open(secrets_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, VIEWER_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), VIEWER_FILE_MODE)
        handle.write(content)


def ensure_viewer(client: httpx.Client, auth_url: str, admin_pat: SecretStr, secrets_file: Path) -> None:
    """Make sure the viewer user exists and the secrets file holds its login.

    A login in the file that ends in `-demo-viewer` names a user that this function deletes.

    Args:
        client: The HTTP client.
        auth_url: The Zitadel URL, `https://auth.<domain>`.
        admin_pat: The admin token.
        secrets_file: The file for the login. A user with a file that holds its login stays as it is.

    Raises:
        ViewerApiError: Zitadel refused a call.
        ViewerAnswerError: Zitadel answered with an unexpected shape.
    """
    api = _ZitadelApi(client, auth_url, admin_pat)
    found = _find_users(api, VIEWER_USERNAME)
    stored = _stored_login(secrets_file)
    if found and stored == VIEWER_USERNAME:
        logger.info("The viewer %s exists and its file stays.", VIEWER_USERNAME)
        return
    password = SecretStr(generate_password())
    new_password = _PasswordBody(password=password)
    if found:
        user_id = found[0].userId
        _post(api, f"/v2/users/{user_id}/password", _SetPasswordBody(newPassword=new_password), _EmptyAnswer)
    else:
        domain = (urlsplit(auth_url).hostname or "").removeprefix("auth.")
        body = _CreateUserBody(
            username=VIEWER_USERNAME,
            email=_EmailBody(email=f"{VIEWER_USERNAME}@{domain}"),
            password=new_password,
        )
        user_id = _post(api, "/v2/users/human", body, _CreatedAnswer).userId
    _post(api, f"/v2/users/{user_id}/mfa_init_skipped", _EmptyBody(), _EmptyAnswer)
    if stored and stored.endswith(f"-{VIEWER_USERNAME}"):
        for user in _find_users(api, stored):
            _delete(api, f"/v2/users/{user.userId}")
    _write_secrets(secrets_file, password)
    logger.info("The viewer %s is ready.", VIEWER_USERNAME)


def _error_types(err: Exception) -> str:
    """Name the type of an error and of its first cause, without their texts."""
    cause: BaseException = err
    while cause.__cause__:
        cause = cause.__cause__
    return ", ".join(dict.fromkeys(type(each).__name__ for each in (err, cause)))


def main() -> int:
    """Create the viewer on the stack of `SRDP_DOMAIN`. The output does not hold the domain.

    Returns:
        The exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    settings = ViewerSettings()
    pat = SecretStr(settings.admin_pat_path.read_text(encoding="utf-8").strip())
    secrets_file = settings.secrets_dir.expanduser() / VIEWER_FILE
    try:
        with httpx.Client() as client:
            ensure_viewer(client, f"https://auth.{settings.domain}", pat, secrets_file)
    except (httpx.HTTPError, httpx.InvalidURL) as err:
        # The text of these errors can quote the host.
        logger.error("Zitadel cannot be reached: %s", _error_types(err))  # noqa: TRY400  # no text of the error
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
