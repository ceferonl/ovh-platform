# SPDX-License-Identifier: MPL-2.0
"""hhs-hr API: the platform's core app with the OEAPI router."""

from api.auth import OeapiAuthSettings, TokenValidator, jwks_client
from api.oeapi import build_router
from srdp.api.main import create_app

settings = OeapiAuthSettings()
app = create_app(extra_routers=[build_router(TokenValidator(settings, jwks_client(settings)))])
