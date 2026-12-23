"""Browser-free part of `hhs-entra-check`: settings and the secrets file of the Entra account."""

from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from secret_guard import read_env_file

from oeapi import ENV_FILE_PATH, PROJECT_ID_KEY, read_env_key

ENTRA_USER_KEY = "ENTRA_USER_HR_DEMO"
ENTRA_PASSWORD_KEY = "ENTRA_PASSWORD_HR_DEMO"  # noqa: S105  # key name, not a password
SECRETS_FILE_MODE = 0o600
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_SETTINGS = 2


class EntraCheckSettings(BaseSettings):
    """Settings of the Entra login check, read from the environment.

    Attributes:
        domain: Base domain of the stack.
        ca_file: CA certificate of the stack, from `SSL_CERT_FILE`.
        entra_user_file: File with the Entra account of the HR demo user.
        project_id: Zitadel project ID. Falls back to `deploy/docker/.env`.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str
    ca_file: Path = Field(validation_alias="SSL_CERT_FILE")
    entra_user_file: Path = Field(default_factory=lambda: Path.home() / ".config/srdp-hhs/entra-user.secrets")
    project_id: str = Field(default="", validate_default=True)

    @field_validator("project_id", mode="before")
    @classmethod
    def _project_id_from_env_file(cls, value: str) -> str:
        """Use the project ID of the Compose env file when the variable is empty."""
        found = value or read_env_key(ENV_FILE_PATH, PROJECT_ID_KEY)
        if not found:
            msg = f"{PROJECT_ID_KEY} is not set and {ENV_FILE_PATH} has no {PROJECT_ID_KEY} line"
            raise ValueError(msg)
        return found

    @property
    def api_url(self) -> str:
        """Base URL of the API."""
        return f"https://api.{self.domain}"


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
