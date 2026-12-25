# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime

import dagster as dg
import polars as pl
from dagster import MetadataValue

from srdp.events.model import MAX_MODIFIED_AT_KEY
from srdp.events.watermark import watermark_metadata


def test_watermark_null_for_empty_frame():
    """An empty frame gives a null watermark."""
    frame = pl.DataFrame(schema={"modified_at": pl.Datetime("us", "UTC")})

    assert isinstance(watermark_metadata(frame)[MAX_MODIFIED_AT_KEY], dg.NullMetadataValue)


def test_watermark_is_max_modified_at():
    """The watermark is the highest modified_at with microseconds and a Z suffix."""
    frame = pl.DataFrame(
        {"modified_at": [datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)]}
    )

    assert watermark_metadata(frame)[MAX_MODIFIED_AT_KEY] == MetadataValue.text("2026-01-02T03:04:05.678901Z")
