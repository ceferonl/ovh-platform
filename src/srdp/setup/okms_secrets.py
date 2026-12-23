"""Fill the OVHcloud Secret Manager of one pad C environment with the platform secrets and its DNS key.

Each Kubernetes Secret from ``deploy/secrets.toml`` is one OKMS secret on ``srdp/<secret>``, with its
keys as data fields. A value that exists is never replaced. The DNS key is overwritten from the hub file.
Every path is read before the first write, so a failed read writes nothing.

Run through ``just padc-secrets <env>``.
"""

import json
import logging
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http import HTTPStatus
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol

from srdp.setup.local_secrets import LocalSecret, load_secrets

logger = logging.getLogger(__name__)

SKIPPED_SECRETS = frozenset({"srdp-postgres", "srdp-ducklake-s3-writer", "srdp-ducklake-s3-reader", "srdp-garage"})
SKIPPED_KEYS = frozenset({("srdp-oauth2-proxy", "client-id"), ("srdp-oauth2-proxy", "client-secret")})
DNS_PATH = "srdp/srdp-external-dns"
TOKEN_URL = "https://www.ovh.com/auth/oauth2/token"  # noqa: S105
REQUEST_TIMEOUT_SECONDS = 30


class SecretStore(Protocol):
    """A secret store with one data map per path."""

    def read(self, path: str) -> dict[str, str] | None:
        """Return the data on a path, or None when the path does not exist."""
        ...

    def create(self, path: str, data: dict[str, str]) -> None:
        """Create a path with its first data."""
        ...

    def update(self, path: str, data: dict[str, str]) -> None:
        """Replace the data on an existing path."""
        ...


class _ReadAhead:
    """A store that serves reads from a snapshot and passes writes to the real store."""

    def __init__(self, store: SecretStore, snapshot: dict[str, dict[str, str] | None]) -> None:
        self._store = store
        self._snapshot = snapshot

    def read(self, path: str) -> dict[str, str] | None:
        return self._snapshot[path]

    def create(self, path: str, data: dict[str, str]) -> None:
        self._store.create(path, data)

    def update(self, path: str, data: dict[str, str]) -> None:
        self._store.update(path, data)


def platform_secrets(specs: tuple[LocalSecret, ...]) -> tuple[LocalSecret, ...]:
    """Drop the Secrets that OpenTofu or Garage own and the OIDC client keys that Zitadel makes.

    Args:
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The credentials that belong in Secret Manager, in file order.
    """
    return tuple(s for s in specs if s.secret not in SKIPPED_SECRETS and (s.secret, s.key) not in SKIPPED_KEYS)


def _platform_paths(specs: tuple[LocalSecret, ...]) -> dict[str, tuple[LocalSecret, ...]]:
    """Group the platform credentials by their Secret Manager path."""
    kept = platform_secrets(specs)
    paths = dict.fromkeys(f"srdp/{s.secret}" for s in kept)
    return {path: tuple(s for s in kept if f"srdp/{s.secret}" == path) for path in paths}


def sync_platform_secrets(store: SecretStore, specs: tuple[LocalSecret, ...]) -> list[str]:
    """Create each missing platform secret and add each missing key, and keep every existing value.

    Every path is read before the first write.

    Args:
        store: The secret store.
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The paths that were created or updated.
    """
    wanted = _platform_paths(specs)
    existing = {path: store.read(path) for path in wanted}
    written: list[str] = []
    for path, keys in wanted.items():
        current = existing[path]
        missing = {s.key: s.make() for s in keys if current is None or s.key not in current}
        if current is None:
            store.create(path, missing)
        elif missing:
            store.update(path, {**missing, **current})
        else:
            continue
        written.append(path)
    return written


def read_dns_key(path: Path, env: str) -> dict[str, str]:
    """Read the DNS key of one environment from the hub file.

    Args:
        path: The file with ``DNS_<ENV>_CLIENT_ID`` and ``DNS_<ENV>_CLIENT_SECRET`` lines.
        env: The environment, such as ``dev``.

    Returns:
        The key as ``client-id`` and ``client-secret``.

    Raises:
        ValueError: If a line of the environment is missing or empty. The message names the key only.
    """
    lines = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    names = {"client-id": f"DNS_{env.upper()}_CLIENT_ID", "client-secret": f"DNS_{env.upper()}_CLIENT_SECRET"}
    for name in names.values():
        if not lines.get(name, "").strip():
            msg = f"{name} missing in {path}"
            raise ValueError(msg)
    return {field: lines[name].strip() for field, name in names.items()}


