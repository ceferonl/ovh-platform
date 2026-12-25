"""Checks that no secret reaches the screen, a URL, a log, video metadata or the presentation."""

import html
import ipaddress
import re
import secrets
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple
from urllib.parse import SplitResult, parse_qsl, unquote, unquote_plus, urlsplit

from pydantic import BaseModel, Field

MIN_KNOWN_LENGTH = 8
ALLOWED_HOST_PREFIXES = ("dagster", "duckdb", "marquez")
# Grafana has no host of its own. It serves under this path of the base domain.
GRAFANA_SEGMENT = "grafana"
ALLOWED_MEDIA_TAGS = frozenset({"encoder", "duration"})
SECRET_KEY_PATTERN = re.compile(r"PASSWORD|SECRET|TOKEN|MASTERKEY|_KEY$|PAT$")
QUERY_PARAMETERS = ("code", "state", "token", "access_token", "id_token")
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("bearer", re.compile(r"Bearer\s+(?!\$TOKEN\b)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
QUERY_PATTERN = re.compile(r"[?&#](" + "|".join(QUERY_PARAMETERS) + r")=", re.IGNORECASE)
PRIVATE_WORD_REACH = 40
ACCOUNT_WORDS = r"(?i:tenant|okms|project)"
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
PRIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"[\w.%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")),
    ("ipv4", re.compile(rf"(?<!\d)(?<!\d\.){OCTET}(?:\.{OCTET}){{3}}(?!\.?\d)")),
    ("amount", re.compile(r"(?:€|\bEUR)\s*[-\u2212]?\s*\d|\d\s*(?:€|EUR\b|(?i:euros?)\b)")),
    ("amount", re.compile(r"\$\s*[-\u2212]?\s*\d+[.,]\d")),
    ("account id", re.compile(r"(?i)(?<![^\W_])[a-z]{2}\d+-ovh(?![^\W_])")),
    ("account id", re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32}(?![0-9A-Fa-f])")),
    ("account id", re.compile(rf"{ACCOUNT_WORDS}[\s\S]{{0,{PRIVATE_WORD_REACH}}}?(?i:{UUID})")),
)
IPV6_CANDIDATE = re.compile(r"(?<![0-9A-Za-z_])[0-9A-Fa-f:]{2,}(?![0-9A-Za-z_])")
IPV6_GROUPS = 8
IPV6_SHORT_GROUPS = 3
MAX_DECODE_ROUNDS = 5
INLINE_COMMENT = re.compile(r"\s+#.*$")
QUOTED_VALUE = re.compile(r"(['\"])(.*?)\1")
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


def raise_findings(findings: Sequence[Finding]) -> None:
    """Stop when there is a finding.

    Raises:
        SecretLeakError: There is at least one finding. The message names keys and places only.
    """
    if findings:
        msg = "secret found: " + "; ".join(str(finding) for finding in findings)
        raise SecretLeakError(msg)


class NavigationError(AssertionError):
    """The page went to a host or path outside the allowed list."""


class UnsafeEnvironmentError(RuntimeError):
    """The environment makes the tooling log secrets."""


class MediaSection(BaseModel):
    """The tags of the `format` or of one stream in `ffprobe` output."""

    tags: dict[str, str] = Field(default_factory=dict)
    duration: str | None = None


class MediaReport(BaseModel):
    """The part of `ffprobe -of json -show_format -show_streams` output that holds tags."""

    format: MediaSection
    streams: list[MediaSection] = Field(default_factory=list)


def _squash(text: str) -> str:
    return "".join(text.split())


def _dedupe(findings: Sequence[Finding]) -> list[Finding]:
    return list(dict.fromkeys(findings))


def _url_pairs(parts: SplitResult) -> list[tuple[str, str]]:
    """Return the query and fragment parameters of a split URL."""
    return [*parse_qsl(parts.query, keep_blank_values=True), *parse_qsl(parts.fragment, keep_blank_values=True)]


def _decoded_forms(url: str) -> list[str]:
    """Return the URL after each round of percent-decoding, up to `MAX_DECODE_ROUNDS`."""
    forms: list[str] = []
    current = url
    for _ in range(MAX_DECODE_ROUNDS):
        forms.extend(form for form in (unquote_plus(current), unquote(current)) if form != url)
        decoded = unquote(current)
        if decoded == current:
            break
        current = decoded
    return list(dict.fromkeys(forms))


