# SPDX-License-Identifier: MPL-2.0
"""Connection settings of the HR source Postgres."""

from pydantic import Secret
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceSettings(BaseSettings):
    """Where the HR source Postgres is, read from ``HR_SOURCE_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="HR_SOURCE_", extra="ignore", hide_input_in_errors=True)

    dsn: Secret[str]
