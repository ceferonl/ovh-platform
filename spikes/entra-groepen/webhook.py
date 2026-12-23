# SPDX-License-Identifier: MPL-2.0
"""Webhook of spike #167: grant Zitadel roles from the groups claim of the upstream id_token.

Zitadel calls it before every ``CreateSession``, because that call consumes the IdP intent.
An error status stops the login.
"""

import base64
import hashlib
import hmac
import json
import logging
import ssl
import time
from typing import Annotated

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("entra-spike.webhook")
MAX_SIGNATURE_AGE_SECONDS = 300


class WebhookSettings(BaseSettings):
    """Settings of the webhook, read from ``ENTRA_SPIKE_HOOK_*`` variables."""

    model_config = SettingsConfigDict(env_prefix="ENTRA_SPIKE_HOOK_", hide_input_in_errors=True)

    zitadel_url: str
    ca_bundle: str
    token: SecretStr
    signing_key: SecretStr
    project_id: str
    group_roles: dict[str, str]
    """Entra group ID to Zitadel role key. This is the setting that differs per environment."""


class OverageError(Exception):
    """Entra left the groups out of the token, because the user has too many."""


def verify_signature(body: bytes, header: str, key: str, now: float) -> bool:
    """Check the ``ZITADEL-Signature`` header, ``t=<unix>,v1=<hex hmac>``, on a raw body."""
    parts = [part.split("=", 1) for part in header.split(",") if "=" in part]
    stamp = next((value for name, value in parts if name == "t"), "")
    if not stamp.isdigit() or abs(now - int(stamp)) > MAX_SIGNATURE_AGE_SECONDS:
        return False
    expected = hmac.new(key.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return any(name == "v1" and hmac.compare_digest(value, expected) for name, value in parts)


def id_token_claims(id_token: str) -> dict[str, object]:
    """Read the claims of an id_token that Zitadel already verified."""
    payload = id_token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def groups_of(claims: dict[str, object]) -> frozenset[str]:
    """Return the group IDs of the claims.

    Raises:
        OverageError: The claims point to Microsoft Graph instead of listing the groups.
    """
    names = claims.get("_claim_names")
    if (isinstance(names, dict) and "groups" in names) or claims.get("hasgroups"):
        raise OverageError
    groups = claims.get("groups")
    return frozenset(str(group) for group in groups) if isinstance(groups, list) else frozenset()


def target_roles(current: frozenset[str], groups: frozenset[str], mapping: dict[str, str]) -> frozenset[str]:
    """Return the roles after the login: mapped roles follow the groups, other roles stay."""
    wanted = frozenset(role for group, role in mapping.items() if group in groups)
    return (current - frozenset(mapping.values())) | wanted


class RoleSync:
    """Reads the intent and writes the user grant through the Zitadel API."""

    def __init__(self, settings: WebhookSettings, client: httpx.Client) -> None:
        """Store the settings and a client that authenticates to Zitadel."""
        self._settings = settings
        self._client = client

    def _call(self, method: str, path: str, body: dict[str, object] | None = None) -> dict:
        response = self._client.request(method, path, json=body)
        if response.is_error:
            msg = f"{method} {path}: {response.status_code} {response.text}"
            raise RuntimeError(msg)
        return response.json()

    def id_token(self, intent_id: str, intent_token: str, user_id: str) -> str | None:
        """Return the upstream id_token of the login intent of a user, if Zitadel kept it.

        Raises:
            PermissionError: The intent belongs to another user.
        """
        intent = self._call("POST", f"/v2/idp_intents/{intent_id}", {"idpIntentToken": intent_token})
        info = intent["idpInformation"]
        if intent.get("userId"):
            same = intent["userId"] == user_id
        else:
            links = self._call("POST", f"/v2/users/{user_id}/links/_search", {}).get("result") or []
            same = (info["idpId"], info["userId"]) in {(link["idpId"], link["userId"]) for link in links}
        if not same:
            msg = f"intent {intent_id} does not belong to user {user_id}"
            raise PermissionError(msg)
        return info.get("oauth", {}).get("idToken")

    def apply(self, user_id: str, groups: frozenset[str]) -> tuple[frozenset[str], frozenset[str]]:
        """Bring the grant of the user in line with the groups. Returns the roles before and after."""
        query = {
            "queries": [
                {"userIdQuery": {"userId": user_id}},
                {"projectIdQuery": {"projectId": self._settings.project_id}},
            ]
        }
        found = self._call("POST", "/management/v1/users/grants/_search", query).get("result") or []
        before = frozenset(found[0].get("roleKeys", [])) if found else frozenset()
        after = target_roles(before, groups, self._settings.group_roles)
        base = f"/management/v1/users/{user_id}/grants"
        if after == before:
            return before, after
        if not found:
            self._call("POST", base, {"projectId": self._settings.project_id, "roleKeys": sorted(after)})
        elif after:
            self._call("PUT", f"{base}/{found[0]['id']}", {"roleKeys": sorted(after)})
        else:
            self._call("DELETE", f"{base}/{found[0]['id']}")
        return before, after


def create_app(settings: WebhookSettings) -> FastAPI:
    """Build the webhook app."""
    app = FastAPI()
    client = httpx.Client(
        base_url=settings.zitadel_url,
        verify=ssl.create_default_context(cafile=settings.ca_bundle),
        headers={"Authorization": f"Bearer {settings.token.get_secret_value()}"},
        timeout=5,
    )
    sync = RoleSync(settings, client)

    @app.post("/create-session")
    async def create_session(request: Request, zitadel_signature: Annotated[str, Header()] = "") -> dict[str, str]:
        body = await request.body()
        if not verify_signature(body, zitadel_signature, settings.signing_key.get_secret_value(), time.time()):
            logger.warning("refused a call without a valid signature")
            raise HTTPException(401, "bad signature")
        checks = json.loads(body)["request"].get("checks", {})
        intent = checks.get("idpIntent")
        if not intent:
            return {"result": "no external login"}
        user_id = checks["user"]["userId"]
        id_token = sync.id_token(intent["idpIntentId"], intent["idpIntentToken"], user_id)
        claims = id_token_claims(id_token) if id_token else {}
        try:
            groups = groups_of(claims)
        except OverageError:
            logger.warning("user %s: groups overage, no mapped role", user_id)
            groups = frozenset()
        before, after = sync.apply(user_id, groups)
        logger.info(
            "user %s: claims=%s groups=%d roles %s -> %s",
            user_id, sorted(claims), len(groups), sorted(before), sorted(after),
        )  # fmt: skip
        return {"result": "ok"}

    return app


if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Docker Desktop forwards host.docker.internal to the loopback address of the host.
    uvicorn.run(create_app(WebhookSettings()), host="127.0.0.1", port=8177, log_level="warning")
