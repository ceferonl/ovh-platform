"""Fill the OVHcloud Secret Manager of one pad C environment with the platform secrets, its DNS key, the Entra values, the dhi.io pull token and the OpenTofu values.

Each Kubernetes Secret from ``deploy/secrets.toml`` is one OKMS secret on ``srdp/<secret>``, with its
keys as data fields. A value that exists is never replaced. The DNS key, the Entra values and the dhi.io pull
token come from local files and are overwritten when the stored data differs.
The OpenTofu paths come on stdin as one JSON object, merged from the outputs ``okms_secrets`` and
``lake_service_secrets``. Each path is written with its full data when the stored data differs. Every path is read before the first write, so a failed read writes nothing.

Run through ``just padc-secrets <env>``.
"""

import json
import logging
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol

from srdp.setup.local_secrets import LocalSecret, env_value, load_secrets, make_values

logger = logging.getLogger(__name__)

SKIPPED_SECRETS = frozenset(
    {"srdp-postgres", "srdp-ducklake-s3-writer", "srdp-ducklake-s3-reader", "srdp-garage", "srdp-backup-s3-writer"}
)
# Pad C runs DuckLake, so it has no Lakekeeper and no bucket for an Iceberg warehouse.
LAKEKEEPER_SECRETS = frozenset(
    {
        "srdp-lakekeeper",
        "srdp-lakekeeper-admin",
        "srdp-lakekeeper-writer",
        "srdp-lakekeeper-reader",
        "srdp-openfga",
        "srdp-iceberg-s3-writer",
        "srdp-iceberg-s3-reader",
    }
)
SKIPPED_KEYS = frozenset({("srdp-oauth2-proxy", "client-id"), ("srdp-oauth2-proxy", "client-secret")})
DNS_PATH = "srdp/srdp-external-dns"
ENTRA_PATH = "srdp/srdp-entra"
ENTRA_FIELDS = {
    "tenant-id": "ENTRA_TENANT_ID",
    "client-id": "ENTRA_CLIENT_ID_ZITADEL",
    "client-secret": "ENTRA_CLIENT_SECRET_ZITADEL",
    "hr-demo-user": "ENTRA_USER_HR_DEMO",
}
ENTRA_USER_KEY = "ENTRA_USER_HR_DEMO"
DHI_PATH = "srdp/srdp-dhi-pull"
DHI_FIELDS = {"username": "DHI_USERNAME", "token": "DHI_TOKEN"}
TOKEN_URL = "https://www.ovh.com/auth/oauth2/token"  # noqa: S105
REQUEST_TIMEOUT_SECONDS = 30
LAKE_SERVICES = ("api", "cbs-example", "duckdb-ui", "hr", "marimo", "streamlit")
REQUIRED_TOFU_PATHS = frozenset(
    {"srdp/srdp-postgres", "srdp/postgres-ca", "srdp/srdp-chart-values"}
    | {f"srdp/srdp-ducklake-s3-{service}" for service in LAKE_SERVICES}
)
# TODO(#388): only dev still has the shared keys.
OPTIONAL_TOFU_PATHS = frozenset(
    {"mesh/routes", "srdp/srdp-hr-cdc", "srdp/srdp-ducklake-s3-writer", "srdp/srdp-ducklake-s3-reader"}
)


