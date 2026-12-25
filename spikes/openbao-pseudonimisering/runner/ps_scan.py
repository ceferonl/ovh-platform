# SPDX-License-Identifier: MPL-2.0
"""Search text for source values that pseudonymisation must remove."""

import base64
import re
import zlib
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime

import polars as pl
from ps_source import SecretValues

from hr_model.rules import PERSON_ID_NAMESPACE
from srdp.oeapi.identifiers import stable_uuid

KINDS = frozenset({"naam", "reden", "bsn", "persnr", "salaris"})
_BSN_DIGITS = 9
_CENTS = "37"
_PSEUDONYM = re.compile(r"(?:bsn|persnr|contract|verzuim)_[0-9a-f]{32}(?![0-9a-f])")
# Full pseudonyms, audit log hashes and UUIDs hold digit runs by chance.
_NOISE = re.compile(
    _PSEUDONYM.pattern + r"|hmac-sha256:[0-9a-f]+"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
# A whole digit run that is no part of a decimal number.
_NUMBER = re.compile(r"(?<!\d)(?<!\d\.)\d+(?!\d)(?!\.\d)")
_AMOUNT = re.compile(rf"(?<!\d)(\d+)[.,]{_CENTS}(?=0*(?!\d))")


def to_text(value: object) -> str:
    """Return ``value`` as text, with binary data decoded and every nested part on its own line."""
    if isinstance(value, bytes | memoryview):
        return str(value, "utf-8", errors="replace")
    if isinstance(value, Mapping):
        return to_text([part for item in value.items() for part in item])
    if isinstance(value, list | tuple):
        return "\n".join(map(to_text, value))
    return str(value)


def frame_text(frame: pl.DataFrame) -> str:
    """Return the column names and all values of ``frame`` as text."""
    return to_text([frame.columns, *frame.iter_rows()])


def decode_state(value: str) -> str:
    """Return the text of a dlt state, which is compressed with zlib and encoded with base64.

    Raises:
        binascii.Error: If ``value`` is not base64.
        zlib.error: If the decoded data is not compressed with zlib.
    """
    return to_text(zlib.decompress(base64.b64decode(value, validate=True)))


def find_values(text: str, secrets: SecretValues) -> dict[str, int]:
    """Count the distinct source values that ``text`` holds.

    Args:
        text: The text to search.
        secrets: The source values to search for.

    Returns:
        The number of values per kind, only for the kinds that occur. The two forms of a BSN are one value.
    """
    text = _NOISE.sub(" ", text)
    names = {name.casefold() for name in secrets.names}
    reasons = {reason.casefold() for reason in secrets.reasons}
    # Casefolded text is many times faster to search than a pattern that ignores case.
    words = re.compile("|".join(map(re.escape, names | reasons)))
    found_words = set(words.findall(text.casefold()))
    numbers = set(_NUMBER.findall(text))
    amounts = {f"{whole}.{_CENTS}" for whole in _AMOUNT.findall(text)}
    counts = {
        "naam": len(found_words & names),
        "reden": len(found_words & reasons),
        "bsn": len({bsn.zfill(_BSN_DIGITS) for bsn in numbers & secrets.bsns}),
        "persnr": len(numbers & secrets.employee_ids),
        "salaris": len(amounts & secrets.salaries),
    }
    return {kind: count for kind, count in counts.items() if count}


def holds_pseudonym(text: str) -> bool:
    """Return whether ``text`` holds a full pseudonym."""
    return _PSEUDONYM.search(text) is not None


def count_real_dates(
    rows: Iterable[tuple[str, date, date | None]], real: Mapping[str, tuple[date, date | None]]
) -> int:
    """Count the absence rows that keep the start date or the end date of their source row.

    Args:
        rows: The key, start date and end date of each row to check.
        real: The start date and end date of the source row per key.

    Returns:
        The number of rows with a source date. Two empty end dates do not count.

    Raises:
        KeyError: If a row has no source row.
    """
    return sum(start == real[key][0] or (end is not None and end == real[key][1]) for key, start, end in rows)


def count_real_moments(
    rows: Iterable[tuple[str, Mapping[str, datetime | None]]], real: Mapping[str, frozenset[datetime]]
) -> int:
    """Count the moments that are equal to a moment of their source row, in any time zone.

    Args:
        rows: The key and the moments per column of each row to check. Every moment has a time zone.
        real: The moments of the source row per key.

    Returns:
        The number of equal moments. An empty moment does not count.

    Raises:
        KeyError: If a row has no source row.
    """
    # Two moments in different zones are never equal in the hour that the clock repeats, so compare in UTC.
    source = {key: {moment.astimezone(UTC) for moment in moments} for key, moments in real.items()}
    return sum(
        moment is not None and moment.astimezone(UTC) in source[key]
        for key, moments in rows
        for moment in moments.values()
    )


def person_ids(codes: Iterable[str]) -> frozenset[str]:
    """Return the ``personId`` that the demo derives from each employee code."""
    return frozenset(stable_uuid(PERSON_ID_NAMESPACE, pl.Series(sorted(codes), dtype=pl.String)))


def count_person_ids(text: str, ids: Iterable[str]) -> int:
    """Count the distinct ``ids`` that occur in the raw ``text``, in capitals or not."""
    text = text.casefold()
    return sum(person_id in text for person_id in ids)


def plant(text: str, secrets: SecretValues) -> str:
    """Return ``text`` with one source value of each kind added, each on its own line."""
    values = (secrets.names, secrets.reasons, secrets.bsns, secrets.employee_ids, secrets.salaries)
    return "\n".join((text, *map(min, values)))
