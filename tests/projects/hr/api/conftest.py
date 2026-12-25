# SPDX-License-Identifier: MPL-2.0
from collections.abc import Mapping

import polars as pl
from tests.ods.conftest import ods_roles
from tests.oeapi.conftest import oeapi_schema, rsa_key

from etl.gold_ods import ODS_TABLES
from srdp.layers import current_rows
from srdp.ods.tables import OdsSettings, connect, project

__all__ = ["ods_roles", "oeapi_schema", "project_gold", "rsa_key"]


def project_gold(settings: OdsSettings, frames: Mapping[str, pl.DataFrame]) -> None:
    """Project the current rows of the Gold frames, by entity, into the ODS as the given role."""
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            for entity, table in ODS_TABLES.items():
                project(cur, table, current_rows(frames[entity]).select(table.columns))
        conn.commit()
    finally:
        conn.close()
