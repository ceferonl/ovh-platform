# SPDX-License-Identifier: MPL-2.0
"""Validation of Zitadel access tokens for the OEAPI routes. Every failure denies access."""

import logging
import ssl
from pathlib import Path
from typing import Protocol

import jwt
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

BEARER_SCHEME = "bearer"
HTTP_UNAUTHORIZED = 401
HTTP_FORBIDDEN = 403
HTTP_UNAVAILABLE = 503


class OeapiAuthSettings(BaseSettings):
    """Settings of the token validation, read from `OEAPI_*` variables."""

    model_config = SettingsConfigDict(env_prefix="OEAPI_", hide_input_in_errors=True)

    issuer: str
    project_id: str
    jwks_url: str
    ca_bundle: Path | None = None
    jwks_timeout: float = 5.0

    @field_validator("jwks_url")
    @classmethod
    def _require_https(cls, value: str) -> str:
        """Reject a JWKS URL that does not use https."""
        if not value.startswith("https://"):
            msg = "jwks_url must start with https://"
            raise ValueError(msg)
        return value


class SigningKeySource(Protocol):
    """Source of the public key that signed a token."""

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        """Return the key that matches the `kid` of the token."""
        ...


class OeapiProblemError(Exception):
    """Failure that the router turns into an `application/problem+json` response."""

    def __init__(self, status: int, title: str, headers: dict[str, str] | None = None) -> None:
        """Store the HTTP status, the problem title and extra response headers."""
        super().__init__(title)
        self.status = status
        self.title = title
        self.headers = headers or {}


def jwks_client(settings: OeapiAuthSettings) -> jwt.PyJWKClient:
    """Build a JWKS client that verifies TLS against the configured CA bundle.

    Args:
        settings: Token validation settings.

    Returns:
        A caching client for `settings.jwks_url`.
    """
    return jwt.PyJWKClient(
        settings.jwks_url,
        cache_keys=True,
        timeout=settings.jwks_timeout,
        ssl_context=ssl.create_default_context(cafile=settings.ca_bundle),
    )


class TokenValidator:
    """Check signature, issuer, audience, expiry and role of a bearer token."""

    def __init__(self, settings: OeapiAuthSettings, keys: SigningKeySource, required_role: str) -> None:
        """Store the settings, the signing key source and the role that a token must have."""
        self._settings = settings
        self._keys = keys
        self._required_role = required_role

    def roles(self, token: str) -> frozenset[str]:
        """Decode a token and return the role keys of its Zitadel role claim.

        Args:
            token: Encoded JWT.

        Returns:
            The role keys. Empty when the claim is missing.

        Raises:
            jwt.PyJWKClientError: No signing key for the token.
            jwt.InvalidTokenError: The token is invalid.
        """
        key = self._keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=self._settings.project_id,
            issuer=self._settings.issuer,
            options={"require": ["exp", "iss", "aud"]},
        )
        role_claim = claims.get(f"urn:zitadel:iam:org:project:{self._settings.project_id}:roles")
        if not isinstance(role_claim, dict):
            return frozenset()
        return frozenset(role_claim)

    def authorize(self, authorization: str | None) -> None:
        """Allow the request only for a valid token with the required role.

        Args:
            authorization: Value of the `Authorization` header, if any.

        Raises:
            OeapiProblemError: 401 for a missing or invalid token, 403 for a
                missing role, 503 when the signing keys are unavailable.
        """
        scheme, _, token = (authorization or "").partition(" ")
        token = token.strip()
        if scheme.lower() != BEARER_SCHEME or not token:
            raise OeapiProblemError(HTTP_UNAUTHORIZED, "Unauthorized", {"WWW-Authenticate": "Bearer"})
        try:
            roles = self.roles(token)
        except jwt.PyJWKClientConnectionError as err:
            logger.warning("JWKS unavailable: %s", type(err).__name__)
            raise OeapiProblemError(HTTP_UNAVAILABLE, "Service Unavailable") from err
        except (jwt.PyJWKClientError, jwt.InvalidTokenError) as err:
            raise OeapiProblemError(HTTP_UNAUTHORIZED, "Unauthorized", {"WWW-Authenticate": "Bearer"}) from err
        if self._required_role not in roles:
            raise OeapiProblemError(HTTP_FORBIDDEN, "Forbidden")
