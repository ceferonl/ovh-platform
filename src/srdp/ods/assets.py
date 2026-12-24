# SPDX-License-Identifier: MPL-2.0
"""Dagster parts of an asset that lives in the ODS."""

import dagster as dg

ODS_CHECK_NAME = "ods_matches_gold"
ODS_IO_MANAGER_KEY = "gold_ods_postgres"


class OdsIOManager(dg.IOManager):
    """IO manager for the ODS asset: stores nothing and cannot load."""

    def handle_output(self, context: dg.OutputContext, obj: None) -> None:
        """Store nothing."""

    def load_input(self, context: dg.InputContext) -> None:
        """Raise for every input.

        Raises:
            NotImplementedError: Always.
        """
        msg = f"asset {context.asset_key} lives in the Postgres ODS and has no Dagster loader"
        raise NotImplementedError(msg)
