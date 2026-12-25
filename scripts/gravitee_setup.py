# SPDX-License-Identifier: MPL-2.0
"""Set up the OEAPI in Gravitee APIM for pad D of the platform.

The one-shot Compose service gravitee-setup and the image
``gravitee-setup`` run this script with the standard library only. It sets up the OEAPI in every version of
``VERSIONS``, each with its own context path, plan, documentation page and
subscription. Each run is idempotent: it creates what is missing and
updates the plan, the documentation page, the deployment and the portal
settings.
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
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import NamedTuple

logger = logging.getLogger(__name__)

type Json = dict[str, object]

UPSTREAM = "http://api:8000"
OEAPI_PREFIXES = ("/persons", "/organisations")
PLAN_NAME = "JWT Zitadel"
CONSUMER_CLIENT_IDS = ("demo-client", "uc3-camel")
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
    upstream: str


class Retirement(NamedTuple):
    """The dates on which an API version is deprecated and removed."""

    deprecated_at: datetime
    sunset_at: datetime


class ApiVersion(NamedTuple):
    """One published version of the OEAPI on the gateway."""

    name: str
    context_path: str
    api_version: str
    page_name: str
    description: str
    retirement: Retirement | None


V1 = ApiVersion(
    "OEAPI",
    "/oeapi",
    "1",
    "OEAPI",
    "OEAPI-router van het platform, versie 1 (uitgefaseerd)",
    Retirement(datetime(2026, 12, 22, tzinfo=UTC), datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC)),
)
V2 = ApiVersion("OEAPI v2", "/v2/oeapi", "2", "OEAPI v2", "OEAPI-router van het platform, versie 2", None)
VERSIONS: tuple[ApiVersion, ...] = (V1, V2)


def gateway_url(domain: str) -> str:
    """Return the public URL of the gateway of the stack."""
    return f"https://gateway.{domain}"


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


def deprecation_headers(retirement: Retirement) -> list[Json]:
    """Return the Deprecation (RFC 9745) and Sunset (RFC 8594) headers of a retirement."""
    return [
        {"name": "Deprecation", "value": f"@{int(retirement.deprecated_at.timestamp())}"},
        {"name": "Sunset", "value": format_datetime(retirement.sunset_at, usegmt=True)},
    ]


def version_spec(spec: Json, version: ApiVersion, domain: str) -> Json:
    """Return the OEAPI document of one version, pointed at its gateway path.

    Args:
        spec: The OpenAPI document of the router.
        version: The version to document.
        domain: The domain of the stack.

    Returns:
        A new document. A version with a retirement has every operation marked deprecated.
    """
    result = oeapi_spec(spec, gateway_url(domain) + version.context_path)
    info = spec.get("info")
    result["info"] = {**(info if isinstance(info, dict) else {}), "version": version.api_version}
    if version.retirement is not None:
        paths = result["paths"]
        if isinstance(paths, dict):
            result["paths"] = {
                path: {method: {**op, "deprecated": True} for method, op in item.items()}
                for path, item in paths.items()
            }
    return result


def api_definition(version: ApiVersion, upstream: str) -> Json:
    """Return the v4 proxy API of one version that sends its context path to the router at ``upstream``."""
    return {
        "name": version.name,
        "apiVersion": version.api_version,
        "definitionVersion": "V4",
        "type": "PROXY",
        "description": version.description,
        "listeners": [
            {"type": "HTTP", "paths": [{"path": version.context_path}], "entrypoints": [{"type": "http-proxy"}]}
        ],
        "endpointGroups": [
            {
                "name": "default",
                "type": "http-proxy",
                "endpoints": [{"name": "router", "type": "http-proxy", "configuration": {"target": upstream}}],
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


def jwt_plan(jwks_url: str, retirement: Retirement | None) -> Json:
    """Return the JWT plan with the Zitadel keys and a rate limit per subscription.

    Args:
        jwks_url: The JWKS endpoint of Zitadel.
        retirement: The retirement of the version, or None. A retirement adds the response headers.

    Returns:
        The plan body for the management API.
    """
    response: list[Json] = []
    if retirement is not None:
        headers = {"addHeaders": deprecation_headers(retirement), "removeHeaders": [], "whitelistHeaders": []}
        response = [{"name": "Deprecation", "enabled": True, "policy": "transform-headers", "configuration": headers}]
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
                "response": response,
            }
        ],
    }


def swagger_page(spec: Json, name: str) -> Json:
    """Return the public SWAGGER page with the OpenAPI document as content."""
    return {"type": "SWAGGER", "name": name, "content": json.dumps(spec), "visibility": "PUBLIC"}


def publish_body(api: Json, version: ApiVersion) -> Json:
    """Return the update body that publishes the API in the portal.

    Args:
        api: The API as the management API returns it.
        version: The version the API must have.

    Returns:
        The API without its read-only fields, set to PUBLISHED and PUBLIC,
        with the API version and description of the version.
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
    return {
        **body,
        "lifecycleState": "PUBLISHED",
        "visibility": "PUBLIC",
        "apiVersion": version.api_version,
        "description": version.description,
    }


