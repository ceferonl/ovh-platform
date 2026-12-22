# SPDX-License-Identifier: MPL-2.0
"""hhs-hr API: the platform's core app with the OEAPI router."""

import threading

from api.auth import OeapiAuthSettings, TokenValidator, jwks_client
from api.ods import POOL_SIZE, OdsReader, open_pool
from api.oeapi import build_router
from etl.ods import OdsSettings
from srdp.api.main import create_app

settings = OeapiAuthSettings()
ods = OdsReader(open_pool(OdsSettings()), threading.BoundedSemaphore(POOL_SIZE))
app = create_app(extra_routers=[build_router(TokenValidator(settings, jwks_client(settings)), ods)])
