"""Offline tests for the relay to the operator address in `e2e/mesh_relay.py`."""

import errno
import select
import socket
import threading
from collections.abc import Iterator
from ipaddress import IPv4Address

import pytest
from mesh_relay import mesh_relay

TARGET = IPv4Address("192.0.2.7")
CONNECT_OK = b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00"
CONNECT_OK_IPV6 = b"\x05\x00\x00\x04" + bytes(18)
CONNECT_OK_NAME = b"\x05\x00\x00\x03\x04mesh\x00\x00"
# A proxy can leave out the address when it refuses.
CONNECT_REFUSED = b"\x05\x05\x00\x01"


class StubProxy:
    """SOCKS5 server that answers one connection, records the request and echoes the data."""

    def __init__(self, reply: bytes) -> None:
        """Listen on a free loopback port."""
        self.request = b""
        self._reply = reply
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self._listener.getsockname()[1]}"
        self._thread = threading.Thread(target=self._serve)
        self._thread.start()

    def _serve(self) -> None:
        connection, _ = self._listener.accept()
        with connection, connection.makefile("rb") as stream:
            assert stream.read(3) == b"\x05\x01\x00"
            connection.sendall(b"\x05\x00")
            self.request = stream.read(10)
            connection.sendall(self._reply)
            if self._reply != CONNECT_REFUSED:
                connection.sendall(stream.read(4).upper())

    def close(self) -> None:
        """Wait for the connection to end."""
        self._thread.join(timeout=5)
        self._listener.close()


@pytest.fixture
def proxy(request: pytest.FixtureRequest) -> Iterator[StubProxy]:
    stub = StubProxy(request.param)
    yield stub
    stub.close()


def _exchange(port: int) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"ping")
        client.shutdown(socket.SHUT_WR)
        return client.makefile("rb").read()


def _wait_for_reset(client: socket.socket) -> None:
    poll = select.poll()
    poll.register(client, select.POLLHUP)
    assert poll.poll(5000), "the relay kept the connection open"


def _exchange_refused(port: int, *, relay_closes_first: bool) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"ping")
        if relay_closes_first:
            _wait_for_reset(client)
        try:
            client.shutdown(socket.SHUT_WR)
        except OSError as err:
            # The relay can close the connection before the client gets here.
            if err.errno != errno.ENOTCONN:
                raise
        return client.makefile("rb").read()


@pytest.mark.parametrize(
    "proxy", [CONNECT_OK, CONNECT_OK_IPV6, CONNECT_OK_NAME], ids=["ipv4", "ipv6", "name"], indirect=True
)
def test_relay_asks_for_the_mesh_address(proxy: StubProxy) -> None:
    """The proxy gets the IP address and port 443, and the data goes both ways."""
    with mesh_relay(proxy.address, TARGET) as port:
        assert _exchange(port) == b"PING"

    assert proxy.request == b"\x05\x01\x00\x01\xc0\x00\x02\x07\x01\xbb"


@pytest.mark.parametrize("relay_closes_first", [False, True], ids=["any-order", "relay-first"])
@pytest.mark.parametrize("proxy", [CONNECT_REFUSED], ids=["refused"], indirect=True)
def test_refused_connection_gives_no_data(
    proxy: StubProxy, caplog: pytest.LogCaptureFixture, *, relay_closes_first: bool
) -> None:
    """A proxy that refuses closes the browser connection and leaves a log line without the address."""
    with mesh_relay(proxy.address, TARGET) as port:
        assert _exchange_refused(port, relay_closes_first=relay_closes_first) == b""

    assert "SOCKS5 reply 5" in caplog.text
    assert str(TARGET) not in caplog.text


def test_relay_stops_with_the_block() -> None:
    with mesh_relay("127.0.0.1:1", TARGET) as port:
        pass

    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=5)
