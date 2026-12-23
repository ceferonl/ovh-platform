# SPDX-License-Identifier: MPL-2.0
"""Spike #165: cost estimate of the managed Kafka spike."""

import importlib
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

SPIKE = Path(__file__).resolve().parents[2] / "docs" / "research" / "2026-12-23-managed-kafka-ovhcloud"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
FIXED = {("kafka", "production", "b3-8"): Decimal("0.25")}


def load(name: str) -> ModuleType:
    """Import a script of the spike."""
    sys.path.insert(0, str(SPIKE))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(SPIKE))


@pytest.fixture(scope="module")
def cost() -> ModuleType:
    """The cost module."""
    return load("cost")


def test_cost_rounds_up_started_hours(cost) -> None:
    """A 3-node cluster created 90 minutes ago costs 2 hours times 3 nodes."""
    r = cost.Resource(kind="kafka", plan="production", flavor="b3-8", nodes=3, created_at=NOW - timedelta(minutes=90))
    result = cost.estimate([r], NOW, FIXED)
    assert result.lines[0].hours == 2
    assert result.total == Decimal("1.50")


def test_cost_bills_at_least_one_hour(cost) -> None:
    """A resource created now costs one hour."""
    assert cost.hours_billed(NOW, NOW) == 1


@pytest.mark.parametrize(("minutes", "hours"), [(60, 1), (61, 2), (119, 2), (120, 2), (121, 3)])
def test_hours_billed_boundaries(cost, minutes: int, hours: int) -> None:
    """Started hours round up at the exact hour boundary."""
    assert cost.hours_billed(NOW - timedelta(minutes=minutes), NOW) == hours


@pytest.mark.parametrize(
    "stamp",
    ["2026-12-23T10:00:00", "2026-12-23T10:00:00Z", "2026-12-23T11:00:00+01:00", "2026-12-23T10:00:00.000+00:00"],
)
def test_created_at_offset_forms_parse(cost, stamp: str) -> None:
    """Naive, Z and +01:00 creation times all mean 10:00 UTC and cost 2 hours."""
    r = cost.Resource.model_validate(
        {"kind": "kafka", "plan": "production", "flavor": "b3-8", "nodes": 1, "created_at": stamp}
    )
    assert cost.hours_billed(r.created_at, NOW) == 2


def test_cost_unknown_price_raises(cost) -> None:
    """A resource without a price raises ValueError that names its key."""
    r = cost.Resource(kind="postgresql", plan="essential", flavor="db1-4", nodes=1, created_at=NOW)
    with pytest.raises(ValueError, match="db1-4"):
        cost.estimate([r], NOW, FIXED)


@pytest.mark.parametrize(("total", "count"), [("49.99", 0), ("50.01", 1), ("100.01", 2)])
def test_cost_warnings(cost, total: str, count: int) -> None:
    """The estimate warns above EUR 50 and again above EUR 100."""
    assert len(cost.warnings_for(Decimal(total))) == count


@pytest.mark.parametrize(
    ("key", "nodes", "hourly"),
    [
        (("kafka", "production", "b3-8"), 3, "0.83"),
        (("kafka", "business", "db1-4"), 3, "0.48"),
        (("kafkaConnect", "discovery", "b3-4"), 1, "0.11"),
        (("kafkaConnect", "production", "b3-8"), 3, "0.60"),
        (("postgresql", "essential", "db1-4"), 1, "0.07"),
    ],
)
def test_prices_match_spec_table(cost, key, nodes: int, hourly: str) -> None:
    """The catalogue prices per node add up to the hourly prices of the spec."""
    assert (cost.PRICES[key] * nodes).quantize(Decimal("0.01")) == Decimal(hourly)


def test_prices_have_instance_fallback(cost) -> None:
    """The fallback VM d2-2 has a price."""
    assert cost.PRICES[("instance", "", "d2-2")] > 0