def put_dns_key(store: SecretStore, key: dict[str, str]) -> None:
    """Create the DNS key on ``DNS_PATH``, or overwrite it when the stored value differs.

    Args:
        store: The secret store.
        key: The DNS key as ``client-id`` and ``client-secret``.
    """
    current = store.read(DNS_PATH)
    if current is None:
        store.create(DNS_PATH, key)
    elif current != key:
        store.update(DNS_PATH, key)


class OkmsClient:
    """The Secret Manager REST API of one OKMS domain."""

    def __init__(
        self,
        endpoint: str,
        okms_id: str,
        token: str,
        urlopen: Callable[..., HTTPResponse] = urllib.request.urlopen,
    ) -> None:
        """Store the regional endpoint, the OKMS domain ID, the bearer token and the opener."""
        self._base = f"{endpoint.rstrip('/')}/api/{okms_id}/v2/secret"
        self._token = token
        self._urlopen = urlopen

    def _call(self, method: str, url: str, body: dict[str, object] | None = None) -> bytes:
        request = urllib.request.Request(  # noqa: S310  # https endpoint from the padc-access output
            url,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        with self._urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.read()

    def _url(self, path: str, suffix: str = "") -> str:
        return f"{self._base}/{urllib.parse.quote(path, safe='/')}{suffix}"

    def read(self, path: str) -> dict[str, str] | None:
        """Return the data of the current version, or None for a 404.

        Raises:
            urllib.error.HTTPError: For any other error status.
            ValueError: If the response has no data map of strings.
        """
        try:
            body = json.loads(self._call("GET", self._url(path, "?includeData=true")))
        except urllib.error.HTTPError as err:
            if err.code == HTTPStatus.NOT_FOUND:
                return None
            raise
        data = body.get("version", {}).get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            msg = f"OKMS secret {path} has no data map of strings"
            raise ValueError(msg)
        return {str(k): v for k, v in data.items()}

    def create(self, path: str, data: dict[str, str]) -> None:
        """Create a secret with its first version."""
        self._call("POST", self._base, {"path": path, "version": {"data": data}})

    def update(self, path: str, data: dict[str, str]) -> None:
        """Create a new version of a secret with the full data."""
        self._call("POST", self._url(path, "/version"), {"data": data})


def fetch_token(
    client_id: str, client_secret: str, urlopen: Callable[..., HTTPResponse] = urllib.request.urlopen
) -> str:
    """Get an OVHcloud access token with the client credentials of a service account.

    Raises:
        urllib.error.HTTPError: If the token endpoint refuses the credentials.
        ValueError: If the response has no access token.
    """
    form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret, "scope": "all"}
    request = urllib.request.Request(  # fixed https URL
        TOKEN_URL, method="POST", data=urllib.parse.urlencode(form).encode()
    )
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        token = json.loads(response.read()).get("access_token")
    if not isinstance(token, str) or not token:
        msg = f"{TOKEN_URL} gave no access_token"
        raise ValueError(msg)
    return token


def run(store: SecretStore, specs: tuple[LocalSecret, ...], dns_key: dict[str, str]) -> list[str]:
    """Read every path, then fill the platform secrets and the DNS key, and log the paths and key names.

    Args:
        store: The secret store.
        specs: The credentials from ``deploy/secrets.toml``.
        dns_key: The DNS key as ``client-id`` and ``client-secret``.

    Returns:
        The paths that were written.
    """
    wanted = _platform_paths(specs)
    snapshot = {path: store.read(path) for path in (*wanted, DNS_PATH)}
    view = _ReadAhead(store, snapshot)
    written = sync_platform_secrets(view, specs)
    for path in written:
        logger.info("wrote %s with keys %s", path, ", ".join(s.key for s in wanted[path]))
    put_dns_key(view, dns_key)
    if snapshot[DNS_PATH] != dns_key:
        logger.info("wrote %s with keys %s", DNS_PATH, ", ".join(dns_key))
        written.append(DNS_PATH)
    return written


def main(argv: list[str]) -> None:
    """Fill Secret Manager for ``argv = [env, dns_file]`` with the keys from the environment."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    env, dns_file = argv
    dns_key = read_dns_key(Path(dns_file), env)
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    store = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    run(store, load_secrets(), dns_key)


if __name__ == "__main__":
    main(sys.argv[1:])
