"""Serve one rendered page over HTTP."""

import logging
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10


def make_server(page: str, port: int) -> ThreadingHTTPServer:
    """Make a server that answers the root path with the page and every other path with 404.

    Args:
        page: The HTML document to serve.
        port: The port to listen on, or 0 for a free port.

    Returns:
        A bound server that is not yet serving.
    """
    body = page.encode("utf-8")

    class PageHandler(BaseHTTPRequestHandler):
        timeout = REQUEST_TIMEOUT_SECONDS

        def do_GET(self) -> None:
            if self._send_headers():
                self.wfile.write(body)

        def do_HEAD(self) -> None:
            self._send_headers()

        def _send_headers(self) -> bool:
            if self.path.partition("?")[0] != "/":
                self.send_error(HTTPStatus.NOT_FOUND)
                return False
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return True

        def version_string(self) -> str:
            return "hub"

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:  # noqa: ARG002
            # A request line that does not parse leaves no command or path.
            path = getattr(self, "path", "-").partition("?")[0]
            status = code if isinstance(code, str) else int(code)
            self.log_message("%s %s %s", self.command or "-", path, status)

        def log_error(self, format: str, *args: object) -> None:  # noqa: A002
            # send_error quotes the request line with its query; log_request logs that answer.
            pass

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            logger.info("%s", (format % args).encode("unicode_escape").decode("ascii"))

    return ThreadingHTTPServer(("0.0.0.0", port), PageHandler)  # noqa: S104
