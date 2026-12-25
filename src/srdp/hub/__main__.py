"""Render the start page from the HUB_* settings and serve it until SIGTERM."""

import logging
import signal
import sys
from types import FrameType

from srdp.hub.config import HubSettings
from srdp.hub.page import render_page
from srdp.hub.server import make_server

logger = logging.getLogger("srdp.hub")


def _stop(_signal_number: int, _frame: FrameType | None) -> None:
    sys.exit(0)


def main() -> None:
    """Serve the start page of this environment."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = HubSettings()
    page = render_page(settings.name, settings.domain, settings.active())
    # PID 1 ignores SIGTERM without a handler of its own.
    signal.signal(signal.SIGTERM, _stop)
    with make_server(page, settings.listen_port) as server:
        logger.info("Serving the start page on port %s", server.server_port)
        server.serve_forever()


if __name__ == "__main__":
    main()
