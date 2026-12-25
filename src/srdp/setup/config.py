"""Where the setup steps read their config, shared by ``srdp.setup`` and ``srdp.setup.lakekeeper``."""

import logging
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    TomlConfigSettingsSource,
)

CONFIG_PATH = Path("/etc/srdp/srdp.toml")


class SetupEnvSource(EnvSettingsSource):
    """The environment, without the settings that only ``srdp.toml`` may hold."""

    def __call__(self) -> dict[str, object]:
        """Return the values from the environment.

        Raises:
            ValueError: If the environment sets ``authorization`` of ``[setup.lakekeeper]``, to any value.
        """
        values = super().__call__()
        lakekeeper = values.get("lakekeeper")
        if isinstance(lakekeeper, dict) and "authorization" in lakekeeper:
            msg = (
                "SETUP_LAKEKEEPER__AUTHORIZATION is set in the environment. "
                "Only `authorization` in [setup.lakekeeper] of srdp.toml decides on this, so remove the variable."
            )
            raise ValueError(msg)
        return values


def setup_sources(
    settings_cls: type[BaseSettings], init_settings: PydanticBaseSettingsSource
) -> tuple[PydanticBaseSettingsSource, ...]:
    """Return the sources of a settings class of setup: init kwargs, then env vars, then ``srdp.toml``."""
    return (init_settings, SetupEnvSource(settings_cls), TomlConfigSettingsSource(settings_cls))


def log_config_error(logger: logging.Logger, exc: ValueError) -> None:
    """Log an invalid config without its input, because that holds passwords and keys."""
    if not isinstance(exc, ValidationError):
        logger.error("Invalid setup config: %s", exc)
        return
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"]) or "settings"
        logger.error("Invalid setup config (%s): %s", location, error["msg"])
