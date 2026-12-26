"""Tests of the server of the start page."""

import logging
import os
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Generator
from http.client import HTTPConnection, HTTPMessage
from http.server import ThreadingHTTPServer

import pytest

from srdp.hub.server import make_server

PAGE = "<h1>Gegevens — één pagina</h1>"


@pytest.fixture
def server() -> Generator[ThreadingHTTPServer]:
    """Serve the test page on a free port in a thread."""
    server = make_server(PAGE, 0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def port(server: ThreadingHTTPServer) -> int:
    """The port of the served test page."""
    return server.server_port


def fetch(port: int, method: str, path: str) -> tuple[int, HTTPMessage, bytes]:
    """Send one request with the path exactly as given."""
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def send_raw(port: int, request_line: bytes) -> bytes:
    """Send one request line over a plain socket and return every byte of the answer."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(request_line + b"\r\n\r\n")
        return b"".join(iter(lambda: connection.recv(4096), b""))


def test_root_returns_the_page(port: int) -> None:
    """GET on the root gives the page as UTF-8 HTML that is not cached."""
    status, headers, body = fetch(port, "GET", "/")

    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Cache-Control"] == "no-cache"
    assert body.decode("utf-8") == PAGE


def test_query_still_returns_the_page(port: int) -> None:
    """A query, such as the one of a login redirect, does not change the path."""
    status, _, body = fetch(port, "GET", "/?rd=x")

    assert status == 200
    assert body.decode("utf-8") == PAGE


def test_head_has_no_body(port: int) -> None:
    """HEAD gives the length of the page without the page."""
    # A raw socket, because HTTPConnection never reads the body of a HEAD response.
    head, _, body = send_raw(port, b"HEAD / HTTP/1.0").partition(b"\r\n\r\n")

    assert head.startswith(b"HTTP/1.0 200 ")
    assert b"\r\nContent-Length: 34\r\n" in head + b"\r\n"
    assert body == b""


@pytest.mark.parametrize("path", ["/assets/logo.png", "/../etc/passwd", "/index.html"])
def test_other_path_is_not_found(port: int, path: str) -> None:
    """No path other than the root gives a page or a file."""
    status, _, body = fetch(port, "GET", path)

    assert status == 404
    assert b"root:" not in body
    assert PAGE.encode() not in body


def test_malformed_target_is_not_found(port: int) -> None:
    """A target that is no valid URL gets an answer, not a dropped connection."""
    assert send_raw(port, b"GET http://[ HTTP/1.0").startswith(b"HTTP/1.0 404 ")


@pytest.mark.parametrize("path", ["/", "/missing"])
def test_server_header_hides_python(port: int, path: str) -> None:
    """The Server header names neither Python nor its version."""
    _, headers, _ = fetch(port, "GET", path)

    assert headers["Server"] == "hub"


@pytest.mark.parametrize(
    "request_line",
    [b"G\x1bET /a\x1bb HTTP/1.0", b"GET /a\x1b\rb HTTP/1.0"],
)
def test_log_escapes_control_characters(port: int, caplog: pytest.LogCaptureFixture, request_line: bytes) -> None:
    """ESC and CR of a request never reach the log raw."""
    caplog.set_level(logging.INFO, logger="srdp.hub.server")

    send_raw(port, request_line)

    assert caplog.messages
    assert not {"\x1b", "\r"} & set("".join(caplog.messages))


@pytest.mark.parametrize(
    ("request_line", "logged"),
    [
        (b"GET /?code=hidden HTTP/1.0", "GET / 200"),
        (b"GET /missing?code=hidden HTTP/1.0", "GET /missing 404"),
        (b"POST /?code=hidden HTTP/1.0", "POST / 501"),
        (b"GET /?code=hidden extra HTTP/1.0", "- - 400"),
    ],
)
def test_log_leaves_out_the_query(
    port: int, caplog: pytest.LogCaptureFixture, request_line: bytes, logged: str
) -> None:
    """The log names method, path and status, never a query, also for an error."""
    caplog.set_level(logging.INFO, logger="srdp.hub.server")

    send_raw(port, request_line)

    assert caplog.messages == [logged]


def test_idle_connection_is_closed(
    server: ThreadingHTTPServer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A client that sends nothing is disconnected after the time-out, without a traceback."""
    assert server.RequestHandlerClass.timeout == 10
    monkeypatch.setattr(server.RequestHandlerClass, "timeout", 0.2)

    with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as connection:
        answer = connection.recv(4096)

    assert answer == b""
    assert "Traceback" not in capsys.readouterr().err


def start_hub(env: dict[str, str]) -> subprocess.Popen[str]:
    """Start the hub as the image does, with only these HUB_* settings."""
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("HUB_")}
    return subprocess.Popen([sys.executable, "-m", "srdp.hub"], env=inherited | env, stderr=subprocess.PIPE, text=True)


def test_missing_domain_stops_the_process() -> None:
    """Without HUB_DOMAIN the process ends with a validation error."""
    process = start_hub({"HUB_LISTEN_PORT": "0"})
    try:
        _, errors = process.communicate(timeout=30)
    finally:
        process.kill()

    assert process.returncode == 1
    assert "ValidationError" in errors


def test_sigterm_ends_the_process_cleanly() -> None:
    """SIGTERM stops a serving hub with exit code 0."""
    process = start_hub({"HUB_DOMAIN": "example.test", "HUB_LISTEN_PORT": "0"})
    try:
        assert process.stderr is not None
        assert "Serving the start page" in process.stderr.readline()
        process.send_signal(signal.SIGTERM)

        assert process.wait(timeout=1) == 0
    finally:
        process.kill()
        process.communicate()
