# SPDX-License-Identifier: MPL-2.0
"""Pydantic models of the OEAPI v6 resources that the HR API serves."""

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from hr_model.rules import EMPLOYEE_ROLE

CEDA_HR_KEY = "x-ceda-hr"


class OeapiModel(BaseModel):
    """Base model that reads and writes camelCase names."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, serialize_by_alias=True)


class IdentifierEntry(OeapiModel):
    """Code with its code type (`schemas/IdentifierEntry.yaml`)."""

    code_type: str
    code: str


class LanguageTypedString(OeapiModel):
    """String with its language (`schemas/LanguageTypedString.yaml`)."""

    language: str
    value: str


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


class Person(OeapiModel):
    """OEAPI v6 `Person` of an employee."""

    person_id: str
    primary_code: IdentifierEntry
    active_enrolment: bool = False
    given_name: str | None = None
    surname_prefix: str | None = None
    surname: str | None = None
    display_name: str | None = None
    affiliations: list[str] = Field(default_factory=lambda: [EMPLOYEE_ROLE])
    ext: PersonExt


class Organisation(OeapiModel):
    """OEAPI v6 `Organisation` of an organisation unit."""

    organisation_id: str
    primary_code: IdentifierEntry
    organisation_type: str
    name: list[LanguageTypedString]
    parent_id: str | None = None
    other_codes: list[IdentifierEntry] = Field(default_factory=list)


class Page[T](OeapiModel):
    """Collection envelope (`schemas/Pagination.yaml`)."""

    page_size: int
    page_number: int
    has_previous_page: bool
    has_next_page: bool
    items: list[T]


class Problem(OeapiModel):
    """Error body (`schemas/Problem.yaml`)."""

    type: str
    title: str
    status: int
    detail: str | None = None
