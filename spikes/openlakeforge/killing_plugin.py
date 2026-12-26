# SPDX-License-Identifier: MPL-2.0
"""The dbt-duckdb plugin of OpenLakeForge, which kills its own process while it writes a table (#602)."""

import os
import signal
from collections.abc import Iterator

import pyarrow as pa
from openlakeforge_runtime.dbt import duckdb_iceberg


class Plugin(duckdb_iceberg.Plugin):
    """Write ``kill_after_chunks`` chunks and then send SIGKILL to this process."""

    def initialize(self, plugin_config: dict[str, object]) -> None:
        """Take ``kill_after_chunks`` out of the config, because the base class gives the rest to PyIceberg."""
        config = dict(plugin_config)
        self._kill_after_chunks = int(str(config.pop("kill_after_chunks")))
        super().initialize(config)

    def _chunks(self, reader: pa.RecordBatchReader) -> Iterator[pa.Table]:
        """Hand out the chunks. The caller has written a chunk when it asks for the next one."""
        for count, chunk in enumerate(super()._chunks(reader), start=1):
            yield chunk
            if count == self._kill_after_chunks:
                os.kill(os.getpid(), signal.SIGKILL)
                return
