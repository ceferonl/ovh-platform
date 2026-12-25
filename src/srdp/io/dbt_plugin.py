"""dbt-duckdb plugin that connects dbt to the lake through the platform's storage backend.

Reference it from a dbt profile, so the profile holds no storage settings of
its own::

    outputs:
      dev:
        type: duckdb
        path: ":memory:"
        plugins:
          - module: srdp.io.dbt_plugin

The catalog, the data path and the S3 secret all come from the same
``DUCKLAKE_*`` settings that Dagster and the apps read.

The plugin only attaches. It doesn't create a missing catalog database,
because ``srdp-setup`` owns that, and on a managed Postgres a missing
database means a misconfiguration that should fail instead of starting an
empty catalog.

dbt runs on DuckLake only.
"""

import duckdb
from dbt.adapters.duckdb.plugins import BasePlugin

from srdp.io.lake import LakeSettings, get_lake_catalog


class Plugin(BasePlugin):
    """Attach the lake catalog, on the configured storage, to every dbt connection."""

    def configure_connection(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Configure storage and attach the catalog as ``ducklake``.

        Args:
            conn: The connection dbt-duckdb just opened.

        Raises:
            NotImplementedError: If ``LAKE_FORMAT`` is ``iceberg``.
        """
        settings = LakeSettings()
        if settings.format == "iceberg":
            msg = (
                "dbt-duckdb cannot run on Iceberg: it builds tables with a temp table, a rename and a drop. "
                "Set LAKE_FORMAT=ducklake for dbt."
            )
            raise NotImplementedError(msg)
        get_lake_catalog(settings).attach(conn, writer=True)
