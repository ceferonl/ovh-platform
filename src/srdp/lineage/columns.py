# SPDX-License-Identifier: MPL-2.0
"""Column lineage of an output that copies one upstream table."""

from collections.abc import Mapping, Sequence

import dagster as dg
import polars as pl

from srdp.lineage import column_lineage_metadata


def passthrough_lineage(
    columns: Sequence[str], upstream: dg.AssetKey, derived: Mapping[str, pl.Expr]
) -> dict[str, dg.MetadataValue]:
    """Build column lineage for an output that copies its columns from one upstream table.

    Args:
        columns: The columns of the output table.
        upstream: The one upstream asset.
        derived: Expressions for the columns that do not copy the upstream column of the same name.

    Returns:
        The ``dagster/column_lineage`` metadata of the output.
    """
    exprs = {column: derived.get(column, pl.col(column)) for column in columns}
    return column_lineage_metadata(exprs, upstream)