class SecretStore(Protocol):
    """A secret store with one data map per path."""

    def read(self, path: str) -> dict[str, object] | None:
        """Return the data on a path, or None when the path does not exist."""
        ...

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Create a path with its first data."""
        ...

    def update(self, path: str, data: Mapping[str, object]) -> None:
        """Replace the data on an existing path."""
        ...


class _ReadAhead:
    """A store that serves reads from a snapshot and passes writes to the real store."""

    def __init__(self, store: SecretStore, snapshot: dict[str, dict[str, object] | None]) -> None:
        self._store = store
        self._snapshot = snapshot

    def read(self, path: str) -> dict[str, object] | None:
        return self._snapshot[path]

    def create(self, path: str, data: Mapping[str, object]) -> None:
        self._store.create(path, data)

    def update(self, path: str, data: Mapping[str, object]) -> None:
        self._store.update(path, data)


def platform_secrets(specs: tuple[LocalSecret, ...]) -> tuple[LocalSecret, ...]:
    """Drop the Secrets that OpenTofu or Garage own, the backup key, those of Lakekeeper and the OIDC client keys.

    Args:
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The credentials that belong in Secret Manager, in file order.
    """
    skipped = SKIPPED_SECRETS | LAKEKEEPER_SECRETS
    return tuple(s for s in specs if s.secret not in skipped and (s.secret, s.key) not in SKIPPED_KEYS)


def _platform_paths(specs: tuple[LocalSecret, ...]) -> dict[str, tuple[LocalSecret, ...]]:
    """Group the platform credentials by their Secret Manager path."""
    kept = platform_secrets(specs)
    paths = dict.fromkeys(f"srdp/{s.secret}" for s in kept)
    return {path: tuple(s for s in kept if f"srdp/{s.secret}" == path) for path in paths}


def sync_platform_secrets(store: SecretStore, specs: tuple[LocalSecret, ...]) -> list[str]:
    """Create each missing platform secret and add each missing key, and keep every existing value.

    Every path is read and every new value is made before the first write.

    Args:
        store: The secret store.
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The paths that were created or updated.

    Raises:
        ValueError: When a path holds only one half of an RSA key pair. Nothing is written then.
        RuntimeError: When openssl is missing or fails. Nothing is written then.
    """
    wanted = _platform_paths(specs)
    existing = {path: store.read(path) for path in wanted}
    new = {path: make_values([s for s in keys if s.key not in (existing[path] or {})]) for path, keys in wanted.items()}
    written: list[str] = []
    for path, missing in new.items():
        current = existing[path]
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


def read_entra_files(entra_file: Path, user_file: Path) -> dict[str, str]:
    """Read the Entra values for ``srdp-entra`` from two local files.

    Args:
        entra_file: The file with the tenant ID and the Zitadel client ID and secret.
        user_file: The file with the Entra user of the HR demo.

    Returns:
        The value of each field in ``ENTRA_FIELDS``.

    Raises:
        ValueError: If a file does not exist, or a key is missing or empty. The message names the file
            and the key only.
    """
    for path in (entra_file, user_file):
        if not path.is_file():
            msg = f"{path} missing"
            raise ValueError(msg)
    texts = {entra_file: entra_file.read_text(), user_file: user_file.read_text()}
    values: dict[str, str] = {}
    for field, key in ENTRA_FIELDS.items():
        path = user_file if key == ENTRA_USER_KEY else entra_file
        value = env_value(texts[path], key)
        if not value or not value.strip():
            msg = f"{key} missing in {path}"
            raise ValueError(msg)
        values[field] = value.strip()
    return values


def read_dhi_file(path: Path) -> dict[str, str]:
    """Read the dhi.io login for ``srdp-dhi-pull`` from a local file.

    Args:
        path: The file with ``DHI_USERNAME`` and ``DHI_TOKEN`` lines.

    Returns:
        The login as ``username`` and ``token``.

    Raises:
        ValueError: If the file does not exist, or a key is missing or empty. The message names the file
            and the key only.
    """
    if not path.is_file():
        msg = f"{path} missing"
        raise ValueError(msg)
    text = path.read_text()
    values: dict[str, str] = {}
    for field, key in DHI_FIELDS.items():
        value = env_value(text, key)
        if not value or not value.strip():
            msg = f"{key} missing in {path}"
            raise ValueError(msg)
        values[field] = value.strip()
    return values


def read_tofu_secrets(text: str) -> dict[str, dict[str, object]]:
    """Parse the merged JSON of the OpenTofu secret outputs into a data map per path.

    Args:
        text: The JSON object from path to data.

    Returns:
        The data per path.

    Raises:
        ValueError: If the JSON is broken, a required path is missing, a path is unknown, or a path has
            no data or a null value. The message names paths only, never a value.
    """
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as err:
        msg = "the JSON of okms_secrets and lake_service_secrets is not valid"
        raise ValueError(msg) from err
    if not isinstance(raw, dict):
        msg = "the JSON of okms_secrets and lake_service_secrets is not an object"
        raise ValueError(msg)  # noqa: TRY004
    unknown = sorted(set(raw) - REQUIRED_TOFU_PATHS - OPTIONAL_TOFU_PATHS)
    missing = sorted(REQUIRED_TOFU_PATHS - set(raw))
    if unknown or missing:
        msg = f"okms_secrets and lake_service_secrets have unknown paths {unknown} and miss paths {missing}"
        raise ValueError(msg)
    for path, data in raw.items():
        if not isinstance(data, dict) or not data or any(value is None for value in data.values()):
            msg = f"OpenTofu path {path} has no data or a null value"
            raise ValueError(msg)
    return raw


def put_data(store: SecretStore, path: str, data: Mapping[str, object]) -> bool:
    """Create a path, or replace its data when the stored data differs.

    Args:
        store: The secret store.
        path: The path to write.
        data: The full data of the path.

    Returns:
        True when the call wrote a version.
    """
    current = store.read(path)
    if current is None:
        store.create(path, data)
    elif current != data:
        store.update(path, data)
    else:
        return False
    return True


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
        return f"{self._base}/{urllib.parse.quote(path, safe='')}{suffix}"

    def read(self, path: str) -> dict[str, object] | None:
        """Return the data of the current version, or None for a 404.

        Raises:
            urllib.error.HTTPError: For any other error status.
            ValueError: If the response has no data map.
        """
        try:
            body = json.loads(self._call("GET", self._url(path, "?includeData=true")))
        except urllib.error.HTTPError as err:
            if err.code == HTTPStatus.NOT_FOUND:
                return None
            raise
        data = body.get("version", {}).get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            msg = f"OKMS secret {path} has no data map"
            raise ValueError(msg)  # noqa: TRY004
        return {str(k): v for k, v in data.items()}

    def current_version(self, path: str) -> int | None:
        """Return the current version number without reading data, or None for a 404.

        Raises:
            urllib.error.HTTPError: For any other error status.
            ValueError: If the response has no integer ``metadata.currentVersion``.
        """
        try:
            body = json.loads(self._call("GET", self._url(path)))
        except urllib.error.HTTPError as err:
            if err.code == HTTPStatus.NOT_FOUND:
                return None
            err.add_note(f"OKMS secret {path}")
            raise
        metadata = body.get("metadata") if isinstance(body, dict) else None
        version = metadata.get("currentVersion") if isinstance(metadata, dict) else None
        if not isinstance(version, int) or isinstance(version, bool):
            msg = f"OKMS secret {path} has no integer currentVersion"
            raise ValueError(msg)  # noqa: TRY004
        return version

    def create(self, path: str, data: Mapping[str, object]) -> None:
        """Create a secret with its first version."""
        self._call("POST", self._base, {"path": path, "version": {"data": data}})

    def update(self, path: str, data: Mapping[str, object]) -> None:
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


def run(
    store: SecretStore,
    specs: tuple[LocalSecret, ...],
    files: Mapping[str, Mapping[str, object]],
    tofu: Mapping[str, Mapping[str, object]],
) -> list[str]:
    """Read every path, then fill the platform, local file and OpenTofu paths, and log the paths and field names.

    Args:
        store: The secret store.
        specs: The credentials from ``deploy/secrets.toml``.
        files: The data per path that comes from local files, such as the DNS key and the Entra values.
        tofu: The data per OpenTofu path.

    Returns:
        The paths that were written.
    """
    wanted = _platform_paths(specs)
    snapshot = {path: store.read(path) for path in (*wanted, *files, *tofu)}
    view = _ReadAhead(store, snapshot)
    written = sync_platform_secrets(view, specs)
    for path in written:
        logger.info("wrote %s with keys %s", path, ", ".join(s.key for s in wanted[path]))
    for path, data in {**files, **tofu}.items():
        if put_data(view, path, data):
            logger.info("wrote %s with keys %s", path, ", ".join(data))
            written.append(path)
    return written


def main(argv: list[str]) -> None:
    """Fill Secret Manager from ``argv``, the OpenTofu JSON on stdin and the environment.

    Args:
        argv: ``[env, dns_file, entra_file, user_file, dhi_file]``.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    env, dns_file, entra_file, user_file, dhi_file = argv
    tofu = read_tofu_secrets(sys.stdin.read())
    dns_key = read_dns_key(Path(dns_file), env)
    entra = read_entra_files(Path(entra_file), Path(user_file))
    dhi = read_dhi_file(Path(dhi_file))
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    store = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    run(store, load_secrets(), {DNS_PATH: dns_key, ENTRA_PATH: entra, DHI_PATH: dhi}, tofu)


if __name__ == "__main__":
    main(sys.argv[1:])
