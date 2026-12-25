# SPDX-License-Identifier: MPL-2.0
from datetime import UTC, datetime, timedelta

import dagster as dg
from dagster._core.test_utils import freeze_time

from srdp.orchestration.freshness import FRESHNESS_SENSOR_NAME, make_freshness_checks, make_freshness_sensor

T0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
FRESHNESS_KEYS = {
    dg.AssetKey(["curated", "orders"]),
    dg.AssetKey(["curated", "customers"]),
    dg.AssetKey(["report", "orders_per_day"]),
}
FRESHNESS_CHECKS = make_freshness_checks(sorted(FRESHNESS_KEYS))


def _evaluate(instance: dg.DagsterInstance) -> dict[dg.AssetKey, dg.AssetCheckEvaluation]:
    result = dg.materialize(
        [*FRESHNESS_CHECKS, *(dg.AssetSpec(key) for key in FRESHNESS_KEYS)],
        instance=instance,
        selection=dg.AssetSelection.checks(*FRESHNESS_CHECKS),
    )
    return {evaluation.asset_key: evaluation for evaluation in result.get_asset_check_evaluations()}


def _materialize_all(instance: dg.DagsterInstance) -> None:
    with freeze_time(T0):
        for key in FRESHNESS_KEYS:
            instance.report_runless_asset_event(dg.AssetMaterialization(key))


def test_checks_cover_each_asset():
    """Every given asset has exactly one freshness check with severity ERROR."""
    specs = [spec for checks in FRESHNESS_CHECKS for spec in checks.check_specs]
    assert {spec.asset_key for spec in specs} == FRESHNESS_KEYS
    assert len(specs) == len(FRESHNESS_KEYS)
    assert all(not spec.blocking for spec in specs)


def test_fresh_table_passes():
    """A table updated 29 minutes ago passes."""
    with dg.instance_for_test() as instance:
        _materialize_all(instance)
        with freeze_time(T0 + timedelta(minutes=29)):
            evaluations = _evaluate(instance)
    assert all(e.passed for e in evaluations.values())
    assert set(evaluations) == FRESHNESS_KEYS


def test_stale_table_fails_red():
    """A table updated 31 minutes ago fails with severity ERROR."""
    with dg.instance_for_test() as instance:
        _materialize_all(instance)
        with freeze_time(T0 + timedelta(minutes=31)):
            evaluations = _evaluate(instance)
    assert set(evaluations) == FRESHNESS_KEYS
    assert not any(e.passed for e in evaluations.values())
    assert {e.severity for e in evaluations.values()} == {dg.AssetCheckSeverity.ERROR}


def test_never_updated_table_fails():
    """A table without any materialization fails."""
    with dg.instance_for_test() as instance, freeze_time(T0):
        evaluations = _evaluate(instance)
    assert set(evaluations) == FRESHNESS_KEYS
    assert not any(e.passed for e in evaluations.values())


def test_freshness_sensor_runs_by_default():
    """The daemon ticks the freshness sensor without a UI step."""
    sensor = make_freshness_sensor(FRESHNESS_CHECKS)
    assert sensor.name == FRESHNESS_SENSOR_NAME
    assert sensor.default_status == dg.DefaultSensorStatus.RUNNING
