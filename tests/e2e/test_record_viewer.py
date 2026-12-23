"""Offline tests for the viewer user in `e2e/record_viewer.py`."""

import json
import logging
import string
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from record_viewer import (
    PASSWORD_SYMBOLS,
    VIEWER_FILE,
    VIEWER_USERNAME,
    ViewerApiError,
    ensure_viewer,
    generate_password,
)

AUTH_URL = "https://auth.example.test"
ADMIN_PAT = SecretStr("pat-" + "x" * 12)
USER_ID = "u1"


class FakeZitadel:
    """Record the calls and answer like the Zitadel user API v2."""

    def __init__(self, *, existing: bool = False, create_status: int = 200) -> None:
        """Set the user state and the status of the create call."""
        self.existing = existing
        self.create_status = create_status
        self.calls: list[tuple[str, str, dict]] = []
        self.headers: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request and record it."""
        body = json.loads(request.content or b"{}")
        self.calls.append((request.method, request.url.path, body))
        self.headers.append(request.headers.get("Authorization", ""))
        if request.url.path == "/v2/users":
            return httpx.Response(200, json={"result": [{"userId": USER_ID}] if self.existing else []})
        if request.url.path == "/v2/users/human":
            if self.create_status != httpx.codes.OK:
                return httpx.Response(self.create_status, json={"message": body["password"]["password"]})
            return httpx.Response(200, json={"userId": USER_ID})
        return httpx.Response(200, json={})

    @property
    def paths(self) -> list[str]:
        """Return the posted paths in order."""
        return [path for _, path, _ in self.calls]

    def body(self, path: str) -> dict:
        """Return the body posted to a path."""
        return next(body for _, p, body in self.calls if p == path)


def run(fake: FakeZitadel, secrets_file: Path) -> None:
    """Call `ensure_viewer` against the fake."""
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        ensure_viewer(client, AUTH_URL, ADMIN_PAT, secrets_file)


def test_creates_missing_viewer(tmp_path: Path) -> None:
    """Without a user, it posts /v2/users/human and writes the file with mode 600."""
    fake = FakeZitadel()
    secrets_file = tmp_path / VIEWER_FILE
    run(fake, secrets_file)
    body = fake.body("/v2/users/human")
    assert secrets_file.stat().st_mode & 0o777 == 0o600
    assert body["username"] == VIEWER_USERNAME
    assert body["password"]["changeRequired"] is False
    assert body["email"] == {"email": f"{VIEWER_USERNAME}@example.test", "isVerified": True}
    assert body["profile"]["givenName"]
    assert body["profile"]["familyName"]
    assert fake.paths == ["/v2/users", "/v2/users/human", f"/v2/users/{USER_ID}/mfa_init_skipped"]
    assert all(header == "Bearer " + ADMIN_PAT.get_secret_value() for header in fake.headers)
    assert secrets_file.read_text() == (
        f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD={body['password']['password']}\n"
    )


def test_searches_user_by_exact_name(tmp_path: Path) -> None:
    """The search posts a userNameQuery with an equals method."""
    fake = FakeZitadel()
    run(fake, tmp_path / VIEWER_FILE)
    query = fake.body("/v2/users")["queries"][0]["userNameQuery"]
    assert query == {"userName": VIEWER_USERNAME, "method": "TEXT_QUERY_METHOD_EQUALS"}


def test_password_alphabet_needs_no_quoting() -> None:
    """The generated password uses only letters, digits and the symbols -_.!@%."""
    assert set(PASSWORD_SYMBOLS) == set("-_.!@%")
    for _ in range(50):
        password = generate_password()
        assert len(password) == 24  # length from the brief
        assert set(password) <= set(string.ascii_letters + string.digits + "-_.!@%")
        assert set(password) & set(string.ascii_uppercase)
        assert set(password) & set(string.ascii_lowercase)
        assert set(password) & set(string.digits)
        assert set(password) & set(PASSWORD_SYMBOLS)


def test_existing_viewer_with_file_is_kept(tmp_path: Path) -> None:
    """With a user and a file, it changes nothing."""
    secrets_file = tmp_path / VIEWER_FILE
    secrets_file.write_text("VIEWER_LOGIN_NAME=keep\nVIEWER_PASSWORD=kept-value\n")
    fake = FakeZitadel(existing=True)
    run(fake, secrets_file)
    assert fake.paths == ["/v2/users"]
    assert secrets_file.read_text() == "VIEWER_LOGIN_NAME=keep\nVIEWER_PASSWORD=kept-value\n"


def test_existing_viewer_without_file_resets(tmp_path: Path) -> None:
    """With a user but no file, it sets a new password, skips the MFA init and writes the file."""
    fake = FakeZitadel(existing=True)
    secrets_file = tmp_path / VIEWER_FILE
    run(fake, secrets_file)
    password = fake.body(f"/v2/users/{USER_ID}/password")["newPassword"]
    assert password["changeRequired"] is False
    assert fake.paths == ["/v2/users", f"/v2/users/{USER_ID}/password", f"/v2/users/{USER_ID}/mfa_init_skipped"]
    assert f"VIEWER_PASSWORD={password['password']}\n" in secrets_file.read_text()
    assert secrets_file.stat().st_mode & 0o777 == 0o600


def test_api_error_hides_password(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A 400 on create raises with the status, and no log or message holds the password."""
    fake = FakeZitadel(create_status=400)
    secrets_file = tmp_path / VIEWER_FILE
    with caplog.at_level(logging.DEBUG), pytest.raises(ViewerApiError, match="400") as excinfo:
        run(fake, secrets_file)
    password = fake.body("/v2/users/human")["password"]["password"]
    assert password not in str(excinfo.value)
    assert password not in caplog.text
    assert ADMIN_PAT.get_secret_value() not in str(excinfo.value)
    assert not secrets_file.exists()


@pytest.mark.parametrize(
    "content",
    ["VIEWER_LOGIN_NAME=x\n", "VIEWER_PASSWORD=y\n", "VIEWER_LOGIN_NAME=x\nVIEWER_PASSWORD=\n", ""],
)
def test_file_without_valid_keys_is_rewritten(tmp_path: Path, content: str) -> None:
    """A file that lacks a key or holds an empty value counts as missing, and the mode ends at 600."""
    secrets_file = tmp_path / VIEWER_FILE
    secrets_file.write_text(content)
    secrets_file.chmod(0o644)
    fake = FakeZitadel(existing=True)
    run(fake, secrets_file)
    password = fake.body(f"/v2/users/{USER_ID}/password")["newPassword"]["password"]
    assert fake.paths[-1] == f"/v2/users/{USER_ID}/mfa_init_skipped"
    assert secrets_file.read_text() == f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD={password}\n"
    assert secrets_file.stat().st_mode & 0o777 == 0o600
