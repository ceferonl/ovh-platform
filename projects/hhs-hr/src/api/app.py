# SPDX-License-Identifier: MPL-2.0
"""hhs-hr API: the platform's core app. The OEAPI router arrives in P11."""

from srdp.api.main import create_app

app = create_app(extra_routers=[])
