# SPDX-License-Identifier: MPL-2.0
"""Stub receiver of spike #95: counts each delivery in Postgres and fails during an outage."""

import logging
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

logger = logging.getLogger(__name__)

PORT = 8080
SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries (
    ce_id text NOT NULL, ce_type text, traceparent text, body text, received_at timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS failed_attempts (ce_id text NOT NULL, received_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS outage (id int PRIMARY KEY DEFAULT 1, until timestamptz NOT NULL);
"""


def connect() -> psycopg.Connection:
    """Open an autocommit connection to the spike database."""
    return psycopg.connect(
        host="postgres", dbname="spike", user="spike", password=os.environ["RECEIVER_PG_PASSWORD"], autocommit=True
    )


class Handler(BaseHTTPRequestHandler):
    """Records a POST as a delivery, or as a failed attempt while an outage lasts."""

    def do_GET(self) -> None:
        """Answer the health check."""
        self.send_response(HTTPStatus.OK)
        self.end_headers()

    def do_POST(self) -> None:
        """Record the delivery, or answer 503 during an outage."""
        body = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
        ce_id = self.headers.get("ce_id", "")
        with connect() as conn:
            in_outage = conn.execute("SELECT 1 FROM outage WHERE until > now()").fetchone() is not None
            if in_outage:
                conn.execute("INSERT INTO failed_attempts (ce_id) VALUES (%s)", (ce_id,))
            else:
                conn.execute(
                    "INSERT INTO deliveries (ce_id, ce_type, traceparent, body) VALUES (%s, %s, %s, %s)",
                    (ce_id, self.headers.get("ce_type"), self.headers.get("traceparent"), body),
                )
        status = HTTPStatus.SERVICE_UNAVAILABLE if in_outage else HTTPStatus.OK
        logger.info("POST ce_id=%s status=%s", ce_id, status.value)
        self.send_response(status)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Silence the default access log; do_POST logs instead."""


def main() -> None:
    """Create the tables and serve until stopped."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    with connect() as conn:
        conn.execute(SCHEMA)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104


if __name__ == "__main__":
    main()
