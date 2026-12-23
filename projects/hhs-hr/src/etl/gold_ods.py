# SPDX-License-Identifier: MPL-2.0
"""The `gold_ods` asset. Projects the current Gold rows into the ODS and checks the result against Gold."""

from collections.abc import Iterator, Mapping

import dagster as dg
import polars as pl

from etl.gold import (
    CONTRACT_COLUMNS,
    EMPLOYEE_COLUMNS,
    GOLD_SCHEMA,
    ORGANISATION_COLUMNS,
    current_rows,
)
from etl.ods import OdsSettings, OdsTable, checksum, connect, project, read_table
from srdp.lineage.openlineage_bridge import OPENLINEAGE_NAME_KEY, OPENLINEAGE_NAMESPACE_KEY

ODS_DROPPED_COLUMNS = ("valid_from", "valid_to", "is_current")
ODS_CHECK_NAME = "ods_matches_gold"
ODS_ASSET_KEY = dg.AssetKey("gold_ods")
MISMATCH_SEPARATOR = ", "
ODS_IO_MANAGER_KEY = "gold_ods_postgres"


def _ods_table(entity: str, key: str, gold_columns: tuple[str, ...]) -> OdsTable:
    columns = tuple(name for name in gold_columns if name not in ODS_DROPPED_COLUMNS)
    return OdsTable(name=f"hr_{entity}", key=key, columns=columns)


ODS_TABLES: dict[str, OdsTable] = {
    "organisation": _ods_table("organisation", "org_unit_id", ORGANISATION_COLUMNS),
    "contract": _ods_table("contract", "contract_id", CONTRACT_COLUMNS),
    "employee": _ods_table("employee", "employee_id", EMPLOYEE_COLUMNS),
}


def ods_lineage_metadata(settings: OdsSettings) -> dict[str, str]:
    """Name the ODS table that `/persons` reads as the lineage dataset of `gold_ods`.

    Args:
        settings: Connection settings of the ODS.

    Returns:
        The OpenLineage namespace and dataset name for the asset metadata.
    """
    return {
        OPENLINEAGE_NAMESPACE_KEY: f"postgres://{settings.host}:{settings.port}",
        OPENLINEAGE_NAME_KEY: f"{settings.db}.public.{ODS_TABLES['employee'].name}",
    }


def ods_check(gold: Mapping[str, pl.DataFrame], ods: Mapping[str, pl.DataFrame]) -> dg.AssetCheckResult:
    """Compare the ODS tables with the current Gold rows.

    Args:
        gold: The Gold frames by entity, with all versions.
        ods: The ODS frames by entity, with the columns of `ODS_TABLES`.

    Returns:
        A result that passes only when every entity has the same row count and checksum.
    """
    metadata: dict[str, dg.MetadataValue] = {}
    mismatched: list[str] = []
    for entity, table in ODS_TABLES.items():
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


def make_gold_ods_asset(settings: OdsSettings) -> dg.AssetsDefinition:
    """Build the asset that projects Gold into the ODS.

    Args:
        settings: Connection settings of the ODS, with the writer role.

    Returns:
        The `gold_ods` asset with its check `ods_matches_gold`.
    """

    @dg.asset(
        key=ODS_ASSET_KEY,
        io_manager_key=ODS_IO_MANAGER_KEY,
        metadata=ods_lineage_metadata(settings),
        ins={entity: dg.AssetIn(key=[GOLD_SCHEMA, f"hr_{entity}"]) for entity in ODS_TABLES},
        check_specs=[dg.AssetCheckSpec(ODS_CHECK_NAME, asset=ODS_ASSET_KEY)],
    )
    def gold_ods(
        organisation: pl.LazyFrame, contract: pl.LazyFrame, employee: pl.LazyFrame
    ) -> Iterator[dg.MaterializeResult | dg.AssetCheckResult]:
        """Project the current Gold rows into the ODS in one transaction and check the result."""
        gold = {
            "organisation": organisation.collect(),
            "contract": contract.collect(),
            "employee": employee.collect(),
        }
        current = {entity: current_rows(frame).select(ODS_TABLES[entity].columns) for entity, frame in gold.items()}
        conn = connect(settings)
        try:
            with conn, conn.cursor() as cur:
                for entity, table in ODS_TABLES.items():
                    project(cur, table, current[entity])
            with conn.cursor() as cur:
                ods = {entity: read_table(cur, table, current[entity].schema) for entity, table in ODS_TABLES.items()}
        finally:
            conn.close()
        yield dg.MaterializeResult(metadata={f"{entity}_rows": frame.height for entity, frame in current.items()})
        yield ods_check(gold, ods)

    return gold_ods
