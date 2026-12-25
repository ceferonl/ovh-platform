# SPDX-License-Identifier: MPL-2.0
"""Copy the objects of the lake between buckets and wait for a new S3 key."""

from collections.abc import Callable, Iterable
from typing import Protocol, TypedDict, cast

from pydantic import BaseModel, ConfigDict

from srdp.setup import padc_lake

KEY_TIMEOUT = 300
KEY_INTERVAL = 10
NEW_KEY_CODES = frozenset({"SignatureDoesNotMatch", "NoSuchBucket", "InvalidAccessKeyId", "AccessDenied"})
REPORTED_KEYS = 5


class Store(Protocol):
    """A flat store of objects."""

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size of every object under a prefix."""
        ...

    def read(self, key: str) -> bytes:
        """Return the content of one object."""
        ...

    def write(self, key: str, body: bytes) -> None:
        """Store one object."""
        ...


class ObjectEntry(TypedDict):
    """One object in a listing."""

    Key: str
    Size: int


class Page(TypedDict, total=False):
    """One page of a ``list_objects_v2`` listing."""

    Contents: list[ObjectEntry]


class Paginator(Protocol):
    """The part of a boto3 paginator that the store uses."""

    def paginate(self, *, Bucket: str, Prefix: str) -> Iterable[Page]:  # noqa: N803
        """Yield the pages of one listing."""
        ...


class Body(Protocol):
    """The stream of a downloaded object."""

    def read(self) -> bytes:
        """Return the content."""
        ...


class GetResponse(TypedDict):
    """The response of ``get_object``."""

    Body: Body


class S3Client(Protocol):
    """The part of a boto3 S3 client that the store uses."""

    def get_paginator(self, operation_name: str) -> Paginator:
        """Return the paginator of a list operation."""
        ...

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Return one object."""
        ...

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> object:  # noqa: N803
        """Store one object."""
        ...


class S3Store:
    """A ``Store`` on one bucket."""

    def __init__(self, client: S3Client, bucket: str) -> None:
        """Store the client and the bucket name."""
        self._client = client
        self._bucket = bucket

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size of every object under a prefix, over all pages."""
        pages = self._client.get_paginator("list_objects_v2").paginate(Bucket=self._bucket, Prefix=prefix)
        return {entry["Key"]: entry["Size"] for page in pages for entry in page.get("Contents", [])}

    def read(self, key: str) -> bytes:
        """Return the content of one object."""
        return self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()

    def write(self, key: str, body: bytes) -> None:
        """Store one object."""
        self._client.put_object(Bucket=self._bucket, Key=key, Body=body)


def open_store(settings: padc_lake.LakeSettings) -> S3Store:
    """Return the store of the bucket in the settings."""
    return S3Store(cast("S3Client", padc_lake.make_client(settings)), settings.bucket)


class _Folder(padc_lake.S3Bucket):
    """The objects of a bucket under one prefix."""

    def __init__(self, client: padc_lake.S3Client, name: str, prefix: str) -> None:
        """Store the client, the bucket name and the prefix."""
        super().__init__(client, name)
        self._prefix = prefix

    def keys(self) -> list[str]:
        """Return every key under the prefix, over all pages."""
        # `S3Bucket` is not a dict.
        return [key for key in super().keys() if key.startswith(self._prefix)]  # noqa: SIM118


def empty_lake(settings: padc_lake.LakeSettings, prefix: str = "") -> int:
    """Delete every object of the bucket under a prefix and return how many there were.

    Raises:
        RuntimeError: An object is still there afterwards.
    """
    return padc_lake.empty(_Folder(padc_lake.make_client(settings), settings.bucket, prefix))


class CopyError(RuntimeError):
    """A copy differs from its source, or a new key does not start to work."""


class Route(BaseModel):
    """Prefix of the source objects and prefix of their copies."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_prefix: str
    target_prefix: str


def copy_objects(source: Store, target: Store, route: Route) -> dict[str, int]:
    """Copy every object under the source prefix and compare both sides afterwards.

    Args:
        source: The store to read.
        target: The store to write.
        route: The two prefixes.

    Returns:
        The size of each object under the target prefix.

    Raises:
        CopyError: The source prefix holds no object, or a key is missing or extra in the target or has another size.
    """

    def target_key(key: str) -> str:
        return route.target_prefix + key.removeprefix(route.source_prefix)

    keys = source.sizes(route.source_prefix)
    if not keys:
        msg = f"no object under the source prefix {route.source_prefix!r}"
        raise CopyError(msg)
    for key in keys:
        target.write(target_key(key), source.read(key))
    expected = {target_key(key): size for key, size in source.sizes(route.source_prefix).items()}
    actual = target.sizes(route.target_prefix)
    differences = sorted(key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key))
    if differences:
        msg = f"{len(differences)} objects differ after the copy, first: {differences[:REPORTED_KEYS]}"
        raise CopyError(msg)
    return actual


class _Refusal(Protocol):
    """The shape of botocore's ``ClientError``."""

    response: dict[str, dict[str, str]]


def _error_code(error: Exception) -> str:
    """Return the S3 error code of an exception, or an empty text."""
    if not hasattr(error, "response"):
        return ""
    return cast("_Refusal", error).response.get("Error", {}).get("Code", "")


def wait_for_key(probe: Callable[[], None], sleep: Callable[[float], None], timeout: float = KEY_TIMEOUT) -> None:
    """Call the probe until a new S3 key works.

    Args:
        probe: An S3 call that raises while the key is refused.
        sleep: Waits a number of seconds.
        timeout: The longest wait, counted in slept seconds.

    Raises:
        CopyError: The key is still refused after the timeout.
    """
    waited = 0.0
    while True:
        try:
            probe()
        except Exception as err:
            code = _error_code(err)
            if code not in NEW_KEY_CODES:
                raise
            if waited >= timeout:
                msg = f"the new key is still refused after {timeout:g} s: {code}"
                raise CopyError(msg) from err
        else:
            return
        sleep(KEY_INTERVAL)
        waited += KEY_INTERVAL
