# SPDX-License-Identifier: MPL-2.0
"""Pydantic models of the OEAPI v6 resources."""

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny
from pydantic.alias_generators import to_camel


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


class Person(OeapiModel):
    """Person (`schemas/Person.yaml`), with the profile of its source in `ext`."""

    person_id: str
    primary_code: IdentifierEntry
    active_enrolment: bool = False
    given_name: str | None = None
    surname_prefix: str | None = None
    surname: str | None = None
    display_name: str | None = None
    affiliations: list[str]
    # FastAPI writes a value by its declared type, so a plain `OeapiModel` leaves out the fields of a subclass.
    ext: SerializeAsAny[OeapiModel]


class Organisation(OeapiModel):
    """Organisation (`schemas/Organisation.yaml`)."""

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
