"""Tests for listing Secret Manager paths and versions without data."""

import json
import urllib.error

import pytest
from tests.setup.test_okms_secrets import (
    ENDPOINT,
    OKMS_ID,
    TOKEN,
    FakeUrlopen,
    client,
    fake_urlopen,  # noqa: F401  # pytest fixture
    secret_url,
)

from srdp.setup import okms_paths
from srdp.setup.local_secrets import load_secrets
from srdp.setup.okms_paths import expected_paths, inventory

PATH = "srdp/srdp-zitadel"


class FakeVersions:
    """A version store in memory."""

    def __init__(self, versions: dict[str, int]) -> None:
        """Store the versions per path."""
        self._versions = versions

    def current_version(self, path: str) -> int | None:
        """Return the version of a path, or None when it is absent."""
        return self._versions.get(path)


def test_current_version_reads_metadata(fake_urlopen: FakeUrlopen) -> None:  # noqa: F811
    """GET without includeData returns metadata.currentVersion."""
    fake_urlopen.routes[secret_url(PATH)] = (200, json.dumps({"metadata": {"currentVersion": 3}}).encode())
    assert client(fake_urlopen).current_version(PATH) == 3
    (request,) = fake_urlopen.requests
    assert "includeData" not in request.full_url


def test_current_version_none_on_404(fake_urlopen: FakeUrlopen) -> None:  # noqa: F811
    """A 404 means the path does not exist."""
    fake_urlopen.routes[secret_url(PATH)] = (404, b"{}")
    assert client(fake_urlopen).current_version(PATH) is None


def test_current_version_raises_on_403(fake_urlopen: FakeUrlopen) -> None:  # noqa: F811
    """A 403 is no absent path."""
    fake_urlopen.routes[secret_url(PATH)] = (403, b"{}")
    with pytest.raises(urllib.error.HTTPError):
        client(fake_urlopen).current_version(PATH)


@pytest.mark.parametrize("body", [{"metadata": {}}, {"metadata": {"currentVersion": "3"}}, {}, []])
def test_current_version_rejects_bad_shape(fake_urlopen: FakeUrlopen, body: object) -> None:  # noqa: F811
    """A missing or non-int version raises ValueError with the path."""
    fake_urlopen.routes[secret_url(PATH)] = (200, json.dumps(body).encode())
    with pytest.raises(ValueError, match=PATH):
        client(fake_urlopen).current_version(PATH)


def test_current_version_ignores_data(fake_urlopen: FakeUrlopen) -> None:  # noqa: F811
    """Data in the response never reaches the result."""
    body = {"metadata": {"currentVersion": 2}, "version": {"data": {"masterkey": "leak-marker"}}}
    fake_urlopen.routes[secret_url(PATH)] = (200, json.dumps(body).encode())
    assert client(fake_urlopen).current_version(PATH) == 2


def test_expected_paths_cover_all_owners() -> None:
    """Platform, DNS, Entra, OpenTofu, mesh key and integration address are all listed once."""
    paths = expected_paths(load_secrets())
    assert {
        "srdp/srdp-zitadel",
        "srdp/srdp-external-dns",
        "srdp/srdp-entra",
        "srdp/srdp-postgres",
        "srdp/postgres-ca",
        "srdp/srdp-chart-values",
        "mesh/routes",
        "mesh/router-auth-key",
        "integration/api-address",
    } <= set(paths)
    assert list(paths) == sorted(set(paths))
    assert "srdp/srdp-garage" not in paths


def test_inventory_marks_absent_paths() -> None:
    """A path without a version prints absent, others print their version."""
    store = FakeVersions({"srdp/a": 2})
    assert inventory(store, ("srdp/a", "mesh/routes")) == ["srdp/a\t2", "mesh/routes\tabsent"]


def test_main_prints_only_paths_and_versions(
    fake_urlopen: FakeUrlopen,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Main writes one line per path and no data."""
    paths = expected_paths(load_secrets())
    body = {"metadata": {"currentVersion": 4}, "version": {"data": {"k": "leak-marker"}}}
    for path in paths:
        fake_urlopen.routes[secret_url(path)] = (200, json.dumps(body).encode())
    monkeypatch.setenv("OVH_CLIENT_ID", "cid")
    monkeypatch.setenv("OVH_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("OKMS_REST_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("OKMS_ID", OKMS_ID)
    monkeypatch.setattr(okms_paths, "fetch_token", lambda *_: TOKEN)
    monkeypatch.setattr(okms_paths, "OkmsClient", lambda *_: client(fake_urlopen))
    okms_paths.main([])
    out = capsys.readouterr().out
    assert out.splitlines() == [f"{path}\t4" for path in paths]
    assert "leak-marker" not in out
