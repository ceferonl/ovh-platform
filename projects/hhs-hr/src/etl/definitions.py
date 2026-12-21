# SPDX-License-Identifier: MPL-2.0
"""hhs-hr code location. Starts with one placeholder; the HR assets arrive in P4-P8."""

import dagster as dg


@dg.asset
def hhs_hr_placeholder() -> None:
    """Prove that the code location loads. Removed in P4."""


defs = dg.Definitions(assets=[hhs_hr_placeholder])
