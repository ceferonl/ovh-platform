# SPDX-License-Identifier: MPL-2.0
"""Set up the OEAPI in Gravitee APIM for pad D of the HHs demo.

The one-shot Compose service gravitee-setup runs this script with the standard
library only. Each run is idempotent: it creates what is missing and updates
the plan, the documentation page and the deployment.
"""

import base64
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NamedTuple

logger = logging.getLogger(__name__)

type Json = dict[str, object]

API_NAME = "OEAPI"
CONTEXT_PATH = "/oeapi"
UPSTREAM = "http://api:8000"
OEAPI_PREFIXES = ("/persons", "/organisations")
PLAN_NAME = "JWT Zitadel"
PAGE_NAME = "OEAPI"
CONSUMER_CLIENT_ID = "hhs-demo-client"
RATE_LIMIT_PER_MINUTE = 60
READY_TIMEOUT_SECONDS = 300
READY_POLL_SECONDS = 5
HTTP_TIMEOUT_SECONDS = 30
PAGE_SIZE = 100


class Settings(NamedTuple):
    """The settings of one run, read once from the environment in ``main``."""

    management_url: str
    admin_password: str
    spec_url: str
    domain: str


def oeapi_spec(spec: Json, gateway_url: str) -> Json:
    """Keep only the OEAPI paths of an OpenAPI document and point it at the gateway.

    Args:
        spec: The OpenAPI document of the router.
        gateway_url: The public URL of the API on the gateway.

    Returns:
        A copy with the OEAPI paths only and ``servers`` set to the gateway.

    Raises:
        ValueError: If the document has no OEAPI path.
    """
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        msg = f"The OpenAPI document has no paths object: {type(paths).__name__}"
        raise ValueError(msg)  # noqa: TRY004
    kept = {path: item for path, item in paths.items() if path.startswith(OEAPI_PREFIXES)}
    if not kept:
        msg = f"The OpenAPI document has no path under {OEAPI_PREFIXES}"
        raise ValueError(msg)
    return {**spec, "paths": kept, "servers": [{"url": gateway_url}]}


def api_definition() -> Json:
    """Return the v4 proxy API that sends the context path to the router."""
    return {
        "name": API_NAME,
        "apiVersion": "6.0",
        "definitionVersion": "V4",
        "type": "PROXY",
        "description": "OEAPI-router van de HHs-demo",
        "listeners": [{"type": "HTTP", "paths": [{"path": CONTEXT_PATH}], "entrypoints": [{"type": "http-proxy"}]}],
        "endpointGroups": [
            {
                "name": "default",
                "type": "http-proxy",
                "endpoints": [{"name": "router", "type": "http-proxy", "configuration": {"target": UPSTREAM}}],
            }
        ],
    }


def oeapi_whitelist() -> list[Json]:
    """Return the resource filter that lets only the OEAPI paths through.

    The endpoint is the whole API app, whose platform paths have no own
    authorization, so the gateway refuses every other path.
    """
    return [
        {"pattern": pattern, "methods": ["GET"]} for prefix in OEAPI_PREFIXES for pattern in (prefix, f"{prefix}/**")
    ]


def jwt_plan(jwks_url: str) -> Json:
    """Return the JWT plan with the Zitadel keys and a rate limit per subscription.

    Args:
        jwks_url: The JWKS endpoint of Zitadel.

    Returns:
        The plan body for the management API.
    """
    return {
        "name": PLAN_NAME,
        "definitionVersion": "V4",
        "mode": "STANDARD",
        "validation": "AUTO",
        "security": {
            "type": "JWT",
            "configuration": {
                "signature": "RSA_RS256",
                "publicKeyResolver": "JWKS_URL",
                "resolverParameter": jwks_url,
                # A Zitadel token has no azp, and its aud is the project ID.
                "clientIdClaim": "client_id",
                "propagateAuthHeader": True,
            },
        },
        "flows": [
            {
                "name": "OEAPI",
                "enabled": True,
                "selectors": [{"type": "HTTP", "path": "/", "pathOperator": "STARTS_WITH"}],
                "request": [
                    {
                        "name": "OEAPI paths only",
                        "enabled": True,
                        "policy": "resource-filtering",
                        "configuration": {"whitelist": oeapi_whitelist(), "blacklist": []},
                    },
                    {
                        "name": "Rate limit",
                        "enabled": True,
                        "policy": "rate-limit",
                        "configuration": {
                            "rate": {"limit": RATE_LIMIT_PER_MINUTE, "periodTime": 1, "periodTimeUnit": "MINUTES"}
                        },
                    },
                ],
            }
        ],
    }


