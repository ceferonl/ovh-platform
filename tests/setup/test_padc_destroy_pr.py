"""Tests for the destroy-PR module of a pad C environment."""

import base64
import io
import json
import traceback
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from srdp.setup.padc_destroy_pr import (
    DestroyInProgressError,
    GitHub,
    app_jwt,
    ensure_no_destroy_branch,
    installation_token,
    open_destroy_pr,
    parse_repo,
    read_app_ids,
)

API = "https://api.github.com"
REPO = "example/demo"
NOW = datetime(2026, 12, 24, 10, 30, tzinfo=UTC)
SECRET_TOKEN = "ghs_secret_token_value"  # noqa: S105  # synthetic value


class FakeResponse:
    """A urlopen result that works as a context manager."""

    def __init__(self, payload: object) -> None:
        """Keep the JSON payload."""
        self._payload = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        """Enter the context."""
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """Leave the context."""
        return

    def read(self) -> bytes:
        """Return the payload."""
        return self._payload


class FakeGitHubApi:
    """A ``urlopen`` that answers per (method, path) and keeps every request."""

    def __init__(self, answers: dict[tuple[str, str], object]) -> None:
        """Keep the answers per (method, path)."""
        self._answers = answers
        self.calls: list[tuple[str, str, dict[str, object] | None, dict[str, str]]] = []

    def __call__(self, request: urllib.request.Request, timeout: int) -> FakeResponse:
        """Record the request and return its answer, or raise its status."""
        assert timeout > 0
        path = request.full_url.removeprefix(API)
        body = json.loads(bytes(request.data)) if isinstance(request.data, bytes) else None
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append((request.get_method(), path, body, headers))
        answer = self._answers[(request.get_method(), path)]
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "error", {}, io.BytesIO(b"{}"))  # ty: ignore[invalid-argument-type]
        return FakeResponse(answer)


def make_github(answers: dict[tuple[str, str], object]) -> tuple[GitHub, FakeGitHubApi]:
    api = FakeGitHubApi(answers)
    return GitHub(REPO, SECRET_TOKEN, api), api  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize(
    "url",
    ["https://github.com/example/demo.git", "https://github.com/example/demo", "git@github.com:example/demo.git"],
)
def test_parse_repo(url: str) -> None:
    """Every origin form gives owner/name."""
    assert parse_repo(url) == "example/demo"


def test_parse_repo_rejects_other_host() -> None:
    """An origin outside github.com raises ValueError."""
    with pytest.raises(ValueError, match=r"gitlab\.com"):
        parse_repo("https://gitlab.com/example/demo.git")


def test_parse_repo_hides_userinfo_token() -> None:
    """An origin with a token in the URL raises without the token in the message."""
    with pytest.raises(ValueError, match=r"gitlab\.com") as caught:
        parse_repo("https://user:tok-secret@gitlab.com/example/demo.git")
    assert "tok-secret" not in str(caught.value)


def test_read_app_ids(tmp_path: Path) -> None:
    """The two keys of the .ids file give the App and installation id."""
    path = tmp_path / "app.ids"
    path.write_text("GITHUB_APP_ID_PLATFORM_DEPLOY_AGENT=123\nGITHUB_APP_INSTALLATION_ID_PLATFORM_DEPLOY_AGENT=456\n")
    ids = read_app_ids(path)
    assert (ids.app_id, ids.installation_id) == ("123", "456")


