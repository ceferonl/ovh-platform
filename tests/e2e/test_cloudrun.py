"""Offline tests for the pure helpers of the cloud-run checks in `e2e/cloudrun.py`."""

from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
import pytest

from cloudrun import (
    CATALOG_PROBE_SCHEMA,
    MAX_REDIRECTS,
    STORAGE_PROBE_FILE,
    WRITE_PROBE_SCRIPT,
    WriteProbe,
    days_left,
    redirect_hosts,
    write_probe,
)
from stack import API_CONTAINER, Runner, StackError


def _reply(out: bytes) -> Runner:
    def run(_argv: Sequence[str], _stdin: bytes | None) -> bytes:
        return out

    return run


def _client(locations: dict[str, str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        location = locations.get(str(request.url))
        if location is None:
            return httpx.Response(200)
        return httpx.Response(302, headers={"Location": location})

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_days_left_counts_whole_days() -> None:
    """A certificate that ends in 6.5 days has 6 days left."""
    now = datetime(2027, 2, 22, 0, 0, tzinfo=UTC)
    assert days_left("Feb 28 12:00:00 2027 GMT", now) == 6


def test_write_probe_parses_refusal() -> None:
    """A refused write on both sides parses into WriteProbe."""
    out = b'{"catalog": "REFUSED PermissionException", "storage": "REFUSED IOException"}\n'
    probe = write_probe(_reply(out))
    assert probe == WriteProbe(catalog="REFUSED PermissionException", storage="REFUSED IOException")
    assert probe.refused


def test_write_probe_reports_written() -> None:
    """A write that succeeded comes back as WRITTEN."""
    out = b'{"catalog": "WRITTEN", "storage": "REFUSED IOException"}\n'
    probe = write_probe(_reply(out))
    assert probe.catalog == "WRITTEN"
    assert not probe.refused


def test_write_probe_reports_other_error() -> None:
    """An error that is no permission error does not count as refused."""
    out = b'{"catalog": "ERROR CatalogException: schema gold does not exist", "storage": "REFUSED IOException"}\n'
    assert not write_probe(_reply(out)).refused


def test_write_probe_runs_in_api_container() -> None:
    """The probe runs with docker exec -i in the API container and an empty stdin."""
    calls: list[tuple[Sequence[str], bytes | None]] = []

    def fake(argv: Sequence[str], stdin: bytes | None) -> bytes:
        calls.append((argv, stdin))
        return b'{"catalog": "WRITTEN", "storage": "WRITTEN"}'

    write_probe(fake)
    argv, stdin = calls[0]
    assert list(argv) == ["exec", "-i", API_CONTAINER, "python", "-c", WRITE_PROBE_SCRIPT]
    assert stdin == b""


def test_write_probe_crash_raises_stack_error() -> None:
    """A script that crashed before the JSON gives StackError."""
    with pytest.raises(StackError, match="ImportError"):
        write_probe(_reply(b"ERROR ImportError"))


def test_redirect_hosts_follows_location() -> None:
    """Two redirects give the hosts of both hops."""
    client = _client(
        {
            "https://dagster.x/": "https://dagster.x/oauth2/start",
            "https://dagster.x/oauth2/start": "https://AUTH.x/oauth/v2/authorize",
        }
    )
    assert redirect_hosts(client, "https://dagster.x/") == ["dagster.x", "auth.x"]


def test_redirect_hosts_relative_location() -> None:
    """A relative Location stays on the host of the previous hop."""
    client = _client(
        {
            "https://dagster.x/": "/oauth2/start",
            "https://dagster.x/oauth2/start": "https://auth.x/oauth/v2/authorize",
        }
    )
    assert redirect_hosts(client, "https://dagster.x/") == ["dagster.x", "auth.x"]


def test_redirect_hosts_stops_at_the_limit() -> None:
    """An endless redirect chain gives StackError with the last URL."""
    client = _client(
        {f"https://a.x/{i}": f"https://a.x/{i + 1}" for i in range(MAX_REDIRECTS + 2)}
        | {"https://a.x/": "https://a.x/1"}
    )
    with pytest.raises(StackError, match=f"https://a.x/{MAX_REDIRECTS}"):
        redirect_hosts(client, "https://a.x/")


def test_write_probe_script_is_valid_python() -> None:
    """The probe script compiles and names the probe objects."""
    compile(WRITE_PROBE_SCRIPT, "write_probe", "exec")
    assert CATALOG_PROBE_SCHEMA in WRITE_PROBE_SCRIPT
    assert STORAGE_PROBE_FILE in WRITE_PROBE_SCRIPT


def test_write_probe_script_cleans_up_local_file() -> None:
    """The script removes a local probe file and keeps an S3 object."""
    assert "pathlib.Path(target).unlink()" in WRITE_PROBE_SCRIPT
    assert 'startswith("s3://")' in WRITE_PROBE_SCRIPT
    assert 'conn.execute("SELECT 1")' not in WRITE_PROBE_SCRIPT


def test_write_probe_script_uses_baked_extensions() -> None:
    """The storage probe loads the image extensions and installs none."""
    assert "settings.extension_directory" in WRITE_PROBE_SCRIPT
    assert '"autoinstall_known_extensions": False' in WRITE_PROBE_SCRIPT


def test_write_probe_script_refuses_http_403() -> None:
    """Only an HTTP 403 of S3 counts as a storage refusal, not any 403 in a message."""
    assert '"HTTP 403"' in WRITE_PROBE_SCRIPT
    assert '"403"' not in WRITE_PROBE_SCRIPT
