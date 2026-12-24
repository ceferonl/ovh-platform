"""Helpers of the cloud-run checks: TLS, login redirect and write probe."""

import socket
import ssl
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import httpx
from pydantic import BaseModel

from stack import API_CONTAINER, ERROR_PREFIX, Runner, StackError

MIN_CERT_DAYS = 7
HTTPS_PORT = 443
MAX_REDIRECTS = 5
SECONDS_PER_DAY = 86400
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
CATALOG_PROBE_SCHEMA = "ducklake.testset_write_probe"
STORAGE_PROBE_FILE = "testset-write-probe.parquet"
REFUSED_PREFIX = "REFUSED "

# Like READ_SCRIPT, the script moves file descriptor 1 to stderr before any import.
# The catalog probe uses CREATE SCHEMA: it writes metadata only, so the reader role of Postgres must refuse it.
# The storage probe uses the extension directory of the image, as `create_connection` does, so it downloads nothing.
WRITE_PROBE_SCRIPT = f"""
import json, os, pathlib
out = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)
import duckdb
from srdp.io.ducklake import DuckLakeSettings, setup_ducklake
from srdp.io.storage import S3StorageSettings, get_storage_backend

CATALOG_REFUSALS = ("permission denied",)
STORAGE_REFUSALS = ("Permission denied", "Read-only file system", "HTTP 403")


def probe(action, refusals):
    try:
        action()
    except Exception as err:
        message = str(err)
        name = type(err).__name__
        if any(text in message for text in refusals):
            return "REFUSED " + name
        return "ERROR " + name + ": " + (message.splitlines() or [""])[0]
    return "WRITTEN"


def write_catalog():
    conn = setup_ducklake(DuckLakeSettings(read_only=False))
    conn.execute("CREATE SCHEMA {CATALOG_PROBE_SCHEMA}")
    conn.execute("DROP SCHEMA {CATALOG_PROBE_SCHEMA}")


def write_storage():
    settings = DuckLakeSettings(read_only=False)
    s3 = S3StorageSettings() if settings.storage_backend == "s3" else None
    backend = get_storage_backend(settings.storage_backend, settings.data_path, s3)
    config = {{}}
    if settings.extension_directory is not None:
        config = {{"extension_directory": settings.extension_directory, "autoinstall_known_extensions": False}}
    conn = duckdb.connect(config=config)
    backend.configure_duckdb(conn)
    target = backend.get_base_path().rstrip("/") + "/{STORAGE_PROBE_FILE}"
    conn.execute("COPY (SELECT 1 AS probe) TO '" + target + "'")
    # DuckDB cannot delete an object on S3, so the probe file stays there.
    if not target.startswith("s3://"):
        pathlib.Path(target).unlink()


try:
    result = {{
        "catalog": probe(write_catalog, CATALOG_REFUSALS),
        "storage": probe(write_storage, STORAGE_REFUSALS),
    }}
    out.write(json.dumps(result).encode() + b"\\n")
except Exception as err:
    out.write(b"ERROR " + type(err).__name__.encode())
finally:
    out.flush()
"""


class WriteProbe(BaseModel):
    """Outcome of a write attempt with the read-only role on the catalog and on the storage."""

    catalog: str
    storage: str

    @property
    def refused(self) -> bool:
        """Tell whether both writes were refused with a permission error."""
        return self.catalog.startswith(REFUSED_PREFIX) and self.storage.startswith(REFUSED_PREFIX)


def days_left(not_after: str, now: datetime) -> int:
    """Count the whole days until a certificate ends.

    Args:
        not_after: The `notAfter` value of `ssl.SSLSocket.getpeercert()`, such as `Mar  1 12:00:00 2027 GMT`.
        now: Current time, timezone-aware.

    Returns:
        Whole days, rounded down. Negative for an expired certificate.
    """
    seconds = ssl.cert_time_to_seconds(not_after)
    return int((seconds - now.timestamp()) // SECONDS_PER_DAY)


def peer_certificate(host: str, timeout_seconds: float) -> dict[str, object]:
    """Fetch the certificate of a host over IPv4 on port 443 and verify it.

    Args:
        host: Host name for the connection and for the certificate check.
        timeout_seconds: Time limit of the connection.

    Returns:
        The certificate as `ssl.SSLSocket.getpeercert()` returns it.

    Raises:
        ssl.SSLCertVerificationError: The certificate is not valid for the host.
    """
    address = socket.getaddrinfo(host, HTTPS_PORT, socket.AF_INET)[0][4]
    context = ssl.create_default_context()
    with (
        socket.create_connection(address, timeout=timeout_seconds) as sock,
        context.wrap_socket(sock, server_hostname=host) as tls,
    ):
        return tls.getpeercert() or {}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def redirect_hosts(client: httpx.Client, url: str) -> list[str]:
    """Follow the redirects of a URL and list the hosts in order.

    Args:
        client: HTTP client that follows no redirects.
        url: First URL.

    Returns:
        Lower-case hosts in order. A hop to the same host as the previous hop adds nothing.

    Raises:
        StackError: The chain has more than `MAX_REDIRECTS` redirects.
    """
    hosts = [_host(url)]
    current = url
    for hop in range(MAX_REDIRECTS + 1):
        response = client.get(current)
        location = response.headers.get("Location")
        if response.status_code not in REDIRECT_STATUSES or location is None:
            return hosts
        if hop == MAX_REDIRECTS:
            break
        current = urljoin(current, location)
        if _host(current) != hosts[-1]:
            hosts.append(_host(current))
    msg = f"more than {MAX_REDIRECTS} redirects, last URL {current}"
    raise StackError(msg)


def write_probe(runner: Runner) -> WriteProbe:
    """Try a write on the catalog and on the storage in the API container.

    Args:
        runner: Runner that calls `docker` or `kubectl`.

    Returns:
        The outcome of both attempts.

    Raises:
        StackError: The script crashed before it wrote its result.
    """
    argv = ["exec", "-i", API_CONTAINER, "python", "-c", WRITE_PROBE_SCRIPT]
    out = runner(argv, b"")
    if out.startswith(ERROR_PREFIX):
        msg = f"write probe failed: {out[len(ERROR_PREFIX) :].decode().strip()}"
        raise StackError(msg)
    return WriteProbe.model_validate_json(out)
