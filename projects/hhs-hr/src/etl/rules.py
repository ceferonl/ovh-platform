# SPDX-License-Identifier: MPL-2.0
"""Business rules shared by the gold and platinum layers."""

import uuid
from datetime import date

import polars as pl

PERSON_ID_NAMESPACE = uuid.UUID("bf338ab9-5755-4c18-8d87-fc716194b69b")
ORGANISATION_ID_NAMESPACE = uuid.UUID("811677a5-559c-4cac-b1a9-83ea18732c98")
IDENTIFIER_TYPE = "identifier"
EMPLOYEE_ROLE = "employee"
ORGANISATION_CODE_TYPE = "organisation_id"
COST_CENTRE_CODE_TYPE = "x-cost_centre"


def is_active(reference_date: date) -> pl.Expr:
    """Build the expression that marks a row as active on a reference date.

    A row is active when `start_date` is on or before the reference date,
    `end_date` is null or on or after it, and `fte` is above zero.

    Args:
        reference_date: Date to test against.

    Returns:
        Boolean expression without nulls.
    """
    return (
        (pl.col("start_date") <= reference_date)
        & (pl.col("end_date").is_null() | (pl.col("end_date") >= reference_date))
        & (pl.col("fte") > 0)
    ).fill_null(value=False)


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