def needs_publish(api: Json, version: ApiVersion) -> bool:
    """Return True when the API is not yet published, public and of this version."""
    return (
        api.get("lifecycleState") != "PUBLISHED"
        or api.get("visibility") != "PUBLIC"
        or api.get("apiVersion") != version.api_version
        or api.get("description") != version.description
    )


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


MGMT_V2 = "/management/v2/environments/DEFAULT"
MGMT_V1 = "/management/organizations/DEFAULT/environments/DEFAULT"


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


def ensure_api(client: Gravitee, version: ApiVersion, upstream: str) -> str:
    """Return the ID of the API of this version, created when it is missing."""
    found = find_by_name(_data(client.call("GET", f"{MGMT_V2}/apis?perPage={PAGE_SIZE}")), version.name)
    if found is not None:
        return str(found["id"])
    created = client.call("POST", f"{MGMT_V2}/apis", api_definition(version, upstream))
    logger.info("Created the API %s.", version.name)
    return str(created["id"])


def ensure_plan(client: Gravitee, api_id: str, wanted: Json) -> str:
    """Create or update the JWT plan, publish it and return its ID."""
    plans = _data(client.call("GET", f"{MGMT_V2}/apis/{api_id}/plans?statuses=STAGING,PUBLISHED&perPage={PAGE_SIZE}"))
    found = find_by_name(plans, PLAN_NAME)
    if found is None:
        plan_id = str(client.call("POST", f"{MGMT_V2}/apis/{api_id}/plans", wanted)["id"])
        logger.info("Created the plan %s.", PLAN_NAME)
    else:
        plan_id = str(found["id"])
        update = {key: wanted[key] for key in ("name", "definitionVersion", "validation", "security", "flows")}
        client.call("PUT", f"{MGMT_V2}/apis/{api_id}/plans/{plan_id}", update)
    if found is None or found.get("status") != "PUBLISHED":
        client.call("POST", f"{MGMT_V2}/apis/{api_id}/plans/{plan_id}/_publish", {})
    return plan_id


def ensure_page(client: Gravitee, api_id: str, wanted: Json) -> None:
    """Create or update the SWAGGER page and publish it."""
    pages = client.call("GET", f"{MGMT_V2}/apis/{api_id}/pages").get("pages", [])
    found = find_by_name(
        [p for p in pages if isinstance(p, dict)] if isinstance(pages, list) else [], str(wanted["name"])
    )
    if found is None:
        page_id = str(client.call("POST", f"{MGMT_V2}/apis/{api_id}/pages", wanted)["id"])
    else:
        page_id = str(found["id"])
        client.call("PUT", f"{MGMT_V2}/apis/{api_id}/pages/{page_id}", {**wanted, "order": found.get("order", 0)})
    if found is None or not found.get("published"):
        client.call("POST", f"{MGMT_V2}/apis/{api_id}/pages/{page_id}/_publish", {})


def ensure_published(client: Gravitee, api_id: str, version: ApiVersion) -> None:
    """Publish the API in the portal, start it and deploy the current definition."""
    api = client.call("GET", f"{MGMT_V2}/apis/{api_id}")
    if needs_publish(api, version):
        client.call("PUT", f"{MGMT_V2}/apis/{api_id}", publish_body(api, version))
    if api.get("state") != "STARTED":
        client.call("POST", f"{MGMT_V2}/apis/{api_id}/_start", {})
    client.call("POST", f"{MGMT_V2}/apis/{api_id}/deployments", {"deploymentLabel": "gravitee-setup"})


