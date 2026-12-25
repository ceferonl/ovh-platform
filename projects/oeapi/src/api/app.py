# SPDX-License-Identifier: MPL-2.0
"""OEAPI API: the platform's core app with the OEAPI router over the HR source."""

import threading

from hr_model.oeapi_source import HrOeapiSource
from srdp.api.main import create_app
from srdp.ods.reader import POOL_SIZE, OdsReader, open_pool
from srdp.ods.tables import OdsSettings
from srdp.oeapi.auth import OeapiAuthSettings, TokenValidator, jwks_client
from srdp.oeapi.router import build_router

REQUIRED_ROLE = "hr-reader"

settings = OeapiAuthSettings()
source = HrOeapiSource(OdsReader(open_pool(OdsSettings()), threading.BoundedSemaphore(POOL_SIZE)))
app = create_app(extra_routers=[build_router(TokenValidator(settings, jwks_client(settings), REQUIRED_ROLE), source)])
