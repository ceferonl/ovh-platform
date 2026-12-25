# SPDX-License-Identifier: MPL-2.0
"""Run subprocesses with masked output and read the settings of the recovery test."""

import base64
import json
import logging
import os
import re
import shlex
import subprocess
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, ConfigDict, Field, SecretStr

logger = logging.getLogger(__name__)

MASK = "***"
AMBIENT_PREFIXES = ("OVH_", "AWS_", "TF_VAR_")
AMBIENT_NAMES = frozenset({"KUBECONFIG"})
ERROR_LINES = 40
IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
_GROUP = "[0-9A-Fa-f]{1,4}"
_GROUPS = f"(?:{_GROUP}(?::{_GROUP}){{0,6}})?"
# Eight groups, or fewer with a double colon, so a time and a MAC address do not match.
IPV6 = re.compile(f"(?<![0-9A-Za-z])(?:(?:{_GROUP}:){{7}}{_GROUP}|{_GROUPS}::{_GROUPS})(?![0-9A-Za-z])")
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
SECRET_KEY = re.compile("PASSWORD|SECRET")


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
    show_output: bool = False
    hold_lock: bool = False
    stdout_path: Path | None = None
    stderr_lines: re.Pattern[str] | None = None


class ShellError(RuntimeError):
    """A command or a setting cannot be used."""


class _SettingsFile:
    """Values of one file with shell assignments."""

    def __init__(self, name: str, raw: dict[str, str]) -> None:
        """Keep the file name and the unparsed value of each key."""
        self._name = name
        self._raw = raw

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

    def secrets(self) -> set[str]:
        """Return the values of the keys that name a password or a secret, as they are in the file."""
        return {value for key, value in self._raw.items() if SECRET_KEY.search(key)}


def _read_settings_file(path: Path) -> _SettingsFile:
    """Return the assignments of a file.

    Raises:
        ShellError: The file cannot be read.
    """
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as err:
        msg = f"cannot read {path.name}: {err.strerror}"
        raise ShellError(msg) from err
    raw = {match[1]: match[2].strip() for line in content.splitlines() if (match := ASSIGNMENT.match(line))}
    return _SettingsFile(path.name, raw)


def read_secret_values(path: Path) -> set[str]:
    """Return the passwords and secrets in a file with assignments, without its user names and IDs.

    Raises:
        ShellError: The file cannot be read.
    """
    return _read_settings_file(path).secrets()


def load_settings(config_dir: Path) -> Settings:
    """Read the settings from the files in the configuration directory.

    Args:
        config_dir: The directory with the `*.secrets` files.

    Returns:
        The settings. The client of the test is None while its file does not exist.

    Raises:
        ShellError: A file or a key is missing, or the demo project is the dev project.
    """
    demo = _read_settings_file(config_dir / "ovhcloud.secrets")
    dev = _read_settings_file(config_dir / "ovhcloud-dev.secrets")
    admin = _read_settings_file(config_dir / "ovhcloud-admin.secrets")
    dns = _read_settings_file(config_dir / "ovhcloud-padc-dns.secrets")
    client_path = config_dir / "ovhcloud-restore-test.secrets"
    client = _read_settings_file(client_path) if client_path.exists() else None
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
    """Return the text with each value and its base64 and JSON forms replaced by stars.

    Args:
        text: The text to clean.
        values: The values to hide. Empty values are ignored.

    Returns:
        The masked text.
    """
    forms = {form for value in values if value for form in _forms(value)}
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, MASK)
    return text


def _forms(value: str) -> tuple[str, ...]:
    """Return the value, its base64 form and its JSON-escaped forms."""
    escaped = (json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1])
    return (value, base64.b64encode(value.encode()).decode(), *escaped)


