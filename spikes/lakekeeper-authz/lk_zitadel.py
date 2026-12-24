# SPDX-License-Identifier: MPL-2.0
"""Project, roles and machine accounts of the Lakekeeper authorization spike (#389) in Zitadel."""

import base64
import logging
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path

import lk_http
import lk_results

logger = logging.getLogger(__name__)

ZITADEL_URL = "http://zitadel:8080"
ADMIN_PAT = Path("/zitadel-pat/admin.pat")
PROJECT = "lakekeeper-spike"
ROLES = ("lezer", "schrijver")
TEXT_EQUALS = "TEXT_QUERY_METHOD_EQUALS"
TOKEN_TRIES = 20
TOKEN_WAIT = 0.5


@dataclass(frozen=True)
class Account:
    """A machine user that logs in with client credentials.

    Attributes:
        name: The user name.
        client_id: The client id.
        client_secret: The client secret.
        subject: The ``sub`` claim of its tokens.
    """

    name: str
    client_id: str
    client_secret: str = field(repr=False)
    subject: str


def scope(project: str) -> str:
    """Return the scope that asks for the audience of the project and for the roles."""
    return f"openid urn:zitadel:iam:org:project:id:{project}:aud urn:zitadel:iam:org:projects:roles"


def role_claim(project: str) -> str:
    """Return the name of the claim that holds the roles of the project in a client credentials token."""
    return f"urn:zitadel:iam:org:project:{project}:roles"


def token(account: Account, scope: str) -> lk_http.Reply:
    """Ask a token with the client credentials grant.

    Args:
        account: The account that logs in.
        scope: The scope of the token.

    Returns:
        The answer of the token endpoint.
    """
    pair = f"{urllib.parse.quote(account.client_id)}:{urllib.parse.quote(account.client_secret)}"
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        f"{ZITADEL_URL}/oauth/v2/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": scope}).encode(),
        headers={
            "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    return lk_http.send(request)


def first_token(account: Account, scope: str) -> lk_http.Reply:
    """Ask the first token with a new secret, and try again while Zitadel does not know the secret yet.

    Args:
        account: The account with the new secret.
        scope: The scope of the token.

    Returns:
        The first successful answer, or the last answer after ``TOKEN_TRIES`` tries.
    """
    reply = token(account, scope)
    for _ in range(TOKEN_TRIES - 1):
        if reply.ok:
            break
        time.sleep(TOKEN_WAIT)
        reply = token(account, scope)
    return reply


def access_token(account: Account, scope: str) -> str:
    """Return an access token of an account.

    Args:
        account: The account that logs in.
        scope: The scope of the token.

    Returns:
        The JWT.

    Raises:
        RuntimeError: Zitadel gives no token.
    """
    reply = lk_http.checked(first_token(account, scope), f"Zitadel token of {account.name}")
    return str(reply["access_token"])


def _admin(method: str, path: str, body: dict[str, object]) -> dict[str, object]:
    """Call the management API with the PAT of the spike admin."""
    reply = lk_http.call(method, f"{ZITADEL_URL}{path}", ADMIN_PAT.read_text().strip(), body)
    return lk_http.checked(reply, f"Zitadel {method} {path}")


def _search(path: str, queries: list[dict[str, object]]) -> list[dict[str, object]]:
    """Return the results of a search in the management API."""
    return lk_http.objects(_admin("POST", path, {"queries": queries}).get("result"))


def ensure_project() -> str:
    """Return the id of the spike project, and create the project and its roles when they are missing."""
    found = _search("/management/v1/projects/_search", [{"nameQuery": {"name": PROJECT, "method": TEXT_EQUALS}}])
    if found:
        project = str(found[0]["id"])
    else:
        body: dict[str, object] = {"name": PROJECT, "projectRoleAssertion": True}
        project = str(_admin("POST", "/management/v1/projects", body)["id"])
        logger.info("created Zitadel project %s", PROJECT)
    known = {entry.get("key") for entry in _search(f"/management/v1/projects/{project}/roles/_search", [])}
    for role in ROLES:
        if role not in known:
            _admin("POST", f"/management/v1/projects/{project}/roles", {"roleKey": role, "displayName": role})
    return project


def _ensure_user(name: str) -> str:
    """Return the id of a machine user with JWT access tokens, and create it when it is missing."""
    found = _search("/management/v1/users/_search", [{"userNameQuery": {"userName": name, "method": TEXT_EQUALS}}])
    if found:
        return str(found[0]["id"])
    body: dict[str, object] = {"userName": name, "name": name, "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
    return str(_admin("POST", "/management/v1/users/machine", body)["userId"])


def _ensure_grant(project: str, user: str, role: str) -> None:
    """Give a user a role of the project, when the user has no grant on the project yet."""
    # Does not compare role keys: an existing grant with another role stays as it is.
    queries: list[dict[str, object]] = [{"userIdQuery": {"userId": user}}, {"projectIdQuery": {"projectId": project}}]
    if not _search("/management/v1/users/grants/_search", queries):
        _admin("POST", f"/management/v1/users/{user}/grants", {"projectId": project, "roleKeys": [role]})


def ensure_account(project: str, name: str, role: str | None) -> Account:
    """Create the machine user when it is missing, and give it a new client secret.

    Args:
        project: The id of the spike project.
        name: The user name.
        role: A role of the project, or None for an account without role.

    Returns:
        The account with its new secret.

    Raises:
        RuntimeError: Zitadel refuses a call or gives no token.
    """
    user = _ensure_user(name)
    if role is not None:
        _ensure_grant(project, user, role)
    secret = _admin("PUT", f"/management/v1/users/{user}/secret", {})
    account = Account(name, str(secret["clientId"]), str(secret["clientSecret"]), subject="")
    claims = lk_results.jwt_claims(access_token(account, scope(project)))
    return replace(account, subject=str(claims["sub"]))
