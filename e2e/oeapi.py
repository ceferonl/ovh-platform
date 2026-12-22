"""Validate HTTP responses against the pinned OEAPI v6 specification."""

import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml
from openapi_core import Config, OpenAPI
from openapi_core.exceptions import OpenAPIError
from openapi_core.testing import MockRequest, MockResponse
from openapi_core.validation.exceptions import ValidationError

OEAPI_SPEC_PATH = Path(__file__).parents[1] / "docs" / "reference" / "oeapi-v6" / "source" / "spec.yaml"
OEAPI_MEDIA_TYPE = "application/vnd.oeapi+json"
PROBLEM_MEDIA_TYPE = "application/problem+json"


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
