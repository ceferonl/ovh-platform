# SPDX-License-Identifier: MPL-2.0
"""The two routes from the HR source to gold: from the source database (pad A) and from the CDC topics (pad D)."""

from collections.abc import Callable

import dagster as dg

from etl.cdc import HR_CDC
from etl.cdc_silver import CDC_SILVER_ASSETS, LINKED_ENTITY, UNLINKED_TABLE
from etl.gold import make_gold_assets
from etl.ingest import make_hr_assets
from etl.quarantine import make_quarantine_assets, rejected_table
from etl.silver import SILVER_ASSETS
from seed.settings import SourceSettings
from srdp.cdc import ChangeConsumer, make_cdc_assets
from srdp.io.lake import LakeCatalog


def pad_a_assets(source: SourceSettings, catalog: LakeCatalog) -> list[dg.AssetsDefinition]:
    """Build the assets of pad A from the bronze ingestion of the source database up to gold.

    Args:
        source: Settings of the HR source Postgres.
        catalog: Lake catalog that the bronze ingestion writes into.

    Returns:
        The bronze, silver, quarantine and gold assets.
    """
    return [
        make_hr_assets(source, catalog),
        *SILVER_ASSETS,
        *make_quarantine_assets([rejected_table("employment")]),
        *make_gold_assets("employment"),
    ]


def pad_d_assets(connect: Callable[[], ChangeConsumer], catalog: LakeCatalog) -> list[dg.AssetsDefinition]:
    """Build the assets of pad D from the CDC topics up to gold.

    Args:
        connect: Builds a Kafka consumer that may read the CDC topics.
        catalog: Lake catalog that the bronze ingestion writes into.

    Returns:
        The bronze, silver, quarantine and gold assets.
    """
    return [
        *make_cdc_assets(HR_CDC, connect, catalog),
        *CDC_SILVER_ASSETS,
        *make_quarantine_assets([rejected_table("employment"), UNLINKED_TABLE]),
        *make_gold_assets(LINKED_ENTITY),
    ]
