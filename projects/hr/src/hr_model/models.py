# SPDX-License-Identifier: MPL-2.0
"""Pydantic models of the `x-ceda-hr` profile in the `ext` of an OEAPI person."""

from pydantic import Field

from srdp.oeapi.models import OeapiModel

CEDA_HR_KEY = "x-ceda-hr"


class HrContract(OeapiModel):
    """Active contract in the `x-ceda-hr` profile."""

    fte: float
    cost_centre: str | None = None
    contract_type: str | None = None


class CedaHr(OeapiModel):
    """Employment data of the `x-ceda-hr` profile."""

    fte: float
    contracts: list[HrContract]


class PersonExt(OeapiModel):
    """Non-standard attributes of a person."""

    ceda_hr: CedaHr = Field(alias=CEDA_HR_KEY)