def ensure_subscription(client: Gravitee, api_id: str, plan_id: str, client_id: str) -> None:
    """Create the application of one consumer and subscribe it to the plan."""
    apps = client.call("GET", f"{MGMT_V1}/applications/_paged?query={client_id}&size={PAGE_SIZE}")
    found = find_by_name(_data(apps), client_id)
    if found is None:
        body: Json = {
            "name": client_id,
            "description": "Zitadel-serviceaccount met de rol hr-reader",
            "settings": {"app": {"client_id": client_id}},
        }
        app_id = str(client.call("POST", f"{MGMT_V1}/applications", body)["id"])
        logger.info("Created the application %s.", client_id)
    else:
        app_id = str(found["id"])
    query = f"applicationIds={app_id}&planIds={plan_id}&statuses=ACCEPTED,PENDING,PAUSED"
    if not _data(client.call("GET", f"{MGMT_V2}/apis/{api_id}/subscriptions?{query}")):
        client.call("POST", f"{MGMT_V2}/apis/{api_id}/subscriptions", {"applicationId": app_id, "planId": plan_id})
        logger.info("Subscribed %s to %s.", client_id, PLAN_NAME)


def remove_renamed_applications(client: Gravitee, client_ids: tuple[str, ...]) -> None:
    """Delete every application whose name has a prefix before a consumer name.

    Args:
        client: The client of the management API.
        client_ids: The names of the consumers.

    Raises:
        GraviteeError: If the management API answers with an error status.
    """
    suffixes = tuple(f"-{client_id}" for client_id in client_ids)
    apps = client.call("GET", f"{MGMT_V1}/applications/_paged?status=ACTIVE&size={PAGE_SIZE}")
    for app in _data(apps):
        if str(app.get("name")).endswith(suffixes):
            client.call("DELETE", f"{MGMT_V1}/applications/{app['id']}")
            logger.info("Removed the application %s.", app["name"])


def portal_settings(domain: str) -> Json:
    """Return the portal settings of the stack.

    Args:
        domain: The domain of the stack.

    Returns:
        The settings body that turns off self-registration, sets the gateway as
        the entrypoint of every API and turns off category mode, so that the
        catalog opens on the list of all APIs.
    """
    return {
        "portal": {
            "entrypoint": gateway_url(domain),
            "userCreation": {"enabled": False},
            "apis": {"categoryMode": {"enabled": False}},
        }
    }


def configure_portal(client: Gravitee, domain: str) -> None:
    """Write the portal settings of the stack."""
    client.call("POST", f"{MGMT_V1}/settings", portal_settings(domain))


def fetch_spec(url: str) -> Json:
    """Fetch the OpenAPI document of the router from an HTTP or file URL."""
    with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310
        return json.loads(response.read().decode())


def run(settings: Settings) -> None:
    """Set up every version of the OEAPI with its plan, page and the consumer subscription."""
    client = Gravitee(settings.management_url, settings.admin_password)
    retry(lambda: client.call("GET", f"{MGMT_V2}/apis?perPage=1"), "The management API")
    router_spec = retry(lambda: fetch_spec(settings.spec_url), "The OEAPI router")
    jwks_url = f"https://auth.{settings.domain}/oauth/v2/keys"
    for version in VERSIONS:
        api_id = ensure_api(client, version, settings.upstream)
        plan_id = ensure_plan(client, api_id, jwt_plan(jwks_url, version.retirement))
        ensure_page(
            client, api_id, swagger_page(version_spec(router_spec, version, settings.domain), version.page_name)
        )
        ensure_published(client, api_id, version)
        for client_id in CONSUMER_CLIENT_IDS:
            ensure_subscription(client, api_id, plan_id, client_id)
        logger.info("The %s is published on the gateway and in the portal.", version.name)
    remove_renamed_applications(client, CONSUMER_CLIENT_IDS)
    configure_portal(client, settings.domain)


def main() -> int:
    """Read the settings from the environment and run the setup."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    upstream = os.environ.get("GRAVITEE_UPSTREAM", UPSTREAM)
    settings = Settings(
        management_url=os.environ.get("GRAVITEE_MANAGEMENT_URL", "http://gravitee-management-api:8083"),
        admin_password=os.environ["GRAVITEE_ADMIN_PASSWORD"],
        spec_url=os.environ.get("OEAPI_SPEC_URL", f"{upstream}/openapi.json"),
        domain=os.environ["SRDP_DOMAIN"],
        upstream=upstream,
    )
    try:
        run(settings)
    except (GraviteeError, TimeoutError, ValueError) as err:
        logger.error("Gravitee setup failed: %s", err)  # noqa: TRY400
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
