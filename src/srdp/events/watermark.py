# SPDX-License-Identifier: MPL-2.0
"""Watermark metadata of a gold table, which the gold event sensor reads."""

import dagster as dg
import polars as pl

from srdp.events.model import MAX_MODIFIED_AT_KEY, format_utc_micros


def watermark_metadata(frame: pl.DataFrame) -> dict[str, dg.MetadataValue]:
    """Build the watermark metadata of a gold frame.

    Args:
        frame: A gold table with a `modified_at` column.

    Returns:
        The highest `modified_at` as UTC text under `max_modified_at`, or a null value
        when the frame has no `modified_at` value.
    """
    latest = frame.get_column("modified_at").max()
    if latest is None:
        return {MAX_MODIFIED_AT_KEY: dg.MetadataValue.null()}
    # Polars types `max` as any literal, while `modified_at` is a datetime column.
    return {MAX_MODIFIED_AT_KEY: dg.MetadataValue.text(format_utc_micros(latest))}  # ty: ignore[invalid-argument-type]
