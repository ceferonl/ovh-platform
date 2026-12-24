# SPDX-License-Identifier: MPL-2.0
"""Zitadel setup of the catalog spike and a sign-in without a browser."""

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from pydantic import BaseModel, JsonValue, SecretStr

logger = logging.getLogger(__name__)

ZITADEL_URL = "http://zitadel:8080"
ADMIN_PAT = Path("/zitadel-pat/admin.pat")
LOGIN_CLIENT_PAT = Path("/zitadel-pat/login-client.pat")
PROJECT = "catalog-spike"
EMAIL_DOMAIN = "catalog-spike.invalid"
ROLES_CLAIM = "urn:zitadel:iam:org:project:roles"
LOGIN_HOST = "login.invalid"
REDIRECT_URIS = {
    "openmetadata": "http://openmetadata:8585/callback",
    "datahub": "http://datahub-frontend:9002/callback/oidc",
}
# Environment prefix of each person, and the role that the person gets.
PEOPLE = {"STEWARD": "catalog-steward", "READER": "catalog-reader", "ADMIN": "catalog-admin"}
MAX_REDIRECTS = 15
TIMEOUT = 30.0


class Credentials(BaseModel):
    """User name and password of one person."""

    username: str
    password: SecretStr


def auth_request_id(location: str) -> str:
    """Return the ``authRequest`` value of the redirect to the login page.

    Raises:
        ValueError: If the URL has no ``authRequest`` parameter.
    """
    parts = urlsplit(location)
    values = parse_qs(parts.query).get("authRequest")
    if not values:
        msg = f"no authRequest in redirect to {parts.scheme}://{parts.netloc}{parts.path}"
        raise ValueError(msg)
    return values[0]


def role_keys(claims: Mapping[str, JsonValue]) -> list[str]:
    """Return the sorted role keys of the Zitadel roles claim, or an empty list."""
    roles = claims.get(ROLES_CLAIM)
    return sorted(roles) if isinstance(roles, dict) else []


def read_credentials(person: str) -> Credentials:
    """Read the user name and password of a person from the environment.

    Raises:
        KeyError: If a variable is missing.
    """
    return Credentials(
        username=os.environ[f"CATALOG_SPIKE_{person}_USER"],
        password=SecretStr(os.environ[f"CATALOG_SPIKE_{person}_PASSWORD"]),
    )


def call(client: httpx.Client, method: str, path: str, body: Mapping[str, object]) -> dict[str, JsonValue]:
    """Call the Zitadel API and return the JSON body.

    Raises:
        RuntimeError: On an HTTP error. The message holds the status and the path only.
    """
    response = client.request(method, f"{ZITADEL_URL}{path}", json=body)
    if response.is_error:
        msg = f"Zitadel {method} {path}: HTTP {response.status_code}"
        raise RuntimeError(msg)
    return response.json() if response.content else {}


