# SPDX-License-Identifier: MPL-2.0
"""Measure the speed of the HMAC, and how many employees the readable columns point out."""

import time
from collections.abc import Sequence
from datetime import date

import polars as pl
from ps_bao import BaoHmac
from ps_chain import Tables
from ps_checks import TREATED_RUN, fte_by_employee
from ps_places import PlaceReader
from ps_results import record
from ps_settings import SpikeSettings
from ps_treatment import ColumnRule, HmacBatch
from ps_vault import vault_client

from etl.gold import STATUS_ACTIVE
from seed.generate import REFERENCE_DATE
from srdp.layers import GOLD_SCHEMA, current_rows

VALID_BSNS = 90_909_091
EMPLOYEE_NUMBERS = 900_000
_FIRST_NUMBER = 100_000
_VALUES = 100_000
_BATCH_SIZES = (100, 1_000, 5_000)
_PROFILE = ("primary_org_unit_id", "fte", "first_start_date")
_PHASE = "measure"


def hmacs_per_second(hmac: HmacBatch, values: Sequence[str]) -> float:
    """Return the number of values per second that ``hmac`` handles."""
    start = time.monotonic()
    hmac(values)
    return len(values) / (time.monotonic() - start)


def brute_force_seconds(candidates: int, per_second: float) -> float:
    """Return the seconds to compute the HMAC of every candidate."""
    return candidates / per_second


def active_employees(gold: Tables, reference_date: date) -> pl.DataFrame:
    """Return the current active employees, with the ``fte`` of their active contracts together."""
    active = current_rows(gold["hr_employee"]).filter(pl.col("employment_status") == STATUS_ACTIVE)
    return active.join(fte_by_employee(gold["hr_contract"], reference_date), on="employee_id", how="left")


def unique_share(employees: pl.DataFrame) -> float:
    """Return the share of the employees with a unique unit, fte and start date."""
    return employees.select(pl.struct(_PROFILE).is_unique()).to_series().sum() / employees.height


def manager_share(employees: pl.DataFrame, organisations: pl.DataFrame) -> float:
    """Return the share of the employees that lead a current unit."""
    managers = current_rows(organisations)["manager_employee_id"].drop_nulls()
    return employees["employee_id"].is_in(managers.implode()).sum() / employees.height


def measure(settings: SpikeSettings) -> bool:
    """Record the speed, the time to try every number, and the shares of the employees.

    Args:
        settings: Settings with the pipeline token and the password of the lake database.

    Returns:
        True, because a measurement does not fail.
    """
    http = vault_client("kluis")
    values = [f"{ColumnRule.PERSNR}:{number}" for number in range(_FIRST_NUMBER, _FIRST_NUMBER + _VALUES)]
    rates: list[float] = []
    for size in _BATCH_SIZES:
        rate = hmacs_per_second(BaoHmac(http, settings.required("pipeline_token"), size), values)
        rates.append(rate)
        record(_PHASE, f"hmac-batch-{size}", "measured", {"values": len(values), "per_second": round(rate)})
    seconds = {
        name: round(brute_force_seconds(count, max(rates)), 1)
        for name, count in (("bsn", VALID_BSNS), ("persnr", EMPLOYEE_NUMBERS))
    }
    record(_PHASE, "brute-force-seconds", "measured", seconds)
    gold = PlaceReader(settings).tables(TREATED_RUN, GOLD_SCHEMA)
    active = active_employees(gold, REFERENCE_DATE)
    shares = {
        "active_employees": active.height,
        "unique_unit_fte_start": round(unique_share(active), 3),
        "managers": round(manager_share(active, gold["hr_organisation"]), 3),
    }
    return record(_PHASE, "recognisable-share", "measured", shares)
