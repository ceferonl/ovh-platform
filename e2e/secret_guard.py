"""Checks that no secret reaches the screen, a URL, a log, video metadata or the presentation."""

import html
import re
import secrets
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qsl, unquote, unquote_plus, urlsplit

from pydantic import BaseModel, Field

MIN_KNOWN_LENGTH = 8
ALLOWED_HOST_PREFIXES = ("dagster", "duckdb", "marquez")
ALLOWED_MEDIA_TAGS = frozenset({"encoder", "duration"})
SECRET_KEY_PATTERN = re.compile(r"PASSWORD|SECRET|TOKEN|MASTERKEY|_KEY$|PAT$")
QUERY_PARAMETERS = ("code", "state", "token", "access_token", "id_token")
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("bearer", re.compile(r"Bearer\s+(?!\$TOKEN\b)[A-Za-z0-9._~+/=-]{8,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
QUERY_PATTERN = re.compile(r"[?&](" + "|".join(QUERY_PARAMETERS) + r")=")
PROBE_PREFIX = "probe-"
PROBE_BYTES = 12


class Finding(NamedTuple):
    """One place where a secret or a secret pattern was seen.

    Attributes:
        name: Key name or pattern name. Never the value.
        place: Where the scan found it.
    """

    name: str
    place: str

    def __str__(self) -> str:
        """Return the finding without any value."""
        return f"{self.name} in {self.place}"


class SecretLeakError(AssertionError):
    """A secret showed up where it must not."""


class NavigationError(AssertionError):
    """The page went to a host or path outside the allowed list."""


class UnsafeEnvironmentError(RuntimeError):
    """The environment makes the tooling log secrets."""


class MediaSection(BaseModel):
    """The tags of the `format` or of one stream in `ffprobe` output."""

    tags: dict[str, str] = Field(default_factory=dict)


class MediaReport(BaseModel):
    """The part of `ffprobe -of json -show_format -show_streams` output that holds tags."""

    format: MediaSection
    streams: list[MediaSection] = Field(default_factory=list)


def _squash(text: str) -> str:
    return "".join(text.split())


def _dedupe(findings: Sequence[Finding]) -> list[Finding]:
    return list(dict.fromkeys(findings))


class SecretGuard:
    """Scans text, bytes and URLs for known secret values and for secret patterns."""

    def __init__(self, known: Mapping[str, str]) -> None:
        """Store the known values.

        Args:
            known: Secret values by name. A value shorter than `MIN_KNOWN_LENGTH` is not scanned.
        """
        self._known = dict(known)
        self._scanned = {name: _squash(value) for name, value in self._known.items() if len(value) >= MIN_KNOWN_LENGTH}

    @property
    def ignored_names(self) -> tuple[str, ...]:
        """Names of the known values that are too short to scan."""
        return tuple(name for name in self._known if name not in self._scanned)

    def with_values(self, extra: Mapping[str, str]) -> "SecretGuard":
        """Return a new guard that knows the extra values next to the current ones."""
        return SecretGuard({**self._known, **extra})

    def scan(self, text: str, place: str) -> list[Finding]:
        """Scan text.

        Args:
            text: The text to scan.
            place: Where the text came from, used in a finding.

        Returns:
            One finding per known value and per pattern that matches.
        """
        squashed = _squash(text)
        findings = [Finding(name, place) for name, value in self._scanned.items() if value in squashed]
        findings.extend(Finding(name, place) for name, pattern in PATTERNS if pattern.search(text))
        findings.extend(Finding(f"query {match}", place) for match in dict.fromkeys(QUERY_PATTERN.findall(text)))
        return _dedupe(findings)

    def scan_bytes(self, data: bytes, place: str) -> list[Finding]:
        """Scan the bytes of a file as text, ignoring bytes that do not decode."""
        return self.scan(data.decode("utf-8", errors="replace"), place)

    def scan_url(self, url: str, place: str) -> list[Finding]:
        """Scan a URL as given, percent-decoded and as separate query values."""
        findings = self.scan(url, place)
        for decoded in (unquote(url), unquote_plus(url)):
            findings.extend(self.scan(decoded, place))
        for _key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
            findings.extend(self.scan(value, place))
        return _dedupe(findings)


def _parse_env_lines(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _read_lines(path: Path) -> dict[str, str]:
    if not path.is_file():
        msg = f"secret file not found: {path}"
        raise FileNotFoundError(msg)
    return _parse_env_lines(path.read_text(encoding="utf-8"))


def load_known_secrets(env_file: Path, secret_files: Sequence[Path]) -> dict[str, str]:
    """Collect the secret values to scan for.

    Args:
        env_file: A `.env` file. Only keys that point to a secret count.
        secret_files: Secret files in which every non-empty value counts.

    Returns:
        Values by name. A secret-file name is `<stem>:<KEY>`.

    Raises:
        FileNotFoundError: A file is missing. The message names the path.
    """
    known = {key: value for key, value in _read_lines(env_file).items() if value and SECRET_KEY_PATTERN.search(key)}
    for path in secret_files:
        known.update({f"{path.stem}:{key}": value for key, value in _read_lines(path).items() if value})
    return known


def check_debug_env(environ: Mapping[str, str]) -> None:
    """Stop when `DEBUG` or `PWDEBUG` has a value, because Playwright then logs its calls.

    Raises:
        UnsafeEnvironmentError: One of the variables is set.
    """
    for name in ("DEBUG", "PWDEBUG"):
        if environ.get(name):
            msg = f"{name} is set. Unset it, because Playwright then logs every call."
            raise UnsafeEnvironmentError(msg)


def check_navigation(url: str, domain: str) -> None:
    """Stop when a URL is outside the screens the recording may show.

    Args:
        url: The URL the page went to.
        domain: Base domain of the stack.

    Raises:
        NavigationError: Host, scheme or path is not allowed. The message omits the query.
    """
    if url == "about:blank":
        return
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    where = f"{parts.hostname or '?'}/{segments[0] if segments else ''}"
    allowed_hosts = {f"{prefix}.{domain}" for prefix in ALLOWED_HOST_PREFIXES}
    query_keys = {key for key, _ in parse_qsl(parts.query, keep_blank_values=True)}
    reason = None
    if parts.scheme != "https" or parts.hostname not in allowed_hosts:
        reason = "host not allowed"
    elif parts.path.startswith("/oauth2/"):
        reason = "oauth2 path"
    elif any("token" in segment.lower() for segment in segments):
        reason = "token path"
    elif query_keys & set(QUERY_PARAMETERS):
        reason = "token query parameter"
    if reason:
        msg = f"navigation stopped ({reason}): {where}"
        raise NavigationError(msg)


def check_media_metadata(report: MediaReport, guard: SecretGuard) -> list[Finding]:
    """Flag tags outside the allowed list and scan every tag value.

    Args:
        report: Parsed `ffprobe` output.
        guard: The guard that scans the tag values.

    Returns:
        The findings, without values.
    """
    sections = [("format", report.format)]
    sections.extend((f"stream {index}", stream) for index, stream in enumerate(report.streams))
    findings: list[Finding] = []
    for place, section in sections:
        for tag, value in section.tags.items():
            if tag.lower() not in ALLOWED_MEDIA_TAGS:
                findings.append(Finding(f"tag {tag}", place))
            findings.extend(guard.scan(value, f"{place} tag {tag}"))
    return _dedupe(findings)


def probe_value() -> str:
    """Return a random fake secret for the check on the check."""
    return PROBE_PREFIX + secrets.token_hex(PROBE_BYTES)


def probe_page(value: str) -> str:
    """Return an HTML page that shows the value in body text and in an input field."""
    escaped = html.escape(value, quote=True)
    return (
        '<!doctype html>\n<html><head><meta charset="utf-8"><title>probe</title></head>\n'
        f'<body><p>{escaped}</p><input value="{escaped}"></body></html>\n'
    )
