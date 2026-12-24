"""Shared fakes for the Secret Manager tests."""

import io
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from email.message import Message

import pytest

from srdp.setup.okms_secrets import OkmsClient

ENDPOINT = "https://eu-west-par.okms.example"
OKMS_ID = "okms-test-id"
TOKEN = "test-token"  # noqa: S105


class FakeResponse(io.BytesIO):
    """A response body that works as a context manager, as urlopen returns it."""


@dataclass
class FakeUrlopen:
    """Record each request and answer with the status and body set for its URL."""

    routes: dict[str, tuple[int, bytes]]
    requests: list[urllib.request.Request] = field(default_factory=list)

    def __call__(self, request: urllib.request.Request, **_: object) -> FakeResponse:
        """Answer a request from the routes."""
        self.requests.append(request)
        status, body = self.routes[request.full_url]
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "error", Message(), io.BytesIO(body))
        return FakeResponse(body)


@pytest.fixture
def fake_urlopen() -> FakeUrlopen:
    """An urlopen without network and without routes. A call to an unset route raises KeyError."""
    return FakeUrlopen({})


def secret_url(path: str, suffix: str = "") -> str:
    """Return the REST URL of a secret path."""
    return f"{ENDPOINT}/api/{OKMS_ID}/v2/secret/{path.replace('/', '%2F')}{suffix}"


def client(urlopen: FakeUrlopen) -> OkmsClient:
    """Return an OkmsClient that sends its requests to the fake."""
    return OkmsClient(ENDPOINT, OKMS_ID, TOKEN, urlopen)