def swagger_page(spec: Json) -> Json:
    """Return the public SWAGGER page with the OpenAPI document as content."""
    return {"type": "SWAGGER", "name": PAGE_NAME, "content": json.dumps(spec), "visibility": "PUBLIC"}


def publish_body(api: Json) -> Json:
    """Return the update body that publishes the API in the portal.

    Args:
        api: The API as the management API returns it.

    Returns:
        The API without its read-only fields, set to PUBLISHED and PUBLIC.
    """
    read_only = {
        "id",
        "createdAt",
        "updatedAt",
        "deployedAt",
        "state",
        "primaryOwner",
        "_links",
        "links",
        "deploymentState",
        "workflowState",
        "originContext",
        "definitionContext",
    }
    body = {key: value for key, value in api.items() if key not in read_only}
    return {**body, "lifecycleState": "PUBLISHED", "visibility": "PUBLIC"}


def find_by_name(items: list[Json], name: str) -> Json | None:
    """Return the first item with this name, or None when there is none."""
    return next((item for item in items if item.get("name") == name), None)


class GraviteeError(RuntimeError):
    """The management API answered with an error status."""


class Gravitee:
    """A client for the management API of Gravitee, as the in-memory admin."""

    def __init__(self, base_url: str, password: str) -> None:
        """Store the base URL and the admin credentials."""
        self._base_url = base_url.rstrip("/")
        self._auth = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()

    def call(self, method: str, path: str, body: Json | None = None) -> Json:
        """Call the management API and return the JSON answer, or an empty object.

        Raises:
            GraviteeError: If the answer has an error status.
        """
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(  # noqa: S310
            self._base_url + path,
            data=data,
            method=method,
            headers={"Authorization": self._auth, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310
                text = response.read().decode()
        except urllib.error.HTTPError as err:
            msg = f"{method} {path}: {err.code} {err.read().decode()[:500]}"
            raise GraviteeError(msg) from err
        return json.loads(text) if text else {}


V2 = "/management/v2/environments/DEFAULT"
V1 = "/management/organizations/DEFAULT/environments/DEFAULT"


def retry[T](probe: Callable[[], T], what: str, sleep: Callable[[float], None] = time.sleep) -> T:
    """Call a probe until it succeeds and return its result.

    Args:
        probe: The call to repeat.
        what: The name of what the probe waits for, for the error message.
        sleep: The sleep function, replaced in tests.

    Raises:
        TimeoutError: If the probe still fails after the timeout.
    """
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while True:
        try:
            return probe()
        except (GraviteeError, OSError) as err:
            if time.monotonic() > deadline:
                msg = f"{what} did not answer within {READY_TIMEOUT_SECONDS} s: {err}"
                raise TimeoutError(msg) from err
            sleep(READY_POLL_SECONDS)


def _data(answer: Json) -> list[Json]:
    """Return the list under ``data`` of a paged answer."""
    data = answer.get("data", [])
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def ensure_api(client: Gravitee) -> str:
    """Return the ID of the OEAPI, created when it is missing."""
    found = find_by_name(_data(client.call("GET", f"{V2}/apis?perPage={PAGE_SIZE}")), API_NAME)
    if found is not None:
        return str(found["id"])
    created = client.call("POST", f"{V2}/apis", api_definition())
    logger.info("Created the API %s.", API_NAME)
    return str(created["id"])


def ensure_plan(client: Gravitee, api_id: str, jwks_url: str) -> str:
    """Create or update the JWT plan, publish it and return its ID."""
    wanted = jwt_plan(jwks_url)
    plans = _data(client.call("GET", f"{V2}/apis/{api_id}/plans?statuses=STAGING,PUBLISHED&perPage={PAGE_SIZE}"))
    found = find_by_name(plans, PLAN_NAME)
    if found is None:
        plan_id = str(client.call("POST", f"{V2}/apis/{api_id}/plans", wanted)["id"])
        logger.info("Created the plan %s.", PLAN_NAME)
    else:
        plan_id = str(found["id"])
        update = {key: wanted[key] for key in ("name", "definitionVersion", "validation", "security", "flows")}
        client.call("PUT", f"{V2}/apis/{api_id}/plans/{plan_id}", update)
    if found is None or found.get("status") != "PUBLISHED":
        client.call("POST", f"{V2}/apis/{api_id}/plans/{plan_id}/_publish", {})
    return plan_id


def ensure_page(client: Gravitee, api_id: str, spec: Json) -> None:
    """Create or update the SWAGGER page and publish it."""
    wanted = swagger_page(spec)
    pages = client.call("GET", f"{V2}/apis/{api_id}/pages").get("pages", [])
    found = find_by_name([p for p in pages if isinstance(p, dict)] if isinstance(pages, list) else [], PAGE_NAME)
    if found is None:
        page_id = str(client.call("POST", f"{V2}/apis/{api_id}/pages", wanted)["id"])
    else:
        page_id = str(found["id"])
        client.call("PUT", f"{V2}/apis/{api_id}/pages/{page_id}", {**wanted, "order": found.get("order", 0)})
    if found is None or not found.get("published"):
        client.call("POST", f"{V2}/apis/{api_id}/pages/{page_id}/_publish", {})


def ensure_published(client: Gravitee, api_id: str) -> None:
    """Publish the API in the portal, start it and deploy the current definition."""
    api = client.call("GET", f"{V2}/apis/{api_id}")
    if api.get("lifecycleState") != "PUBLISHED" or api.get("visibility") != "PUBLIC":
        client.call("PUT", f"{V2}/apis/{api_id}", publish_body(api))
    if api.get("state") != "STARTED":
        client.call("POST", f"{V2}/apis/{api_id}/_start", {})
    client.call("POST", f"{V2}/apis/{api_id}/deployments", {"deploymentLabel": "gravitee-setup"})


def ensure_subscription(client: Gravitee, api_id: str, plan_id: str) -> None:
    """Create the consumer application and subscribe it to the plan."""
    apps = client.call("GET", f"{V1}/applications/_paged?query={CONSUMER_CLIENT_ID}&size={PAGE_SIZE}")
    found = find_by_name(_data(apps), CONSUMER_CLIENT_ID)
    if found is None:
        body: Json = {
            "name": CONSUMER_CLIENT_ID,
            "description": "Zitadel-serviceaccount met de rol hr-reader",
            "settings": {"app": {"client_id": CONSUMER_CLIENT_ID}},
        }
        app_id = str(client.call("POST", f"{V1}/applications", body)["id"])
        logger.info("Created the application %s.", CONSUMER_CLIENT_ID)
    else:
        app_id = str(found["id"])
    query = f"applicationIds={app_id}&planIds={plan_id}&statuses=ACCEPTED,PENDING,PAUSED"
    if not _data(client.call("GET", f"{V2}/apis/{api_id}/subscriptions?{query}")):
        client.call("POST", f"{V2}/apis/{api_id}/subscriptions", {"applicationId": app_id, "planId": plan_id})
        logger.info("Subscribed %s to %s.", CONSUMER_CLIENT_ID, PLAN_NAME)


def disable_registration(client: Gravitee) -> None:
    """Turn off self-registration in the portal."""
    client.call("POST", f"{V1}/settings", {"portal": {"userCreation": {"enabled": False}}})


def fetch_spec(url: str) -> Json:
    """Fetch the OpenAPI document of the router."""
    with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.loads(response.read().decode())


def run(settings: Settings) -> None:
    """Set up the OEAPI, its plan, its page and the consumer subscription."""
    client = Gravitee(settings.management_url, settings.admin_password)
    retry(lambda: client.call("GET", f"{V2}/apis?perPage=1"), "The management API")
    router_spec = retry(lambda: fetch_spec(settings.spec_url), "The OEAPI router")
    spec = oeapi_spec(router_spec, f"https://gateway.{settings.domain}{CONTEXT_PATH}")
    api_id = ensure_api(client)
    plan_id = ensure_plan(client, api_id, f"https://auth.{settings.domain}/oauth/v2/keys")
    ensure_page(client, api_id, spec)
    ensure_published(client, api_id)
    ensure_subscription(client, api_id, plan_id)
    disable_registration(client)
    logger.info("The OEAPI is published on the gateway and in the portal.")


def main() -> int:
    """Read the settings from the environment and run the setup."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = Settings(
        management_url=os.environ.get("GRAVITEE_MANAGEMENT_URL", "http://gravitee-management-api:8083"),
        admin_password=os.environ["GRAVITEE_ADMIN_PASSWORD"],
        spec_url=os.environ.get("OEAPI_SPEC_URL", f"{UPSTREAM}/openapi.json"),
        domain=os.environ["SRDP_DOMAIN"],
    )
    try:
        run(settings)
    except (GraviteeError, TimeoutError, ValueError) as err:
        logger.error("Gravitee setup failed: %s", err)  # noqa: TRY400
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
