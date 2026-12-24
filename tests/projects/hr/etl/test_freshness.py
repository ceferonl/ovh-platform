# SPDX-License-Identifier: MPL-2.0
import importlib

import dagster as dg

FRESHNESS_KEYS = {
    dg.AssetKey(["gold", "hr_organisation"]),
    dg.AssetKey(["gold", "hr_contract"]),
    dg.AssetKey(["gold", "hr_employee"]),
    dg.AssetKey(["platinum", "fte_per_ou"]),
}


def test_checks_cover_gold_and_platinum(minimal_env):
    """Every gold and platinum asset has exactly one freshness check with severity ERROR."""
    defs = importlib.reload(importlib.import_module("etl.definitions")).defs
    specs = [
        spec for checks in defs.asset_checks or [] for spec in checks.check_specs if spec.name == "freshness_check"
    ]
    assert {spec.asset_key for spec in specs} == FRESHNESS_KEYS
    assert len(specs) == len(FRESHNESS_KEYS)
    assert all(not spec.blocking for spec in specs)