class Shell:
    """Run commands and write a masked record of each one to a private log file."""

    def __init__(self, log_path: Path) -> None:
        """Keep the path of the log file."""
        self._log_path = log_path
        self._hidden: set[str] = set()
        self._lock: tuple[int, ...] = ()

    def hide(self, *values: str) -> None:
        """Mask these values in every later log entry and error message."""
        self._hidden.update(values)

    def hold(self, lock: int) -> None:
        """Give this file descriptor to every later command with `hold_lock`."""
        self._lock = (lock,)

    def clean(self, text: str) -> str:
        """Return the text with every hidden value and every IP address masked."""
        return IPV6.sub(MASK, IPV4.sub(MASK, mask(text, self._hidden)))

    def run(self, call: Call) -> str:
        """Run a command and return its stdout.

        Raises:
            ShellError: The command cannot start, times out or exits with another code than 0.
        """
        return self.run_split(call)[0]

    def run_split(self, call: Call) -> tuple[str, str]:
        """Run a command and return its stdout and stderr, both unmasked.

        With `call.stdout_path`, the bytes of stdout go to that file and the returned stdout is empty.

        The command gets the environment without `OVH_*`, `AWS_*`, `TF_VAR_*` and `KUBECONFIG`, plus `call.env`.
        The log holds the output only with `call.show_output`, and the last lines of stderr of a failed command.
        With `call.stderr_lines`, the log and the error only hold the lines of stderr that match it.
        After Ctrl-C, a command with `call.hold_lock` ends by itself first, and another command is killed.

        Raises:
            KeyboardInterrupt: The operator pressed Ctrl-C.
            ShellError: The command cannot start, times out or exits with another code than 0.
        """
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(AMBIENT_PREFIXES) and key not in AMBIENT_NAMES
        } | call.env
        # Masked per argument, because quoting changes a value that holds a quote.
        command = shlex.join(self.clean(arg) for arg in call.argv)
        kept = self._lock if call.hold_lock else ()
        try:
            with _stdout_target(call.stdout_path) as target:
                process = subprocess.Popen(  # noqa: S603
                    call.argv,
                    stdin=None if call.stdin is None else subprocess.PIPE,
                    env=env,
                    stdout=target,
                    stderr=subprocess.PIPE,
                    pass_fds=kept,
                )
                done = _finish(process, call)
        except subprocess.TimeoutExpired as expired:
            status = f"timed out after {call.timeout:g} s"
            code, stdout, stderr = None, expired.stdout or b"", expired.stderr or b""
        except OSError as err:
            status = f"cannot start: {err.strerror}"
            code, stdout, stderr = None, b"", b""
        else:
            code, status = done.returncode, f"exited with {done.returncode}"
            stdout, stderr = done.stdout or b"", done.stderr
        head = f"$ {command}\n{status}"
        out, err_text = _decode(stdout), _decode(stderr)
        err_shown = _matching(err_text, call.stderr_lines)
        if code == 0:
            written = call.stdout_path.stat().st_size if call.stdout_path else len(stdout)
            sizes = f"stdout {written} bytes, stderr {len(stderr)} bytes"
            full = f"--- stdout\n{out}\n--- stderr\n{err_shown}"
            self._log(f"{head}\n{full if call.show_output else sizes}\n")
            return out, err_text
        report = f"{head}\n{self._failure(out, err_shown, show_output=call.show_output)}"
        self._log(f"{report}\n")
        # Raised outside the except block, so the unmasked TimeoutExpired is not kept as context.
        raise ShellError(report)

    def _failure(self, stdout: str, stderr: str, *, show_output: bool) -> str:
        """Return the masked last lines of the output of a failed command."""
        withheld = f"stdout withheld ({len(stdout.encode())} bytes)"
        shown = self._tail(stdout) if show_output else withheld
        return f"--- stdout\n{shown}\n--- stderr\n{self._tail(stderr)}"

    def _tail(self, text: str) -> str:
        """Return the last lines of a text, masked before the cut."""
        return "\n".join(self.clean(text).splitlines()[-ERROR_LINES:])

    def _log(self, entry: str) -> None:
        """Append a masked entry to the log file, which has mode 600."""
        self._log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = os.open(self._log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(handle, "a", encoding="utf-8") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(self.clean(entry))


def _finish(process: subprocess.Popen[bytes], call: Call) -> subprocess.CompletedProcess[bytes]:
    """Wait until a command ends and return its output.

    Raises:
        KeyboardInterrupt: The operator pressed Ctrl-C.
        subprocess.TimeoutExpired: The command took too long and is killed.
    """
    with process:
        try:
            stdout, stderr = process.communicate(call.stdin, timeout=call.timeout)
        except KeyboardInterrupt:
            if call.hold_lock:
                # The terminal gives the signal to the command too, and a second one can cut its cleanup short.
                logger.warning("Interrupted. Wait until %s has ended, and do not press Ctrl-C again.", call.argv[0])
                process.communicate()
            else:
                process.kill()
            raise
        except BaseException:
            process.kill()
            raise
    return subprocess.CompletedProcess(call.argv, process.returncode, stdout, stderr)


@contextmanager
def _stdout_target(path: Path | None) -> Generator[BinaryIO | int]:
    """Yield a new file with mode 600, or a pipe without a path."""
    if path is None:
        yield subprocess.PIPE
        return
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as file:
        os.fchmod(file.fileno(), 0o600)
        yield file


def _matching(text: str, pattern: re.Pattern[str] | None) -> str:
    """Return the lines that match a pattern, or the whole text without a pattern."""
    return text if pattern is None else "\n".join(line for line in text.splitlines() if pattern.search(line))


def _decode(output: bytes) -> str:
    """Return command output as text."""
    return output.decode(errors="replace")
