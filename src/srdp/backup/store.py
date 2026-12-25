# SPDX-License-Identifier: MPL-2.0
"""The object stores that the backup job reads from and writes to."""

import base64
import hashlib
import importlib
import shutil
from collections.abc import Generator, Iterable
from contextlib import closing, contextmanager
from pathlib import Path
from typing import IO, Protocol, TypedDict, runtime_checkable

from srdp.io.storage import S3StorageSettings

MAX_PUT_BYTES = 5 * 1024**3


class BackupError(RuntimeError):
    """A backup cannot be made."""


@runtime_checkable
class ObjectStore(Protocol):
    """A flat store of objects."""

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size in bytes of every object whose key starts with ``prefix``."""
        ...

    def download(self, key: str, target: Path) -> None:
        """Download one object to ``target``. Raise ``BackupError`` if it is gone."""
        ...

    def upload(self, key: str, source: Path) -> None:
        """Upload the file ``source`` as ``key``."""
        ...


class ObjectEntry(TypedDict):
    """One object in a listing."""

    Key: str
    Size: int


class Page(TypedDict, total=False):
    """One page of a ``list_objects_v2`` listing."""

    Contents: list[ObjectEntry]


class GetResponse(TypedDict):
    """The response of ``get_object``."""

    Body: IO[bytes]


class Paginator(Protocol):
    """The part of a boto3 paginator that ``S3ObjectStore`` uses."""

    def paginate(self, *, Bucket: str, Prefix: str) -> Iterable[Page]:  # noqa: N803
        """Yield the pages of one listing."""
        ...


class ErrorDetail(TypedDict, total=False):
    """The error in the response of a failed operation."""

    Code: str


class ErrorResponse(TypedDict):
    """The response of a failed operation."""

    Error: ErrorDetail


class ClientFailureError(Exception):
    """The shape of ``botocore.exceptions.ClientError``."""

    response: ErrorResponse
    operation_name: str


class S3Errors(Protocol):
    """The exception classes of a boto3 S3 client that ``S3ObjectStore`` uses."""

    NoSuchKey: type[Exception]
    ClientError: type[ClientFailureError]


class S3Client(Protocol):
    """The part of a boto3 S3 client that ``S3ObjectStore`` uses."""

    exceptions: S3Errors

    def get_paginator(self, operation_name: str) -> Paginator:
        """Return the paginator of a list operation."""
        ...

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Read one object."""
        ...

    def put_object(self, *, Bucket: str, Key: str, Body: IO[bytes], ContentMD5: str) -> object:  # noqa: N803
        """Write one object."""
        ...


class S3ObjectStore:
    """An ``ObjectStore`` on one bucket of an S3 client."""

    def __init__(self, client: S3Client, bucket: str) -> None:
        """Store the client and the bucket name."""
        self._client = client
        self._bucket = bucket

    @contextmanager
    def _without_server_message(self) -> Generator[None]:
        """Turn a ``ClientError`` into a ``BackupError`` with operation, bucket and error code only."""
        try:
            yield
        except self._client.exceptions.ClientError as err:
            code = err.response["Error"].get("Code", "no error code")
            msg = f"{err.operation_name} on bucket {self._bucket} failed with {code}"
            # The server message can hold the key id, and a chained traceback prints it.
            raise BackupError(msg) from None

    def sizes(self, prefix: str) -> dict[str, int]:
        """Return the size in bytes of every object whose key starts with ``prefix``, over all pages.

        Raises:
            BackupError: If the server refuses the listing.
        """
        with self._without_server_message():
            pages = self._client.get_paginator("list_objects_v2").paginate(Bucket=self._bucket, Prefix=prefix)
            return {entry["Key"]: entry["Size"] for page in pages for entry in page.get("Contents", [])}

    def download(self, key: str, target: Path) -> None:
        """Download one object to ``target``.

        Raises:
            BackupError: If there is no object with this key, or the server refuses the download.
        """
        with self._without_server_message():
            try:
                response = self._client.get_object(Bucket=self._bucket, Key=key)
            except self._client.exceptions.NoSuchKey as err:
                msg = f"object {key} is gone from bucket {self._bucket}"
                raise BackupError(msg) from err
        with closing(response["Body"]) as body, target.open("wb") as handle:
            shutil.copyfileobj(body, handle)

    def upload(self, key: str, source: Path) -> None:
        """Upload the file ``source`` with one PUT that carries its MD5.

        Raises:
            BackupError: If the file is larger than one PUT takes, or the server refuses the upload.
        """
        size = source.stat().st_size
        if size > MAX_PUT_BYTES:
            msg = f"object {key} has {size} bytes, over the limit of {MAX_PUT_BYTES} of one PUT"
            raise BackupError(msg)
        with source.open("rb") as handle, self._without_server_message():
            digest = hashlib.file_digest(handle, lambda: hashlib.md5(usedforsecurity=False)).digest()
            handle.seek(0)
            self._client.put_object(
                Bucket=self._bucket, Key=key, Body=handle, ContentMD5=base64.b64encode(digest).decode()
            )


def open_store(settings: S3StorageSettings) -> S3ObjectStore:
    """Build the store of the bucket in ``settings``, with checksums only when an operation requires them."""
    # boto3 comes with the `backup` extra only, and other environments import this module.
    boto3 = importlib.import_module("boto3")
    config = importlib.import_module("botocore.config").Config(
        s3={"addressing_style": "path" if settings.url_style == "path" else "virtual"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )
    scheme = "https" if settings.use_ssl else "http"
    client = boto3.client(
        "s3",
        endpoint_url=f"{scheme}://{settings.endpoint}",
        region_name=settings.region,
        aws_access_key_id=settings.key_id,
        aws_secret_access_key=settings.secret.get_secret_value(),
        config=config,
    )
    return S3ObjectStore(client, settings.bucket)
