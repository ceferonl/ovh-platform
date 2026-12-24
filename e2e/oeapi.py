"""Validate HTTP responses against the pinned OEAPI v6 specification."""

import json
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml
from openapi_core import Config, OpenAPI
from openapi_core.exceptions import OpenAPIError
from openapi_core.testing import MockRequest, MockResponse
from openapi_core.validation.exceptions import ValidationError
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.setup.local_secrets import HHS_ACCOUNTS, HHS_ACCOUNTS_FILE, env_value

OEAPI_SPEC_PATH = Path(__file__).parents[1] / "docs" / "reference" / "oeapi-v6" / "source" / "spec.yaml"
OEAPI_MEDIA_TYPE = "application/vnd.oeapi+json"
PROBLEM_MEDIA_TYPE = "application/problem+json"
ENV_FILE_PATH = Path("deploy/docker/.env")
PROJECT_ID_KEY = "SRDP_PROJECT_ID"
HTTP_OK = 200
# The two OEAPI demo accounts lead HHS_ACCOUNTS; the accounts after them serve other clients, such as UC3.
OEAPI_ACCOUNTS = HHS_ACCOUNTS[:2]
ROLE_ACCOUNT = OEAPI_ACCOUNTS[0][0]
NO_ROLE_ACCOUNT = OEAPI_ACCOUNTS[1][0]
HTTP_TIMEOUT_SECONDS = 30
PAGE_SIZE = 100
TOKEN_SCOPE = "openid urn:zitadel:iam:org:project:id:{project_id}:aud urn:zitadel:iam:org:projects:roles"  # noqa: S105  # scope template, not a password


class OeapiContractError(AssertionError):
    """A response deviates from the OEAPI specification."""


def _json(value: bytes | str, **_params: str) -> object:
    """Deserialize a JSON body. A media type parameter such as `charset` is ignored.

    Args:
        value: Raw response body.
        **_params: Media type parameters.

    Returns:
        The decoded JSON value.
    """
    return json.loads(value)


def _describe_deviation(err: OpenAPIError) -> str:
    """Name the error class and the schema location of a validation error.

    Args:
        err: Error raised by openapi-core.

    Returns:
        A string without values from the request or the response.
    """
    if not isinstance(err, ValidationError):
        return type(err).__name__
    details = err.details
    locations = ["/".join(str(part) for part in error["path"]) or "<root>" for error in details["schema_errors"]]
    where = ", ".join(locations) or "<unknown>"
    return f"{details['error_type']} ({details['cause_type']}) at body path {where}"


class OeapiValidator:
    """Check an HTTP response against the OEAPI specification."""

    def __init__(self, openapi: OpenAPI) -> None:
        """Store the compiled specification.

        Args:
            openapi: OpenAPI object built from the OEAPI specification.
        """
        self._openapi = openapi

    def validate(self, request: httpx.Request, response: httpx.Response) -> None:
        """Validate a response against the operation of its request.

        Only method, URL, status, content type and body reach the validator,
        so request headers never appear in an error.

        Args:
            request: The request that produced the response.
            response: The response to validate.

        Raises:
            OeapiContractError: The response deviates from the specification.
        """
        url = urlsplit(str(request.url))
        mock_request = MockRequest(
            host_url=f"{url.scheme}://{url.netloc}",
            method=request.method,
            path=url.path,
        )
        mock_response = MockResponse(
            data=response.content,
            status_code=response.status_code,
            content_type=response.headers.get("content-type", ""),
        )
        try:
            self._openapi.validate_response(mock_request, mock_response)
        except OpenAPIError as err:
            msg = f"{request.method} {url.path} returned {response.status_code}: {_describe_deviation(err)}"
            raise OeapiContractError(msg) from err


def load_validator(base_url: str) -> OeapiValidator:
    """Build a validator for the OEAPI specification served at `base_url`.

    Args:
        base_url: Server URL that replaces the servers of the specification.

    Returns:
        A validator for responses of that server.
    """
    spec = yaml.safe_load(OEAPI_SPEC_PATH.read_text(encoding="utf-8"))
    spec["servers"] = [{"url": base_url}]
    config = Config(
        extra_media_type_deserializers={
            OEAPI_MEDIA_TYPE: _json,
            PROBLEM_MEDIA_TYPE: _json,
        },
    )
    openapi = OpenAPI.from_dict(spec, config=config, base_uri=OEAPI_SPEC_PATH.as_uri())
    return OeapiValidator(openapi)


def read_env_key(path: Path, key: str) -> str | None:
    """Read one key from a `KEY=value` file.

    Args:
        path: The file to read.
        key: The key to look up.

    Returns:
        The value of the key, or None when the file or the key is missing.
    """
    if not path.is_file():
        return None
    return env_value(path.read_text(encoding="utf-8"), key)


def project_id_or_env_file(value: str) -> str:
    """Give the project ID, or read it from the Compose env file when the value is empty.

    Args:
        value: The project ID from the environment.

    Returns:
        The project ID.

    Raises:
        ValueError: The value is empty and the env file has no project ID.
    """
    found = value or read_env_key(ENV_FILE_PATH, PROJECT_ID_KEY)
    if not found:
        msg = f"{PROJECT_ID_KEY} is not set and {ENV_FILE_PATH} has no {PROJECT_ID_KEY} line"
        raise ValueError(msg)
    return found


