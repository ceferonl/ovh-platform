# SPDX-License-Identifier: MPL-2.0
"""Quarantine tables of the three HR entities."""

from collections.abc import Sequence

import dagster as dg

from srdp.layers import QUARANTINE_SCHEMA
from srdp.quarantine import make_quarantine_asset

ENTITIES = ["person", "organisation", "employment"]


def quarantine_key(entity: str) -> dg.AssetKey:
    """Return the key of the quarantine table of one entity.

    Args:
        entity: Entity name, such as `person`.

    Returns:
        Asset key `quarantine.hr_<entity>`.
    """
    return dg.AssetKey([QUARANTINE_SCHEMA, f"hr_{entity}"])


def rejected_table(entity: str) -> str:
    """Return the name of the Silver table with the rejected rows of one entity.

    Args:
        entity: Entity name, such as `person`.

    Returns:
        Table name `hr_<entity>_rejected`.
    """
    return f"hr_{entity}_rejected"


def make_quarantine_assets(employment_sources: Sequence[str]) -> list[dg.AssetsDefinition]:
    """Build the quarantine assets of the three HR entities.

    Args:
        employment_sources: Names of the Silver tables that the employment quarantine reads.

    Returns:
        One asset per entity in the order of `ENTITIES`.
    """
    return [
        make_quarantine_asset(
            f"hr_{entity}", employment_sources if entity == "employment" else [rejected_table(entity)]
        )
        for entity in ENTITIES
    ]


QUARANTINE_ASSETS: list[dg.AssetsDefinition] = make_quarantine_assets([rejected_table("employment")])
