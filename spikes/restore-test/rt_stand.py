# SPDX-License-Identifier: MPL-2.0
"""Compare the table and service states of the recovery test."""

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

REQUIRED_PREFIXES = ("lake.bronze.", "lake.silver.", "lake.gold.", "lake.platinum.", "ods.", "hr.")
REQUIRED_SERVICES = ("zitadel_users", "dagster_runs", "marquez_jobs")


class TableStand(BaseModel):
    """Row count and checksum of one table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rows: int = Field(ge=0)
    checksum: str = Field(min_length=1)


class Stand(BaseModel):
    """State of all tables and services at one moment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    taken_at: AwareDatetime
    tables: dict[str, TableStand]
    services: dict[str, frozenset[str]]


class TableLoss(BaseModel):
    """Difference of one table between T1 and T2, where `rows` is T2 minus T1."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    table: str
    rows: int
    changed: bool


class StandError(RuntimeError):
    """A stand lacks a layer or a service."""


def require_layers(stand: Stand) -> None:
    """Check that a stand has a filled table for each layer and an ID for each service.

    Args:
        stand: The stand to check.

    Raises:
        StandError: A required prefix has no table with rows, or a required service has no ID.
    """
    filled = [name for name, table in stand.tables.items() if table.rows > 0]
    missing = [prefix for prefix in REQUIRED_PREFIXES if not any(name.startswith(prefix) for name in filled)]
    missing += [service for service in REQUIRED_SERVICES if not stand.services.get(service)]
    if missing:
        msg = f"stand has nothing for: {', '.join(missing)}"
        raise StandError(msg)


def differences(t1: Stand, now: Stand) -> list[str]:
    """Return how a stand differs from T1.

    Tables must be equal in both directions. A service only has to keep the IDs of T1.

    Args:
        t1: The stand before the loss.
        now: The stand to compare.

    Returns:
        One line per table or service that differs, with counts and no IDs, or an empty list.
    """
    result: list[str] = []
    for name in sorted(t1.tables.keys() | now.tables.keys()):
        before, after = t1.tables.get(name), now.tables.get(name)
        if after is None:
            result.append(f"{name}: missing")
        elif before is None:
            result.append(f"{name}: extra")
        elif before.rows != after.rows:
            result.append(f"{name}: {after.rows} rows instead of {before.rows}")
        elif before.checksum != after.checksum:
            result.append(f"{name}: checksum differs")
    for service, ids in sorted(t1.services.items()):
        lost = ids - now.services.get(service, frozenset())
        if lost:
            result.append(f"{service}: {len(lost)} of {len(ids)} IDs are missing")
    return result


def loss(t1: Stand, t2: Stand) -> list[TableLoss]:
    """Return the tables that differ between T1 and T2.

    Args:
        t1: The stand at the time of the backup.
        t2: The stand just before the loss.

    Returns:
        One entry per table that differs. A table that a stand lacks has 0 rows there.
    """
    result: list[TableLoss] = []
    for name in sorted(t1.tables.keys() | t2.tables.keys()):
        before, after = t1.tables.get(name), t2.tables.get(name)
        if before == after:
            continue
        rows = (after.rows if after else 0) - (before.rows if before else 0)
        changed = before is None or after is None or before.checksum != after.checksum
        result.append(TableLoss(table=name, rows=rows, changed=changed))
    return result
