# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: INP001  # standalone script, not a package
"""Cost estimate of the managed Kafka spike from creation times and catalogue prices.

Reads a JSON list of resources from stdin and prints the cost per resource.
"""

import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

HOUR = timedelta(hours=1)
CENT = Decimal("0.01")
WARN_LEVELS = (Decimal(50), Decimal(100))

# Price per node per hour in EUR without VAT, from GET /order/catalog/public/cloud?ovhSubsidiary=NL, read on 2026-12-23.
PRICES: dict[tuple[str, str, str], Decimal] = {
    ("kafka", "production", "b3-8"): Decimal("0.2782"),
    ("kafka", "business", "db1-4"): Decimal("0.1612"),
    ("kafkaConnect", "discovery", "b3-4"): Decimal("0.1057"),
    ("kafkaConnect", "production", "b3-8"): Decimal("0.2008"),
    ("postgresql", "essential", "db1-4"): Decimal("0.0746"),
    ("instance", "", "d2-2"): Decimal("0.0104"),
}


class Resource(BaseModel):
    """One billed OVHcloud resource of the spike."""

    kind: Literal["kafka", "kafkaConnect", "postgresql", "instance"]
    plan: str
    flavor: str
    nodes: int = Field(ge=1)
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def assume_utc(cls, value: datetime) -> datetime:
        """Treat a creation time without offset as UTC."""
        return value if value.tzinfo else value.replace(tzinfo=UTC)


class CostLine(BaseModel):
    """The cost of one resource."""

    resource: Resource
    hours: int
    euro: Decimal


class CostEstimate(BaseModel):
    """The cost lines and their total."""

    lines: list[CostLine]
    total: Decimal


def hours_billed(created_at: datetime, now: datetime) -> int:
    """Count the started hours since creation, at least 1.

    Args:
        created_at: Creation time of the resource.
        now: Time of the estimate.

    Returns:
        The number of started hours.
    """
    return max(1, -((created_at - now) // HOUR))


def estimate(resources: list[Resource], now: datetime, prices: dict[tuple[str, str, str], Decimal]) -> CostEstimate:
    """Estimate the cost of the resources as hours times nodes times price.

    Args:
        resources: The resources to price.
        now: Time of the estimate.
        prices: Price per node per hour, keyed by kind, plan and flavor.

    Returns:
        The cost lines, rounded to cents, and their total.

    Raises:
        ValueError: A resource has no price.
    """
    lines: list[CostLine] = []
    for resource in resources:
        key = (resource.kind, resource.plan, resource.flavor)
        if key not in prices:
            msg = f"no price for {key}"
            raise ValueError(msg)
        hours = hours_billed(resource.created_at, now)
        euro = (hours * resource.nodes * prices[key]).quantize(CENT, ROUND_HALF_UP)
        lines.append(CostLine(resource=resource, hours=hours, euro=euro))
    return CostEstimate(lines=lines, total=sum((line.euro for line in lines), Decimal(0)))


def warnings_for(total: Decimal) -> list[str]:
    """Warn for each level that the total passes.

    Args:
        total: Estimated total in EUR.

    Returns:
        One warning per level above which the total lies.
    """
    return [f"WARNING: estimate above EUR {level}" for level in WARN_LEVELS if total > level]


def main() -> None:
    """Read resources from stdin and print the estimate."""
    resources = [Resource.model_validate(item) for item in json.load(sys.stdin)]
    result = estimate(resources, datetime.now(tz=UTC), PRICES)
    for line in result.lines:
        r = line.resource
        sys.stdout.write(f"{r.kind} {r.plan} {r.flavor} nodes={r.nodes} hours={line.hours} EUR {line.euro}\n")
    sys.stdout.write(f"total: EUR {result.total}\n")
    for warning in warnings_for(result.total):
        sys.stdout.write(f"{warning}\n")


if __name__ == "__main__":
    main()
