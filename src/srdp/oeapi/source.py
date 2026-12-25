# SPDX-License-Identifier: MPL-2.0
"""Contract between the OEAPI routes and the data that a domain serves."""

import uuid
from datetime import date, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from srdp.oeapi.models import Organisation, Person


class PersonQuery(BaseModel):
    """Selection of one page of persons."""

    model_config = ConfigDict(frozen=True)

    limit: int
    offset: int
    since: datetime | None
    on: date


class ResourceNotFoundError(LookupError):
    """The source has no resource with the requested uuid."""


class OeapiSource(Protocol):
    """Persons and organisations of one domain."""

    @property
    def affiliations(self) -> frozenset[str]:
        """The affiliations that a person of this source can have."""
        ...

    def persons(self, query: PersonQuery) -> list[Person]:
        """Return the persons changed at or after `query.since`, or all when it is None, in a stable order.

        Args:
            query: Row limit, row offset, start of the changes and reference date.

        Returns:
            At most `query.limit` persons.
        """
        ...

    def person(self, person_id: uuid.UUID, on: date) -> Person:
        """Return one person as of a reference date.

        Args:
            person_id: Stable uuid of the person.
            on: Reference date.

        Returns:
            The person.

        Raises:
            ResourceNotFoundError: No person has that uuid.
        """
        ...

    def organisations(self, limit: int, offset: int) -> list[Organisation]:
        """Return organisations in a stable order.

        Args:
            limit: Highest number of organisations to return.
            offset: Number of organisations to skip.

        Returns:
            At most `limit` organisations.
        """
        ...

    def organisation(self, organisation_id: uuid.UUID) -> Organisation:
        """Return one organisation.

        Args:
            organisation_id: Stable uuid of the organisation.

        Returns:
            The organisation.

        Raises:
            ResourceNotFoundError: No organisation has that uuid.
        """
        ...
