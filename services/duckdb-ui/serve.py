"""Attach the DuckLake catalog and serve DuckDB's built-in UI through the proxy."""

import asyncio
import logging
from pathlib import Path

from srdp.duckdb_ui.proxy import serve
from srdp.io.extensions import load_extension
from srdp.io.lake import LakeSettings, get_lake_catalog

logging.basicConfig(level=logging.INFO)

conn = get_lake_catalog(LakeSettings()).connect()
# The ui extension creates only the last directory of this path.
(Path.home() / ".duckdb" / "extension_data").mkdir(parents=True, exist_ok=True)
load_extension(conn, "ui")
conn.execute("CALL start_ui_server()")

asyncio.run(serve())
