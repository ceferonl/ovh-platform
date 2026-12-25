"""Offline tests for the viewer user in `e2e/record_viewer.py`."""

import json
import logging
import os
import re
import shutil
import ssl
import string
import subprocess
import sys
from collections.abc import Callable, Generator
from pathlib import Path
from unittest.mock import create_autospec

import httpx
import pytest
from pydantic import SecretStr
from record_viewer import (
    PASSWORD_SYMBOLS,
    VIEWER_FILE,
    VIEWER_USERNAME,
    ViewerAnswerError,
    ViewerApiError,
    ensure_viewer,
    generate_password,
    main,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
AUTH_URL = "https://auth.example.test"
ADMIN_PAT = SecretStr("pat-" + "x" * 12)
USER_ID = "u1"


class FakeZitadel:
    """Record the calls and answer like the Zitadel user API v2."""

    def __init__(
        self,
        *,
        existing: bool = False,
        create_status: int = 200,
        create_answer: bool = True,
        old_login: str | None = None,
        delete_status: int = 200,
    ) -> None:
        """Set the users, and the status and the shape of the answers to the create and delete calls."""
        self.existing = existing
        self.old_login = old_login
        self.delete_status = delete_status
        self.create_status = create_status
        self.create_answer = create_answer
        self.calls: list[tuple[str, str, dict]] = []
        self.headers: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer one request and record it."""
        body = json.loads(request.content or b"{}")
        self.calls.append((request.method, request.url.path, body))
        self.headers.append(request.headers.get("Authorization", ""))
        if request.method == "DELETE":
            return httpx.Response(self.delete_status, json={})
        if request.url.path == "/v2/users":
            return self._search(body["queries"][0]["userNameQuery"]["userName"])
        if request.url.path == "/v2/users/human":
            if self.create_status != httpx.codes.OK:
                return httpx.Response(self.create_status, json={"message": body["password"]["password"]})
            if not self.create_answer:
                return httpx.Response(200, json={"message": body["password"]["password"]})
            return httpx.Response(200, json={"userId": USER_ID})
        return httpx.Response(200, json={})

    def _search(self, name: str) -> httpx.Response:
        """Answer a search on a user name."""
        if name == self.old_login:
            return httpx.Response(200, json={"result": [{"userId": "old1"}]})
        found = self.existing and name == VIEWER_USERNAME
        return httpx.Response(200, json={"result": [{"userId": USER_ID}] if found else []})

    @property
    def paths(self) -> list[str]:
        """Return the called paths in order."""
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
    """With a user and a complete file with mode 600, it changes nothing."""
    secrets_file = tmp_path / VIEWER_FILE
    secrets_file.write_text(f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD=kept-value\n")
    secrets_file.chmod(0o600)
    fake = FakeZitadel(existing=True)
    run(fake, secrets_file)
    assert fake.paths == ["/v2/users"]
    assert secrets_file.read_text() == f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD=kept-value\n"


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


def test_answer_without_user_id_raises(tmp_path: Path) -> None:
    """A create answer without userId raises, and neither the error nor its cause holds a secret."""
    fake = FakeZitadel(create_answer=False)
    secrets_file = tmp_path / VIEWER_FILE
    with pytest.raises(ViewerAnswerError, match="/v2/users/human") as excinfo:
        run(fake, secrets_file)
    password = fake.body("/v2/users/human")["password"]["password"]
    for text in (str(excinfo.value), str(excinfo.value.__cause__)):
        assert password not in text
        assert ADMIN_PAT.get_secret_value() not in text
    assert fake.paths == ["/v2/users", "/v2/users/human"]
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


def test_file_with_wrong_mode_is_rewritten(tmp_path: Path) -> None:
    """A complete file with mode 644 counts as missing, so a rerun sets a new password and mode 600."""
    secrets_file = tmp_path / VIEWER_FILE
    secrets_file.write_text(f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD=kept-value\n")
    secrets_file.chmod(0o644)
    fake = FakeZitadel(existing=True)
    run(fake, secrets_file)
    password = fake.body(f"/v2/users/{USER_ID}/password")["newPassword"]["password"]
    assert fake.paths[-1] == f"/v2/users/{USER_ID}/mfa_init_skipped"
    assert secrets_file.read_text() == f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\nVIEWER_PASSWORD={password}\n"
    assert secrets_file.stat().st_mode & 0o777 == 0o600


def _old_file(path: Path, login: str) -> Path:
    """Write a complete viewer file with mode 600 for a login."""
    path.write_text(f"VIEWER_LOGIN_NAME={login}\nVIEWER_PASSWORD=kept-value\n")
    path.chmod(0o600)
    return path


def test_renamed_viewer_replaces_old_one(tmp_path: Path) -> None:
    """An upgrade creates the new user, deletes the old one and rewrites the file."""
    secrets_file = _old_file(tmp_path / VIEWER_FILE, "old-demo-viewer")
    fake = FakeZitadel(old_login="old-demo-viewer")
    run(fake, secrets_file)
    assert ("DELETE", "/v2/users/old1") in [(method, path) for method, path, _ in fake.calls]
    assert f"VIEWER_LOGIN_NAME={VIEWER_USERNAME}\n" in secrets_file.read_text()


def test_file_of_another_login_is_rewritten(tmp_path: Path) -> None:
    """An existing viewer next to a file with the old login gets a new password."""
    secrets_file = _old_file(tmp_path / VIEWER_FILE, "old-demo-viewer")
    fake = FakeZitadel(existing=True)
    run(fake, secrets_file)
    assert f"/v2/users/{USER_ID}/password" in fake.paths
    assert "kept-value" not in secrets_file.read_text()
    assert not [method for method, _, _ in fake.calls if method == "DELETE"]


def test_foreign_login_is_never_deleted(tmp_path: Path) -> None:
    """A file with an admin login never leads to a DELETE."""
    secrets_file = _old_file(tmp_path / VIEWER_FILE, "zitadel-admin")
    fake = FakeZitadel(old_login="zitadel-admin")
    run(fake, secrets_file)
    assert not [method for method, _, _ in fake.calls if method == "DELETE"]


def test_failed_delete_keeps_old_file(tmp_path: Path) -> None:
    """A refused DELETE raises and leaves the old login in the file for the next run."""
    secrets_file = _old_file(tmp_path / VIEWER_FILE, "old-demo-viewer")
    fake = FakeZitadel(old_login="old-demo-viewer", delete_status=403)
    with pytest.raises(ViewerApiError, match=r"Zitadel DELETE /v2/users/old1: HTTP 403$"):
        run(fake, secrets_file)
    assert secrets_file.read_text() == "VIEWER_LOGIN_NAME=old-demo-viewer\nVIEWER_PASSWORD=kept-value\n"


@pytest.mark.parametrize(
    ("setting", "folder"), [(None, ".config/platform"), ("~/.config/platform/ovhcloud", ".config/platform/ovhcloud")]
)
def test_secrets_folder_is_a_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, setting: str | None, folder: str
) -> None:
    """The login file goes to the folder of `SRDP_SECRETS_DIR`, or else to the folder of the Beelink."""
    token_file = tmp_path / "admin.pat"
    token_file.write_text("synthetic")
    ensure = create_autospec(ensure_viewer)
    monkeypatch.setattr("record_viewer.ensure_viewer", ensure)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SRDP_DOMAIN", "example.test")
    monkeypatch.setenv("SRDP_ADMIN_PAT_PATH", str(token_file))
    monkeypatch.delenv("SRDP_SECRETS_DIR", raising=False)
    if setting:
        monkeypatch.setenv("SRDP_SECRETS_DIR", setting)

    main()

    assert ensure.call_args.args[1] == AUTH_URL
    assert ensure.call_args.args[3] == tmp_path / folder / VIEWER_FILE


DOMAIN = "10.0.0.1.nip.io"


@pytest.fixture
def run_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> Generator[Callable[[Callable[[httpx.Request], httpx.Response]], tuple[int, str]]]:
    """Run `main` on a fake Zitadel with fresh log settings, and give its exit code and everything it prints."""
    token_file = tmp_path / "admin.pat"
    token_file.write_text("synthetic")
    monkeypatch.setenv("SRDP_DOMAIN", DOMAIN)
    monkeypatch.setenv("SRDP_ADMIN_PAT_PATH", str(token_file))
    monkeypatch.setenv("SRDP_SECRETS_DIR", str(tmp_path))
    loggers = [logging.getLogger(name) for name in (None, "httpx", "httpcore")]
    levels = [log.level for log in loggers]
    client = httpx.Client

    def run_once(answer: Callable[[httpx.Request], httpx.Response]) -> tuple[int, str]:
        monkeypatch.setattr(loggers[0], "handlers", [])
        for log in loggers:
            log.setLevel(logging.NOTSET)
        monkeypatch.setattr("record_viewer.httpx.Client", lambda: client(transport=httpx.MockTransport(answer)))
        code = main()
        printed = capsys.readouterr()
        return code, printed.out + printed.err

    yield run_once
    for log, level in zip(loggers, levels, strict=True):
        log.setLevel(level)


def test_output_holds_no_domain(run_main: Callable[..., tuple[int, str]]) -> None:
    """The domain can hold an IP address, so a run on a cluster prints only the name of the viewer."""
    assert run_main(FakeZitadel()) == (0, "The viewer demo-viewer is ready.\n")


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.InvalidURL])
def test_failed_call_hides_the_domain(run_main: Callable[..., tuple[int, str]], error: type[Exception]) -> None:
    """An error that quotes the host, such as a wrong certificate, gives exit code 1 and only its types."""

    def refuse(request: httpx.Request) -> httpx.Response:
        text = f"certificate is not valid for '{request.url.host}'"
        raise error(text) from ssl.SSLCertVerificationError(text)

    assert run_main(refuse) == (1, f"Zitadel cannot be reached: {error.__name__}, SSLCertVerificationError\n")


@pytest.mark.skipif(JUST is None, reason="just is not installed")
def test_recipe_env_imports_viewer() -> None:
    """With the PYTHONPATH of the demo-record-viewer recipe and e2e first on sys.path, record_viewer imports."""
    assert JUST is not None
    # Fixed argv, no shell: the recipe name comes from this test module.
    dry_run = subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(REPO_ROOT / "Justfile"), "--dry-run", "demo-record-viewer"],
        capture_output=True,
        text=True,
        check=True,
        cwd=REPO_ROOT,
    )
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    match = re.search(r"\bPYTHONPATH=(\S+)", dry_run.stderr)
    if match:
        env["PYTHONPATH"] = match[1]
    # Fixed argv, no shell: `python e2e/record_viewer.py` puts e2e first on sys.path, as this does.
    imported = subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, 'e2e'); import record_viewer"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        env=env,
    )
    assert imported.returncode == 0, imported.stderr
