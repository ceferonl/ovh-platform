# SPDX-License-Identifier: MPL-2.0
"""Run subprocesses with masked output and read the settings of the recovery test."""

import base64
import os
import re
import shlex
import subprocess
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr

MASK = "***"
AMBIENT_PREFIXES = ("OVH_", "AWS_")
ERROR_TAIL = 4000
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


class Settings(BaseModel):
    """Projects and credentials of the recovery test."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    config_dir: Path
    demo_project: SecretStr
    dev_project: SecretStr
    admin_id: SecretStr
    admin_secret: SecretStr
    client_id: SecretStr | None
    client_secret: SecretStr | None
    dev_plan_id: SecretStr
    dev_plan_secret: SecretStr
    dns_id: SecretStr
    dns_secret: SecretStr
    state_key_id: SecretStr
    state_secret: SecretStr


class Call(BaseModel):
    """One command to run."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    argv: tuple[str, ...] = Field(min_length=1)
    stdin: bytes | None = Field(default=None, repr=False)
    env: dict[str, str] = Field(default={}, repr=False)
    timeout: float = Field(default=1800, gt=0)


class ShellError(RuntimeError):
    """A command or a setting cannot be used."""


class _SettingsFile:
    """Values of one file with shell assignments."""

    def __init__(self, path: Path) -> None:
        """Read the assignments of the file.

        Raises:
            ShellError: The file cannot be read.
        """
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as err:
            msg = f"cannot read {path.name}: {err.strerror}"
            raise ShellError(msg) from err
        self._name = path.name
        self._raw = {match[1]: match[2].strip() for line in content.splitlines() if (match := ASSIGNMENT.match(line))}

    def require(self, key: str) -> SecretStr:
        """Return the value of a key without shell quotes.

        Raises:
            ShellError: The key is absent, empty or has an open quote.
        """
        raw = self._raw.get(key, "")
        try:
            words = [] if raw.startswith("#") else shlex.split(raw)
        except ValueError as err:
            msg = f"{self._name}: cannot read the value of {key}"
            raise ShellError(msg) from err
        if not words or not words[0]:
            msg = f"{self._name}: {key} is missing"
            raise ShellError(msg)
        return SecretStr(words[0])


def load_settings(config_dir: Path) -> Settings:
    """Read the settings from the files in the configuration directory.

    Args:
        config_dir: The directory with the `*.secrets` files.

    Returns:
        The settings. The client of the test is None while its file does not exist.

    Raises:
        ShellError: A file or a key is missing, or the demo project is the dev project.
    """
    demo = _SettingsFile(config_dir / "ovhcloud.secrets")
    dev = _SettingsFile(config_dir / "ovhcloud-dev.secrets")
    admin = _SettingsFile(config_dir / "ovhcloud-admin.secrets")
    dns = _SettingsFile(config_dir / "ovhcloud-padc-dns.secrets")
    client_path = config_dir / "ovhcloud-restore-test.secrets"
    client = _SettingsFile(client_path) if client_path.exists() else None
    settings = Settings(
        config_dir=config_dir,
        demo_project=demo.require("TF_VAR_service_name"),
        dev_project=dev.require("TF_VAR_service_name"),
        admin_id=admin.require("OVH_CLIENT_ID"),
        admin_secret=admin.require("OVH_CLIENT_SECRET"),
        client_id=client.require("RESTORE_TEST_CLIENT_ID") if client else None,
        client_secret=client.require("RESTORE_TEST_CLIENT_SECRET") if client else None,
        dev_plan_id=dev.require("OVH_PLAN_CLIENT_ID"),
        dev_plan_secret=dev.require("OVH_PLAN_CLIENT_SECRET"),
        dns_id=dns.require("DNS_STAGE_CLIENT_ID"),
        dns_secret=dns.require("DNS_STAGE_CLIENT_SECRET"),
        state_key_id=demo.require("AWS_ACCESS_KEY_ID"),
        state_secret=demo.require("AWS_SECRET_ACCESS_KEY"),
    )
    if settings.demo_project == settings.dev_project:
        msg = "refuse: the demo project of ovhcloud.secrets is the project of ovhcloud-dev.secrets"
        raise ShellError(msg)
    return settings


def mask(text: str, values: Iterable[str]) -> str:
    """Return the text with each value and its base64 form replaced by stars.

    Args:
        text: The text to clean.
        values: The values to hide. Empty values are ignored.

    Returns:
        The masked text.
    """
    forms = {form for value in values if value for form in (value, base64.b64encode(value.encode()).decode())}
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, MASK)
    return text


class Shell:
    """Run commands and write a masked record of each one to a private log file."""

    def __init__(self, log_path: Path) -> None:
        """Keep the path of the log file."""
        self._log_path = log_path
        self._hidden: set[str] = set()

    def hide(self, *values: str) -> None:
        """Mask these values in every later log entry and error message."""
        self._hidden.update(values)

    def run(self, call: Call) -> str:
        """Run a command and return its stdout.

        Raises:
            ShellError: The command cannot start, times out or exits with another code than 0.
        """
        return self.run_split(call)[0]

    def run_split(self, call: Call) -> tuple[str, str]:
        """Run a command and return its stdout and stderr, both unmasked.

        The command gets the environment without `OVH_*` and `AWS_*` variables, plus `call.env`.

        Raises:
            ShellError: The command cannot start, times out or exits with another code than 0.
        """
        env = {key: value for key, value in os.environ.items() if not key.startswith(AMBIENT_PREFIXES)} | call.env
        # Masked per argument, because quoting changes a value that holds a quote.
        command = shlex.join(mask(arg, self._hidden) for arg in call.argv)
        try:
            done = subprocess.run(  # noqa: S603
                call.argv, input=call.stdin, env=env, capture_output=True, timeout=call.timeout, check=False
            )
        except subprocess.TimeoutExpired as expired:
            status = f"timed out after {call.timeout:g} s"
            code, stdout, stderr = None, _decode(expired.stdout), _decode(expired.stderr)
        except OSError as err:
            status = f"cannot start: {err.strerror}"
            code, stdout, stderr = None, "", ""
        else:
            code, status = done.returncode, f"exited with {done.returncode}"
            stdout, stderr = _decode(done.stdout), _decode(done.stderr)
        self._log(f"$ {command}\n{status}\n--- stdout\n{stdout}\n--- stderr\n{stderr}\n")
        if code != 0:
            # Raised outside the except block, so the unmasked TimeoutExpired is not kept as context.
            head = f"command {status}: {command}"
            tail = mask(f"{stdout}\n{stderr}", self._hidden)[-ERROR_TAIL:]
            msg = f"{head}\n{tail}"
            raise ShellError(msg)
        return stdout, stderr

    def _log(self, entry: str) -> None:
        """Append a masked entry to the log file, which has mode 600."""
        self._log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = os.open(self._log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(handle, "a", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(mask(entry, self._hidden))


def _decode(output: bytes | None) -> str:
    """Return command output as text."""
    return (output or b"").decode(errors="replace")
