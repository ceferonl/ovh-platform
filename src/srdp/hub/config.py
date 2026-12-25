"""Settings of the start page, from the HUB_* environment variables."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.hub.catalog import PROFILE_COMPONENTS, Component


class HubSettings(BaseSettings):
    """Name, domain and active components of one environment."""

    model_config = SettingsConfigDict(env_prefix="HUB_", env_nested_delimiter="__")

    name: str = Field(default="Dataplatform", min_length=1, max_length=60)
    domain: str = Field(pattern=r"^[A-Za-z0-9.-]+$")
    components: dict[Component, bool] = Field(default_factory=dict)
    profiles: str = ""
    listen_port: int = 8080

    def active(self) -> frozenset[Component]:
        """Return the components that are named as on, or that a Compose profile turns on."""
        named = {component for component, is_on in self.components.items() if is_on}
        profiles = {profile.strip() for profile in self.profiles.split(",")}
        from_profiles = {component for profile, component in PROFILE_COMPONENTS.items() if profile in profiles}
        return frozenset(named | from_profiles)
