# SPDX-License-Identifier: MPL-2.0
"""Dagster parts of an asset that lives in the ODS."""

from collections.abc import Iterable, Mapping

import dagster as dg
import polars as pl

from srdp.layers import current_rows
from srdp.ods.tables import OdsTable, checksum

ODS_CHECK_NAME = "ods_matches_gold"
ODS_IO_MANAGER_KEY = "gold_ods_postgres"
MISMATCH_SEPARATOR = ", "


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


def ods_asset_keys(assets: Iterable[dg.AssetsDefinition]) -> set[dg.AssetKey]:
    """Select the assets that write to the ODS, which is not a DuckLake table.

    Args:
        assets: The asset definitions of the code location.

    Returns:
        The keys of the assets with the ODS IO manager key.
    """
    return {
        key
        for definition in assets
        for key in definition.keys
        if definition.get_io_manager_key_for_asset_key(key) == ODS_IO_MANAGER_KEY
    }


def ods_check(
    gold: Mapping[str, pl.DataFrame], ods: Mapping[str, pl.DataFrame], tables: Mapping[str, OdsTable]
) -> dg.AssetCheckResult:
    """Compare the ODS tables with the current Gold rows.

    Args:
        gold: The Gold frames by entity, with all versions.
        ods: The ODS frames by entity, with the columns of `tables`.
        tables: The ODS tables by entity.

    Returns:
        A result that passes only when every entity has the same row count and checksum.
    """
    metadata: dict[str, dg.MetadataValue] = {}
    mismatched: list[str] = []
    for entity, table in tables.items():
        expected = current_rows(gold[entity]).select(table.columns)
        actual = ods[entity]
        metadata[f"{entity}_gold_rows"] = dg.MetadataValue.int(expected.height)
        metadata[f"{entity}_ods_rows"] = dg.MetadataValue.int(actual.height)
        if expected.height != actual.height or checksum(expected, table.key) != checksum(actual, table.key):
            mismatched.append(entity)
    metadata["mismatched"] = dg.MetadataValue.text(MISMATCH_SEPARATOR.join(mismatched))
    return dg.AssetCheckResult(
        passed=not mismatched,
        severity=dg.AssetCheckSeverity.ERROR,
        check_name=ODS_CHECK_NAME,
        metadata=metadata,
    )
