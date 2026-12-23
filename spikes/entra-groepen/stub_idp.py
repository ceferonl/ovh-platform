# SPDX-License-Identifier: MPL-2.0
"""Stub OIDC provider of spike #167 that signs id_tokens with a groups claim, as Entra ID does.

It logs in the user of ``login`` in ``state.json`` without a password, so it must only run on a developer machine.
"""

import json
import secrets
import time
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, Header, HTTPException
from fastapi.responses import RedirectResponse
from jwt.algorithms import RSAAlgorithm

ISSUER = "https://idp.spike167.localhost:8443"
STATE = Path(__file__).resolve().parents[2] / ".data" / "entra-spike" / "stub-state.json"
MAX_GROUPS_IN_JWT = 200
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
codes: dict[str, tuple[str, str, str]] = {}
tokens: dict[str, str] = {}
app = FastAPI()


def read_state() -> dict:
    """Read which user logs in and the groups of each user."""
    return json.loads(STATE.read_text())


def profile(user: str) -> dict[str, object]:
    """Standard claims of a stub user."""
    mail = f"{user}@stub.example"
    return {
        "sub": f"stub-{user}", "name": user, "given_name": user, "family_name": "Stub",
        "preferred_username": mail, "email": mail, "email_verified": True,
    }  # fmt: skip


def group_claims(user: str) -> dict[str, object]:
    """The groups claim, or the overage claims of Entra ID above 200 groups."""
    groups = read_state()["groups"].get(user, [])
    if len(groups) <= MAX_GROUPS_IN_JWT:
        return {"groups": groups} if groups else {}
    endpoint = f"https://graph.microsoft.com/v1.0/users/{user}/getMemberObjects"
    return {"_claim_names": {"groups": "src1"}, "_claim_sources": {"src1": {"endpoint": endpoint}}}


@app.get("/.well-known/openid-configuration")
def discovery() -> dict[str, object]:
    """OIDC discovery document."""
    return {
        "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize", "token_endpoint": f"{ISSUER}/token",
        "userinfo_endpoint": f"{ISSUER}/userinfo", "jwks_uri": f"{ISSUER}/keys",
        "response_types_supported": ["code"], "subject_types_supported": ["pairwise"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }  # fmt: skip


@app.get("/keys")
def keys() -> dict[str, object]:
    """Public signing key."""
    jwk = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
    return {"keys": [{**jwk, "kid": "stub", "use": "sig", "alg": "RS256"}]}


@app.get("/authorize")
def authorize(client_id: str, redirect_uri: str, state: str, nonce: str = "") -> RedirectResponse:
    """Log in the configured user, or refuse a disabled one as Entra ID does."""
    current = read_state()
    if current["login"] in current.get("disabled", []):
        query = {"error": "access_denied", "error_description": "AADSTS50057: account is disabled", "state": state}
        return RedirectResponse(f"{redirect_uri}?{urlencode(query)}", 302)
    code = secrets.token_urlsafe(16)
    codes[code] = (current["login"], client_id, nonce)
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}", 302)


@app.post("/token")
def token(code: Annotated[str, Form()]) -> dict[str, object]:
    """Exchange a code for tokens."""
    if code not in codes:
        raise HTTPException(400, "invalid_grant")
    user, client_id, nonce = codes.pop(code)
    now = int(time.time())
    claims = {**profile(user), **group_claims(user), "iss": ISSUER, "aud": client_id, "iat": now, "exp": now + 3600}
    if nonce:
        claims["nonce"] = nonce
    access = secrets.token_urlsafe(16)
    tokens[access] = user
    id_token = jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "stub"})
    return {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "id_token": id_token}


@app.get("/userinfo")
def userinfo(authorization: Annotated[str, Header()]) -> dict[str, object]:
    """Profile without groups, as Entra ID returns it."""
    return profile(tokens[authorization.removeprefix("Bearer ")])


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8168, log_level="warning")
