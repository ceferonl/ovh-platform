# SPDX-License-Identifier: MPL-2.0
"""Copy the objects of the lake between buckets, empty a bucket and wait for a new S3 key."""

from collections.abc import Callable, Iterable
from typing import Protocol, TypedDict, cast

from pydantic import BaseModel, ConfigDict

from srdp.setup import padc_lake

KEY_TIMEOUT = 300
KEY_INTERVAL = 10
NEW_KEY_CODES = frozenset({"SignatureDoesNotMatch", "NoSuchBucket", "InvalidAccessKeyId", "AccessDenied"})
REPORTED_KEYS = 5


class Store(Protocol):
    """A flat store of objects, where an empty version is the current one."""

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size of every object under a prefix."""
        ...

    def read(self, key: str, version: str = "") -> bytes:
        """Return the content of one object."""
        ...

    def write(self, key: str, body: bytes) -> str:
        """Store one object and return its version, or an empty text in a bucket without versions."""
        ...

    def delete(self, key: str, version: str = "") -> None:
        """Delete one object, or one version of it."""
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


class PutResponse(TypedDict, total=False):
    """The response of ``put_object``."""

    VersionId: str


class S3Client(Protocol):
    """The part of a boto3 S3 client that the store uses."""

    def get_paginator(self, operation_name: str) -> Paginator:
        """Return the paginator of a list operation."""
        ...

    def get_object(self, **request: str) -> GetResponse:
        """Return one object."""
        ...

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> PutResponse:  # noqa: N803
        """Store one object."""
        ...

    def delete_object(self, **request: str) -> object:
        """Delete one object, or one version of it."""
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

    def _request(self, key: str, version: str) -> dict[str, str]:
        """Return the arguments that name one object, or one version of it."""
        return {"Bucket": self._bucket, "Key": key} | ({"VersionId": version} if version else {})

    def read(self, key: str, version: str = "") -> bytes:
        """Return the content of one object, or of one version of it."""
        return self._client.get_object(**self._request(key, version))["Body"].read()

    def write(self, key: str, body: bytes) -> str:
        """Store one object and return its version, or an empty text in a bucket without versions."""
        return self._client.put_object(Bucket=self._bucket, Key=key, Body=body).get("VersionId", "")

    def delete(self, key: str, version: str = "") -> None:
        """Delete one object, or one version of it."""
        self._client.delete_object(**self._request(key, version))


def open_store(settings: padc_lake.LakeSettings) -> S3Store:
    """Return the store of the bucket in the settings."""
    return S3Store(cast("S3Client", padc_lake.make_client(settings)), settings.bucket)


def empty_lake(settings: padc_lake.LakeSettings) -> int:
    """Delete every object of a bucket without versions and return how many there were.

    Raises:
        RuntimeError: An object is still there afterwards.
    """
    return padc_lake.empty(padc_lake.S3Bucket(padc_lake.make_client(settings), settings.bucket))


class VersionEntry(TypedDict):
    """One version of an object, or one delete marker."""

    Key: str
    VersionId: str


class VersionPage(TypedDict, total=False):
    """One page of a ``list_object_versions`` listing."""

    Versions: list[VersionEntry]
    DeleteMarkers: list[VersionEntry]


class VersionPaginator(Protocol):
    """The part of a boto3 paginator that lists versions."""

    def paginate(self, *, Bucket: str) -> Iterable[VersionPage]:  # noqa: N803
        """Yield the pages of one listing."""
        ...


class VersionDelete(TypedDict):
    """The ``Delete`` argument of ``delete_objects`` for versions."""

    Objects: list[VersionEntry]
    Quiet: bool


class VersionClient(Protocol):
    """The part of a boto3 S3 client that lists and deletes versions."""

    def get_paginator(self, operation_name: str) -> VersionPaginator:
        """Return the paginator of a list operation."""
        ...

    def delete_objects(self, *, Bucket: str, Delete: VersionDelete) -> padc_lake.DeleteResponse:  # noqa: N803
        """Delete a batch of versions."""
        ...


def _list_versions(client: VersionClient, bucket: str) -> list[VersionEntry]:
    """Return every version and every delete marker of a bucket, over all pages."""
    return [
        {"Key": entry["Key"], "VersionId": entry["VersionId"]}
        for page in client.get_paginator("list_object_versions").paginate(Bucket=bucket)
        for entry in (*page.get("Versions", []), *page.get("DeleteMarkers", []))
    ]


def empty_versions(settings: padc_lake.LakeSettings) -> int:
    """Delete every version and every delete marker of a bucket and return how many there were.

    Raises:
        RuntimeError: A version or a delete marker is still there afterwards.
    """
    client = cast("VersionClient", padc_lake.make_client(settings))
    entries = _list_versions(client, settings.bucket)
    codes: set[str] = set()
    for start in range(0, len(entries), padc_lake.DELETE_BATCH):
        batch = entries[start : start + padc_lake.DELETE_BATCH]
        response = client.delete_objects(Bucket=settings.bucket, Delete={"Objects": batch, "Quiet": True})
        codes |= {error.get("Code", "") for error in response.get("Errors", [])}
    left = sorted(entry["Key"] for entry in _list_versions(client, settings.bucket))
    if left:
        msg = f"{len(left)} versions remain, first: {left[:REPORTED_KEYS]}, errors: {sorted(codes)}"
        raise RuntimeError(msg)
    return len(entries)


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


def error_code(error: Exception) -> str:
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
            code = error_code(err)
            if code not in NEW_KEY_CODES:
                raise
            if waited >= timeout:
                msg = f"the new key is still refused after {timeout:g} s: {code}"
                raise CopyError(msg) from err
        else:
            return
        sleep(KEY_INTERVAL)
        waited += KEY_INTERVAL
