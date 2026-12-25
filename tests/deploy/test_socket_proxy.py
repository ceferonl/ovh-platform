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


def config_lines(prefix: str) -> list[str]:
    """Return the stripped lines of the proxy config that start with the prefix, in order."""
    return [line.strip() for line in PROXY_CONFIG.read_text().splitlines() if line.strip().startswith(prefix)]


def test_proxy_allows_get_only() -> None:
    """The allowed_method ACL is one line that matches the GET method only."""
    assert config_lines("acl allowed_method ") == ["acl allowed_method method GET"]


def test_proxy_request_rules() -> None:
    """Only refusals reach the log, other requests get 403 and no request keeps an Upgrade header."""
    assert config_lines("http-request ") == [
        "http-request set-log-level silent if allowed_method allowed_path",
        "http-request set-log-level silent if ping",
        "http-request deny deny_status 403 unless allowed_method allowed_path",
        "http-request del-header Upgrade",
    ]


def test_proxy_keeps_log_streams_open() -> None:
    """The client and server timeouts are one hour, so log streams stay open."""
    config = PROXY_CONFIG.read_text()
    assert re.search(r"timeout client\s+1h\n", config)
    assert re.search(r"timeout server\s+1h\n", config)