def test_app_jwt_claims() -> None:
    """The JWT is RS256 with iss, iat 60 s back and exp 540 s ahead."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    token = app_jwt("123", pem, 1_000_000)
    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    claims = jwt.decode(
        token, key.public_key(), algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False}
    )
    assert claims == {"iss": "123", "iat": 1_000_000 - 60, "exp": 1_000_000 + 540}


def test_installation_token_request() -> None:
    """The token request is a POST with the JWT as bearer and gives the token."""
    path = "/app/installations/456/access_tokens"
    api = FakeGitHubApi({("POST", path): {"token": "tok"}})
    assert installation_token("the-jwt", "456", api) == "tok"  # ty: ignore[invalid-argument-type]
    _, _, _, headers = api.calls[0]
    assert headers["authorization"] == "Bearer the-jwt"


def test_check_free_branch() -> None:
    """A 404 on the branch passes."""
    github, _ = make_github({("GET", f"/repos/{REPO}/git/ref/heads/padc-destroy-dev"): 404})
    ensure_no_destroy_branch(github, "dev")


def test_check_names_open_pr() -> None:
    """An existing branch with an open PR stops and names its URL."""
    github, _ = make_github(
        {
            ("GET", f"/repos/{REPO}/git/ref/heads/padc-destroy-dev"): {"object": {"sha": "abc"}},
            ("GET", f"/repos/{REPO}/pulls?head=example:padc-destroy-dev&state=open"): [
                {"html_url": "https://github.com/example/demo/pull/9"}
            ],
        }
    )
    with pytest.raises(DestroyInProgressError, match=r"pull/9"):
        ensure_no_destroy_branch(github, "dev")


def test_check_branch_without_pr() -> None:
    """An existing branch without PR stops and says to delete the branch."""
    github, _ = make_github(
        {
            ("GET", f"/repos/{REPO}/git/ref/heads/padc-destroy-dev"): {"object": {"sha": "abc"}},
            ("GET", f"/repos/{REPO}/pulls?head=example:padc-destroy-dev&state=open"): [],
        }
    )
    with pytest.raises(DestroyInProgressError, match="delete the branch padc-destroy-dev"):
        ensure_no_destroy_branch(github, "dev")


def test_check_other_error_passes_through() -> None:
    """A status other than 404 is not read as a free branch."""
    github, _ = make_github({("GET", f"/repos/{REPO}/git/ref/heads/padc-destroy-dev"): 500})
    with pytest.raises(urllib.error.HTTPError):
        ensure_no_destroy_branch(github, "dev")


def open_answers() -> dict[tuple[str, str], object]:
    return {
        ("GET", f"/repos/{REPO}/git/ref/heads/main"): {"object": {"sha": "mainsha"}},
        ("POST", f"/repos/{REPO}/git/refs"): {},
        ("PUT", f"/repos/{REPO}/contents/deploy/opentofu/ovhcloud/lakehouse/envs/dev/DESTROY"): {
            "content": {"sha": "filesha"}
        },
        ("POST", f"/repos/{REPO}/pulls"): {"html_url": "https://github.com/example/demo/pull/10"},
    }


def test_open_pr_requests_in_order() -> None:
    """Open reads main, makes the branch, adds DESTROY and opens the PR."""
    github, api = make_github(open_answers())
    url = open_destroy_pr(github, "dev", NOW)
    assert url == "https://github.com/example/demo/pull/10"
    assert [(method, path) for method, path, _, _ in api.calls] == list(open_answers())
    bodies = [body for _, _, body, _ in api.calls]
    assert bodies[1] == {"ref": "refs/heads/padc-destroy-dev", "sha": "mainsha"}
    put = bodies[2]
    assert put is not None
    assert put["message"] == "Destroy van dev via Atlantis (#337)"
    assert put["branch"] == "padc-destroy-dev"
    assert base64.b64decode(str(put["content"])).decode() == (
        "Destroy van dev via Atlantis, geopend door just padc-down dev op 2026-12-24T10:30Z (#337).\n"
    )
    pull = bodies[3]
    assert pull is not None
    assert pull["title"] == "Destroy van pad-C-omgeving dev"
    assert (pull["head"], pull["base"]) == ("padc-destroy-dev", "main")


def test_open_pr_body_names_apply_command() -> None:
    """The body has atlantis apply -d for dev and atlantis-prod apply -d for prod."""
    answers = open_answers()
    github, api = make_github(answers)
    open_destroy_pr(github, "dev", NOW)
    dev_body = str((api.calls[3][2] or {})["body"])
    assert "atlantis apply -d deploy/opentofu/ovhcloud/lakehouse/envs/dev" in dev_body
    assert "atlantis plan -d deploy/opentofu/ovhcloud/lakehouse/envs/dev" in dev_body
    assert "-p " not in dev_body

    prod_answers = {(m, p.replace("/dev/", "/prod/")): a for (m, p), a in answers.items()}
    github, api = make_github(prod_answers)
    open_destroy_pr(github, "prod", NOW)
    prod_body = str((api.calls[3][2] or {})["body"])
    assert "atlantis-prod apply -d deploy/opentofu/ovhcloud/lakehouse/envs/prod" in prod_body
    assert "atlantis-prod plan -d deploy/opentofu/ovhcloud/lakehouse/envs/prod" in prod_body


def test_token_not_in_error() -> None:
    """The token is only in the authorization header, also on a failed request."""
    github, api = make_github({("GET", f"/repos/{REPO}/git/ref/heads/main"): 403})
    with pytest.raises(urllib.error.HTTPError) as caught:
        open_destroy_pr(github, "dev", NOW)
    assert api.calls
    for _, path, body, headers in api.calls:
        assert SECRET_TOKEN not in path
        assert SECRET_TOKEN not in json.dumps(body)
        assert headers["authorization"] == f"Bearer {SECRET_TOKEN}"
        assert all(SECRET_TOKEN not in value for key, value in headers.items() if key != "authorization")
    trace = "".join(traceback.format_exception(caught.value))
    assert SECRET_TOKEN not in trace


@pytest.mark.parametrize(
    ("answer", "field"),
    [({}, "object.sha"), ({"object": {}}, "object.sha"), ({"object": {"sha": 5}}, "object.sha")],
)
def test_wrong_response_names_field(answer: object, field: str) -> None:
    """A response of the wrong shape raises ValueError that names the field."""
    github, _ = make_github({("GET", f"/repos/{REPO}/git/ref/heads/main"): answer})
    with pytest.raises(ValueError, match=field.replace(".", r"\.")):
        open_destroy_pr(github, "dev", NOW)
