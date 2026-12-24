# SPDX-License-Identifier: MPL-2.0
"""Check the HAProxy config that filters the container API for Grafana Alloy."""

import re

import pytest
from tests.deploy.test_compose_login import REPO_ROOT

PROXY_CONFIG = REPO_ROOT / "config" / "haproxy" / "socket-proxy.cfg"
CONTAINER = "/v1.44/containers/" + "a" * 64


def allowed_path() -> re.Pattern[str]:
    """Return the regex of the allowed_path ACL in the proxy config."""
    match = re.search(r"^\s*acl allowed_path path_reg (\S+)$", PROXY_CONFIG.read_text(), re.MULTILINE)
    assert match is not None
    return re.compile(match.group(1))


@pytest.mark.parametrize(
    "path",
    ["/_ping", "/v1.44/networks", "/v1.44/containers/json", f"{CONTAINER}/json", f"{CONTAINER}/logs"],
)
def test_proxy_allows_alloy_paths(path: str) -> None:
    """Paths that Alloy requests match the allowed_path ACL."""
    assert allowed_path().search(path)


@pytest.mark.parametrize(
    "path",
    [
        "/secrets",
        "/volumes",
        "/version",
        "/containers/create",
        "/libpod/containers/json",
        "//volumes",
        f"{CONTAINER}/archive",
        f"{CONTAINER}/json/",
        "/containers/json/../../volumes",
        "/containers/%2e%2e/json",
        "/containers/../json",
    ],
)
def test_proxy_refuses_other_paths(path: str) -> None:
    """Paths that Alloy does not request do not match the allowed_path ACL."""
    assert not allowed_path().search(path)


def test_proxy_allows_get_only() -> None:
    """The proxy allows the GET method and denies every other request with 403."""
    config = PROXY_CONFIG.read_text()
    assert "acl allowed_method method GET\n" in config
    assert "METH_GET" not in config
    assert "http-request deny deny_status 403 unless allowed_method allowed_path\n" in config


def test_proxy_keeps_log_streams_open() -> None:
    """The client and server timeouts are one hour, so log streams stay open."""
    config = PROXY_CONFIG.read_text()
    assert re.search(r"timeout client\s+1h\n", config)
    assert re.search(r"timeout server\s+1h\n", config)


def test_proxy_logs_refusals_only() -> None:
    """Allowed requests and pings are silenced in the log, refusals are not."""
    config = PROXY_CONFIG.read_text()
    assert "http-request set-log-level silent if allowed_method allowed_path\n" in config
    assert "http-request set-log-level silent if ping\n" in config
