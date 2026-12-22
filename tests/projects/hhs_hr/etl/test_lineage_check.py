# SPDX-License-Identifier: MPL-2.0
"""Tests for the check that every asset is a job and a dataset in Marquez."""

import dagster as dg
import pytest

from etl.lineage_check import (
    LineageCheckError,
    MarquezNames,
    expected_names,
    missing_lines,
    parse_names,
)

# Envelope recorded from Marquez 0.51.1 (empty list); the two items follow the 0.51 item fields.
# TODO(#25): Task 5 replaces this with a response recorded from the live stack.
JOBS_BODY = b"""{"totalCount": 2, "jobs": [
  {"id": {"namespace": "srdp", "name": "bronze/hr_employee"}, "type": "BATCH",
   "name": "bronze/hr_employee", "namespace": "srdp", "inputs": [], "outputs": []},
  {"id": {"namespace": "srdp", "name": "gold/hr_employee"}, "type": "BATCH",
   "name": "gold/hr_employee", "namespace": "srdp", "inputs": [], "outputs": []}
]}"""

JOBS = MarquezNames(names={"bronze/hr_employee", "gold/hr_employee"})
DATASETS = MarquezNames(names={"ducklake.bronze.hr_employee", "ducklake.gold.hr_employee"})
KEYS = [dg.AssetKey(["bronze", "hr_employee"]), dg.AssetKey(["gold", "hr_employee"])]


def test_all_present_gives_no_lines():
    """With every job and dataset in Marquez the check reports nothing."""
    assert missing_lines(expected_names(KEYS), JOBS, DATASETS) == []


def test_missing_job_and_dataset_listed():
    """A missing job and a missing dataset each give one sorted line."""
    jobs = MarquezNames(names={"bronze/hr_employee"})
    datasets = MarquezNames(names={"ducklake.bronze.hr_employee"})
    assert missing_lines(expected_names(KEYS), jobs, datasets) == [
        "dataset ducklake:ducklake.gold.hr_employee",
        "job srdp:gold/hr_employee",
    ]


def test_bronze_key_maps_to_table_ref():
    """expected_names maps ["bronze", "hr_employee"] to the job and the table ref."""
    assert expected_names([dg.AssetKey(["bronze", "hr_employee"])]) == (
        {"bronze/hr_employee"},
        {"ducklake.bronze.hr_employee"},
    )


def test_marquez_jobs_body_parses():
    """The recorded Marquez jobs response parses into its job names."""
    assert parse_names(JOBS_BODY, "jobs", "http://marquez.invalid") == JOBS


def test_bad_body_raises_check_error():
    """A body without the jobs key raises LineageCheckError with a preview."""
    with pytest.raises(LineageCheckError, match=r"marquez\.invalid.*not json"):
        parse_names(b"not json", "jobs", "http://marquez.invalid")
    with pytest.raises(LineageCheckError, match=r"datasets"):
        parse_names(b'{"jobs": []}', "datasets", "http://marquez.invalid")