def setup_zitadel(catalog: str) -> tuple[str, str]:
    """Create the project, roles, people and OIDC app of the spike in Zitadel.

    Args:
        catalog: ``openmetadata`` or ``datahub``. It sets the redirect URI of the app.

    Returns:
        The client id and the client secret of the app.

    Raises:
        ValueError: If the catalog is unknown.
        RuntimeError: If a Zitadel call fails.
    """
    if catalog not in REDIRECT_URIS:
        msg = f"unknown catalog {catalog!r}"
        raise ValueError(msg)
    headers = {"Authorization": f"Bearer {ADMIN_PAT.read_text().strip()}"}
    with httpx.Client(headers=headers, timeout=TIMEOUT) as client:
        project = str(
            call(client, "POST", "/management/v1/projects", {"name": PROJECT, "projectRoleAssertion": True})["id"]
        )
        for role in PEOPLE.values():
            call(client, "POST", f"/management/v1/projects/{project}/roles", {"roleKey": role, "displayName": role})
        for person, role in PEOPLE.items():
            user = read_credentials(person)
            created = call(
                client,
                "POST",
                "/v2/users/human",
                {
                    "username": user.username,
                    "profile": {"givenName": user.username, "familyName": "Spike"},
                    "email": {"email": f"{user.username}@{EMAIL_DOMAIN}", "isVerified": True},
                    "password": {"password": user.password.get_secret_value(), "changeRequired": False},
                },
            )
            call(
                client,
                "POST",
                f"/management/v1/users/{created['userId']}/grants",
                {"projectId": project, "roleKeys": [role]},
            )
        app = call(
            client,
            "POST",
            f"/management/v1/projects/{project}/apps/oidc",
            {
                "name": catalog,
                "redirectUris": [REDIRECT_URIS[catalog]],
                "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"],
                "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"],
                "appType": "OIDC_APP_TYPE_WEB",
                "authMethodType": "OIDC_AUTH_METHOD_TYPE_BASIC",
                "accessTokenType": "OIDC_TOKEN_TYPE_JWT",
                "devMode": True,
                "accessTokenRoleAssertion": True,
                "idTokenRoleAssertion": True,
                "idTokenUserinfoAssertion": True,
            },
        )
    logger.info("Zitadel project %s ready for %s", PROJECT, catalog)
    return str(app["clientId"]), str(app["clientSecret"])


def follow_redirects(client: httpx.Client, url: str) -> httpx.Response:
    """Follow redirects until a response is not a redirect, or the next URL is the login page or has a fragment.

    A browser keeps a fragment to itself, so a redirect with a fragment ends the server side of the sign-in.

    Raises:
        RuntimeError: If there are too many redirects.
    """
    for _ in range(MAX_REDIRECTS):
        response = client.get(url, follow_redirects=False)
        location = response.headers.get("location")
        if not response.is_redirect or location is None:
            return response
        url = urljoin(str(response.url), location)
        if urlsplit(url).hostname == LOGIN_HOST or urlsplit(url).fragment:
            return response
    msg = f"more than {MAX_REDIRECTS} redirects"
    raise RuntimeError(msg)


def browser_login(client: httpx.Client, start_url: str, user: Credentials, login_token: SecretStr) -> httpx.Response:
    """Sign in through the OIDC code flow without a browser.

    The client keeps the cookies. Zitadel redirects to a login page URL that the function never requests.
    The function makes the session with the login client token and finishes the auth request itself.

    Args:
        client: HTTP client that does not follow redirects by itself and keeps cookies.
        start_url: URL of the catalog that starts the sign-in.
        user: Person that signs in.
        login_token: PAT of the Zitadel login client.

    Returns:
        The last response, after the callback of the catalog.

    Raises:
        RuntimeError: If Zitadel refuses a call or the sign-in does not reach the login page.
    """
    redirect = follow_redirects(client, start_url)
    location = urljoin(str(redirect.url), redirect.headers.get("location", ""))
    if urlsplit(location).hostname != LOGIN_HOST:
        msg = f"sign-in did not reach the login page, last status {redirect.status_code}"
        raise RuntimeError(msg)
    request_id = auth_request_id(location)
    headers = {"Authorization": f"Bearer {login_token.get_secret_value()}"}
    session = client.post(
        f"{ZITADEL_URL}/v2/sessions",
        headers=headers,
        json={
            "checks": {
                "user": {"loginName": user.username},
                "password": {"password": user.password.get_secret_value()},
            }
        },
    )
    if session.is_error:
        msg = f"Zitadel POST /v2/sessions for {user.username}: HTTP {session.status_code}"
        raise RuntimeError(msg)
    finished = client.post(
        f"{ZITADEL_URL}/v2/oidc/auth_requests/{request_id}",
        headers=headers,
        json={"session": {"sessionId": session.json()["sessionId"], "sessionToken": session.json()["sessionToken"]}},
    )
    if finished.is_error:
        msg = f"Zitadel POST /v2/oidc/auth_requests: HTTP {finished.status_code}"
        raise RuntimeError(msg)
    return follow_redirects(client, finished.json()["callbackUrl"])
