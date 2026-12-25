# SPDX-License-Identifier: MPL-2.0
"""Stable identifiers of OEAPI resources."""

import uuid

import polars as pl


def stable_uuid(namespace: uuid.UUID, codes: pl.Series) -> pl.Series:
    """Derive a stable uuid string from each code.

    Args:
        namespace: Namespace of the uuid5 values.
        codes: String codes, possibly with nulls.

    Returns:
        String series with `str(uuid5(namespace, code))` per code, null where the code is null.
    """
    lookup = {code: str(uuid.uuid5(namespace, code)) for code in codes.drop_nulls().unique().to_list()}
    return codes.replace_strict(lookup, default=None, return_dtype=pl.String)
