# SPDX-License-Identifier: MPL-2.0
"""Dataset name and IO manager of the Bronze assets that dlt writes."""

import dagster as dg

BRONZE_DATASET = "bronze"
BRONZE_IO_MANAGER_KEY = "dlt_bronze"


class DltBronzeIOManager(dg.IOManager):
    """IO manager for assets that dlt writes itself: stores nothing and cannot load."""

    def handle_output(self, context: dg.OutputContext, obj: None) -> None:
        """Store nothing."""

    def load_input(self, context: dg.InputContext) -> None:
        """Raise for every input.

        Raises:
            NotImplementedError: Always.
        """
        msg = f"asset {context.asset_key} is written by dlt and has no Dagster loader"
        raise NotImplementedError(msg)
