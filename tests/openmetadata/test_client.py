# SPDX-License-Identifier: MPL-2.0
import json
import urllib.error
import urllib.request
from typing import Self

import pytest
from pydantic import ValidationError

from srdp.openmetadata.client import OpenMetadataError, OpenMetadataSettings, change_password, login

URL = "http://openmetadata.invalid:8585"


def test_disabled_without_variables():
    """Without OPENMETADATA_* the settings load and are off."""
    assert OpenMetadataSettings().enabled is False


def test_enabled_needs_password(monkeypatch):
    """With OPENMETADATA_ENABLED=true an empty password fails and names the variable."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_URL", URL)
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "")
    with pytest.raises(ValidationError, match="OPENMETADATA_ADMIN_PASSWORD"):
        OpenMetadataSettings()


def test_enabled_needs_url(monkeypatch):
    """With OPENMETADATA_ENABLED=true a missing URL fails and names the variable."""
    monkeypatch.setenv("OPENMETADATA_ENABLED", "true")
    monkeypatch.setenv("OPENMETADATA_ADMIN_PASSWORD", "synthetic")
    with pytest.raises(ValidationError, match="OPENMETADATA_URL"):
        OpenMetadataSettings()


class _Response:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._payload


def _capture(monkeypatch, payload: bytes = b"{}") -> list[urllib.request.Request]:
    sent: list[urllib.request.Request] = []

    def fake(request: urllib.request.Request, timeout: int) -> _Response:
        sent.append(request)
        return _Response(payload)

    monkeypatch.setattr("urllib.request.urlopen", fake)
    return sent


def test_login_sends_base64_password(monkeypatch):
    """OpenMetadata 2.1.2 decodes the login password from base64 (UserResource.loginUserWithPassword)."""
    sent = _capture(monkeypatch, b'{"accessToken": "tok"}')
    assert login(URL, "a@b.invalid", "secret") == "tok"
    assert json.loads(sent[0].data) == {"email": "a@b.invalid", "password": "c2VjcmV0"}


def test_change_password_sends_plain_fields(monkeypatch):
    """OpenMetadata 2.1.2 compares changePassword fields as plain text, so they are not base64."""
    sent = _capture(monkeypatch)
    change_password(URL, "tok", "old-pw", "new-pw")
    assert sent[0].get_method() == "PUT"
    assert sent[0].get_header("Authorization") == "Bearer tok"
    assert json.loads(sent[0].data) == {
        "username": "admin",
        "oldPassword": "old-pw",
        "newPassword": "new-pw",
        "confirmPassword": "new-pw",
        "requestType": "SELF",
    }


def test_change_password_accepts_plain_text(monkeypatch):
    """OpenMetadata answers changePassword with a plain text body, which is not JSON."""
    _capture(monkeypatch, b"Password Updated Successfully")
    change_password(URL, "tok", "old-pw", "new-pw")


def test_http_error_names_method_and_path(monkeypatch):
    """An HTTP error becomes OpenMetadataError with status, method and path."""

    def fail(request: urllib.request.Request, timeout: int) -> None:
        raise urllib.error.HTTPError(request.full_url, 400, "Bad", None, None)  # ty: ignore[invalid-argument-type]

    monkeypatch.setattr("urllib.request.urlopen", fail)
    with pytest.raises(OpenMetadataError, match="HTTP 400 from POST /api/v1/users/login") as info:
        login(URL, "a@b.invalid", "x")
    assert info.value.status == 400
