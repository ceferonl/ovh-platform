"""Relay a local port to HTTPS on one address in the tailnet, through a SOCKS5 proxy."""

import logging
import socket
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager, suppress
from ipaddress import IPv4Address
from socketserver import BaseRequestHandler, ThreadingTCPServer

logger = logging.getLogger(__name__)

HTTPS_PORT = 443
CONNECT_TIMEOUT_SECONDS = 20
CHUNK_BYTES = 65536
# RFC 1928: version 5, one method, no authentication.
SOCKS_GREETING = b"\x05\x01\x00"
SOCKS_GREETING_OK = b"\x05\x00"
# RFC 1928: version 5, CONNECT, reserved, IPv4 address.
SOCKS_CONNECT_IPV4 = b"\x05\x01\x00\x01"
# RFC 1928: version, reply code, reserved, address type. The address and a port of two bytes follow.
SOCKS_REPLY_HEAD_BYTES = 4
SOCKS_REPLY_OK = 0
SOCKS_PORT_BYTES = 2
SOCKS_NAME_TYPE = 3
SOCKS_ADDRESS_BYTES: Mapping[int, int] = {1: 4, 4: 16}


def _read_exact(source: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = source.recv(size - len(data))
        if not chunk:
            msg = "the SOCKS5 proxy closed the connection"
            raise ConnectionError(msg)
        data += chunk
    return data


def _request_target(upstream: socket.socket, target: IPv4Address) -> None:
    upstream.sendall(SOCKS_GREETING)
    if _read_exact(upstream, len(SOCKS_GREETING_OK)) != SOCKS_GREETING_OK:
        msg = "the SOCKS5 proxy wants a login"
        raise ConnectionError(msg)
    upstream.sendall(SOCKS_CONNECT_IPV4 + target.packed + HTTPS_PORT.to_bytes(2))
    _, reply, _, address_type = _read_exact(upstream, SOCKS_REPLY_HEAD_BYTES)
    if reply != SOCKS_REPLY_OK:
        msg = f"SOCKS5 reply {reply} refuses the connection"
        raise ConnectionError(msg)
    if address_type == SOCKS_NAME_TYPE:
        size = _read_exact(upstream, 1)[0]
    elif address_type in SOCKS_ADDRESS_BYTES:
        size = SOCKS_ADDRESS_BYTES[address_type]
    else:
        msg = f"the SOCKS5 reply has unknown address type {address_type}"
        raise ConnectionError(msg)
    _read_exact(upstream, size + SOCKS_PORT_BYTES)


def _connect(proxy: tuple[str, int], target: IPv4Address) -> socket.socket:
    """Open a connection to HTTPS on the target through the proxy.

    Raises:
        ConnectionError: The proxy refused the connection. The message names the reply code only.
        OSError: The proxy did not answer.
    """
    upstream = socket.create_connection(proxy, timeout=CONNECT_TIMEOUT_SECONDS)
    try:
        _request_target(upstream, target)
    except BaseException:
        upstream.close()
        raise
    upstream.settimeout(None)
    return upstream


def _copy(source: socket.socket, sink: socket.socket) -> None:
    """Copy until the source ends, and then end the sink."""
    try:
        while data := source.recv(CHUNK_BYTES):
            sink.sendall(data)
    except OSError as err:
        logger.debug("The relay lost a connection: %s.", type(err).__name__)
    finally:
        with suppress(OSError):
            sink.shutdown(socket.SHUT_WR)


@contextmanager
def mesh_relay(proxy: str, target: IPv4Address) -> Generator[int]:
    """Relay a port on loopback to HTTPS on the target for the length of the block.

    Args:
        proxy: SOCKS5 proxy as `host:port`.
        target: Address in the tailnet.

    Yields:
        The local port.
    """
    host, _, port = proxy.rpartition(":")
    proxy_address = (host, int(port))

    class Handler(BaseRequestHandler):
        """Copies one connection in both directions."""

        def handle(self) -> None:
            """Connect to the target and copy until both sides end."""
            try:
                upstream = _connect(proxy_address, target)
            except OSError as err:
                logger.warning("The relay has no connection to the mesh: %s.", err)
                return
            with upstream:
                back = threading.Thread(target=_copy, args=(upstream, self.request), daemon=True)
                back.start()
                _copy(self.request, upstream)
                back.join()

    with ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        server.block_on_close = False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_address[1]
        finally:
            server.shutdown()
            thread.join()