class DemoSettings(BaseSettings):
    """Settings of the demo-script run, read from the environment.

    Attributes:
        domain: Base domain of the stack.
        project_id: Zitadel project ID. Falls back to `deploy/docker/.env`.
        clients_file: File with the client ID and secret of both service accounts.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    domain: str
    project_id: str = Field(default="", validate_default=True)
    clients_file: Path = Field(
        default_factory=lambda: Path.home() / ".config/ovh-platform" / HHS_ACCOUNTS_FILE,
        validation_alias="HHS_DEMO_CLIENTS_FILE",
    )

    @field_validator("project_id", mode="before")
    @classmethod
    def _project_id_from_env_file(cls, value: str) -> str:
        """Use the project ID of the Compose env file when the variable is empty."""
        return project_id_or_env_file(value)

    @property
    def api_url(self) -> str:
        """Base URL of the OEAPI."""
        return f"https://api.{self.domain}"

    @property
    def token_url(self) -> str:
        """URL of the Zitadel token endpoint."""
        return f"https://auth.{self.domain}/oauth/v2/token"


class ServiceAccount(BaseModel):
    """A Zitadel service account with a client secret."""

    name: str
    client_id: str
    client_secret: SecretStr


def load_accounts(path: Path) -> tuple[ServiceAccount, ServiceAccount]:
    """Read both OEAPI demo accounts from the secrets file.

    Args:
        path: The secrets file with `KEY=value` lines.

    Returns:
        The account with the role and the account without a role.

    Raises:
        ValueError: The file or a key is missing. The message holds no value.
    """
    if not path.is_file():
        msg = f"secrets file {path} not found"
        raise ValueError(msg)
    accounts: list[ServiceAccount] = []
    for name, suffix, _with_role in OEAPI_ACCOUNTS:
        values: list[str] = []
        for key in (f"CLIENT_ID_{suffix}", f"CLIENT_SECRET_{suffix}"):
            value = read_env_key(path, key)
            if not value:
                msg = f"key {key} missing in {path}"
                raise ValueError(msg)
            values.append(value)
        accounts.append(ServiceAccount(name=name, client_id=values[0], client_secret=SecretStr(values[1])))
    return accounts[0], accounts[1]


def fetch_token(client: httpx.Client, settings: DemoSettings, account: ServiceAccount) -> SecretStr:
    """Request an access token with the client credentials grant.

    Args:
        client: HTTP client for the token endpoint.
        settings: Settings with the token URL and the project ID.
        account: The service account that asks for the token.

    Returns:
        The access token.

    Raises:
        AssertionError: The endpoint did not return status 200. The message names only the account and the status.
    """
    response = client.post(
        settings.token_url,
        data={
            "grant_type": "client_credentials",
            "scope": TOKEN_SCOPE.format(project_id=settings.project_id),
        },
        auth=(account.client_id, account.client_secret.get_secret_value()),
    )
    if response.status_code != HTTP_OK:
        msg = f"token request of {account.name} returned {response.status_code}"
        raise AssertionError(msg)
    return SecretStr(response.json()["access_token"])


def demo_http_client() -> httpx.Client:
    """Build an HTTP client that connects over IPv4 and follows no redirects.

    Returns:
        The HTTP client.
    """
    # Bind to IPv4 so that `localhost` does not resolve to `::1`. This opens no listener.
    transport = httpx.HTTPTransport(local_address="0.0.0.0")  # noqa: S104
    return httpx.Client(transport=transport, timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False)


class OeapiClient:
    """Call the OEAPI and validate every response."""

    def __init__(self, http: httpx.Client, validator: OeapiValidator, base_url: str) -> None:
        """Store the collaborators.

        Args:
            http: HTTP client that follows no redirects.
            validator: Validator for the responses.
            base_url: Base URL of the OEAPI.
        """
        self._http = http
        self._validator = validator
        self._base_url = base_url

    def get(self, path: str, token: SecretStr | None, params: Mapping[str, str] | None = None) -> httpx.Response:
        """Send a GET request and validate the response.

        Args:
            path: Path below the base URL.
            token: Bearer token, or None for an anonymous request.
            params: Query parameters.

        Returns:
            The validated response.

        Raises:
            OeapiContractError: The response deviates from the specification.
        """
        headers = {"Authorization": f"Bearer {token.get_secret_value()}"} if token is not None else {}
        request = self._http.build_request("GET", f"{self._base_url}{path}", params=params, headers=headers)
        response = self._http.send(request, follow_redirects=False)
        self._validator.validate(request, response)
        return response

    def collect(self, path: str, token: SecretStr, params: Mapping[str, str]) -> list[Mapping[str, object]]:
        """Read every page of a list endpoint.

        Args:
            path: Path below the base URL.
            token: Bearer token.
            params: Query parameters besides the paging parameters.

        Returns:
            The items of all pages.
        """
        items: list[Mapping[str, object]] = []
        page_number = 1
        while True:
            page_params = {**params, "pageSize": str(PAGE_SIZE), "pageNumber": str(page_number)}
            body = self.get(path, token, page_params).json()
            items.extend(body["items"])
            if not body["hasNextPage"]:
                return items
            page_number += 1