class SecretGuard:
    """Scans text, bytes and URLs for known secret values and for secret patterns."""

    def __init__(self, known: Mapping[str, str]) -> None:
        """Store the known values.

        Args:
            known: Secret values by name. A value shorter than `MIN_KNOWN_LENGTH` is not scanned.
        """
        self._known = dict(known)
        squashed = {name: _squash(value) for name, value in self._known.items()}
        self._scanned = {name: value for name, value in squashed.items() if len(value) >= MIN_KNOWN_LENGTH}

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
        findings: list[Finding] = []
        for variant in dict.fromkeys((text, html.unescape(text))):
            squashed = _squash(variant)
            findings.extend(Finding(name, place) for name, value in self._scanned.items() if value in squashed)
            findings.extend(Finding(name, place) for name, pattern in PATTERNS if pattern.search(variant))
            found = dict.fromkeys(match.lower() for match in QUERY_PATTERN.findall(variant))
            findings.extend(Finding(f"query {match}", place) for match in found)
        return _dedupe(findings)

    def scan_bytes(self, data: bytes, place: str) -> list[Finding]:
        """Scan the bytes of a file as text, ignoring bytes that do not decode.

        Args:
            data: The file content.
            place: Where the data came from, used in a finding.

        Returns:
            The findings of `scan` on the decoded text.
        """
        return self.scan(data.decode("utf-8", errors="replace"), place)

    def scan_url(self, url: str, place: str) -> list[Finding]:
        """Scan a URL as given, percent-decoded and as separate query and fragment values.

        Args:
            url: The URL to scan.
            place: Where the URL came from, used in a finding.

        Returns:
            The findings, without values.
        """
        findings = self.scan(url, place)
        for decoded in _decoded_forms(url):
            findings.extend(self.scan(decoded, place))
        for _key, value in _url_pairs(urlsplit(url)):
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
        quoted = QUOTED_VALUE.match(value)
        values[key.strip()] = quoted.group(2) if quoted else INLINE_COMMENT.sub("", value)
    return values


def read_env_file(path: Path) -> dict[str, str]:
    """Parse a `.env` or `.secrets` file.

    Args:
        path: The file.

    Returns:
        Values by key.

    Raises:
        FileNotFoundError: The file is missing. The message names the path.
    """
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
    known = {key: value for key, value in read_env_file(env_file).items() if value and SECRET_KEY_PATTERN.search(key)}
    for path in secret_files:
        known.update({f"{path.stem}:{key}": value for key, value in read_env_file(path).items() if value})
    return known


def check_debug_env(environ: Mapping[str, str]) -> None:
    """Stop when `DEBUG` or `PWDEBUG` has a value, because Playwright then logs its calls.

    Args:
        environ: The process environment.

    Returns:
        None. The function raises when the environment is unsafe.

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
    segments = [unquote(segment) for segment in parts.path.split("/") if segment]
    where = f"{parts.hostname or '?'}/{segments[0] if segments else ''}"
    allowed_hosts = {f"{prefix}.{domain}" for prefix in ALLOWED_HOST_PREFIXES}
    on_grafana = parts.hostname == domain and segments[:1] == [GRAFANA_SEGMENT]
    query_keys = {key.lower() for key, _ in _url_pairs(parts)}
    reason = None
    if parts.username is not None or parts.password is not None:
        reason = "userinfo in URL"
    elif parts.scheme != "https" or not (parts.hostname in allowed_hosts or on_grafana):
        reason = "host not allowed"
    elif segments and segments[0].lower() == "oauth2":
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


def _is_ipv6(candidate: str) -> bool:
    """Return True for an address of eight groups, or of at least three groups around `::`."""
    if candidate.endswith(":") and not candidate.endswith("::"):
        candidate = candidate[:-1]
    if candidate.startswith(":") and not candidate.startswith("::"):
        candidate = candidate[1:]
    groups = [group for group in candidate.split(":") if group]
    if len(groups) < (IPV6_SHORT_GROUPS if "::" in candidate else IPV6_GROUPS):
        return False
    try:
        ipaddress.IPv6Address(candidate)
    except ValueError:
        return False
    return True


def private_findings(text: str, place: str) -> list[Finding]:
    """Scan text for personal and account data.

    Args:
        text: The text to scan.
        place: Where the text came from, used in a finding.

    Returns:
        One finding per kind that matches: `email`, `ipv4`, `ipv6`, `amount` or `account id`.
    """
    findings = [Finding(name, place) for name, pattern in PRIVATE_PATTERNS if pattern.search(text)]
    if any(_is_ipv6(candidate) for candidate in IPV6_CANDIDATE.findall(text)):
        findings.append(Finding("ipv6", place))
    return _dedupe(findings)


def labelled_uuid(value: str, page_text: str) -> str | None:
    """Join the UUID of a field with the account word of its page, for `private_findings`.

    Args:
        value: The value of one field.
        page_text: The visible text of the frame of the field.

    Returns:
        The account word followed by the UUID, or None when one of the two is missing.
    """
    word = re.search(ACCOUNT_WORDS, page_text)
    uuid = re.search(UUID, value, re.IGNORECASE)
    return f"{word[0]} {uuid[0]}" if word and uuid else None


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
