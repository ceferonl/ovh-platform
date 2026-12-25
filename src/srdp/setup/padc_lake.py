"""Copy the lake bucket of one pad C environment to local disk, and empty it.

``copy <target_dir>`` downloads every object into a new directory.
``empty`` deletes every object, and fails when an object stays.
The copy is an archive of the data files and does not hold the DuckLake catalog.

Run through ``just _padc-destroy <env>``.
The bucket and its keys come from ``PADC_LAKE_*`` environment variables, never from argv.
"""

import importlib
import logging
import os
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Protocol, TypedDict

logger = logging.getLogger(__name__)

DELETE_BATCH = 1000
REPORTED_LEFTOVERS = 5
ENV_PREFIX = "PADC_LAKE_"


class ObjectEntry(TypedDict):
    """One object in a listing or a delete request."""

    Key: str


class Page(TypedDict, total=False):
    """One page of a ``list_objects_v2`` listing."""

    Contents: list[ObjectEntry]


class DeleteRequest(TypedDict):
    """The ``Delete`` argument of ``delete_objects``."""

    Objects: list[ObjectEntry]
    Quiet: bool


class DeleteError(TypedDict, total=False):
    """One failed key in a delete response."""

    Key: str
    Code: str


class DeleteResponse(TypedDict, total=False):
    """The response of ``delete_objects``."""

    Errors: list[DeleteError]


class Paginator(Protocol):
    """The part of a boto3 paginator that ``S3Bucket`` uses."""

    def paginate(self, *, Bucket: str) -> Iterable[Page]:  # noqa: N803
        """Yield the pages of one listing."""
        ...


class S3Client(Protocol):
    """The part of a boto3 S3 client that ``S3Bucket`` uses."""

    def get_paginator(self, operation_name: str) -> Paginator:
        """Return the paginator of a list operation."""
        ...

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:  # noqa: N803
        """Download one object to a file."""
        ...

    def delete_objects(self, *, Bucket: str, Delete: DeleteRequest) -> DeleteResponse:  # noqa: N803
        """Delete a batch of objects."""
        ...


class Bucket(Protocol):
    """A flat store of objects."""

    def keys(self) -> list[str]:
        """Return every key."""
        ...

    def download(self, key: str, target: Path) -> None:
        """Download one object to ``target``."""
        ...

    def delete(self, keys: list[str]) -> list[str]:
        """Delete the keys and return the keys that are not gone."""
        ...


@dataclass(frozen=True)
class LakeSettings:
    """Bucket name, endpoint and credentials of the lake bucket."""

    bucket: str
    endpoint: str
    region: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)


def read_settings(environ: Mapping[str, str]) -> LakeSettings:
    """Read the ``PADC_LAKE_*`` variables.

    Args:
        environ: The environment to read.

    Returns:
        The settings of the lake bucket.

    Raises:
        KeyError: A variable is missing. The message holds its name and no value.
    """
    names = [
        f"{ENV_PREFIX}{suffix}" for suffix in ("BUCKET", "ENDPOINT", "REGION", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY")
    ]
    missing = [name for name in names if name not in environ]
    if missing:
        raise KeyError(", ".join(missing))
    bucket, endpoint, region, access_key_id, secret_access_key = (environ[name] for name in names)
    return LakeSettings(bucket, endpoint, region, access_key_id, secret_access_key)


def make_client(
    settings: LakeSettings,
    import_module: Callable[[str], ModuleType] = importlib.import_module,
    attempts: int | None = None,
) -> S3Client:
    """Create the S3 client, with checksums only when the operation requires them.

    Args:
        settings: The bucket settings.
        import_module: Loads ``boto3`` and ``botocore.config`` on demand.
        attempts: The total number of attempts of each request. Without a value the default of botocore applies.

    Returns:
        A boto3 S3 client for the endpoint in the settings.
    """
    retries = {} if attempts is None else {"retries": {"total_max_attempts": attempts}}
    config = import_module("botocore.config").Config(
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        **retries,
    )
    return import_module("boto3").client(
        "s3",
        endpoint_url=settings.endpoint,
        region_name=settings.region,
        aws_access_key_id=settings.access_key_id,
        aws_secret_access_key=settings.secret_access_key,
        config=config,
    )


class S3Bucket:
    """A ``Bucket`` on an S3 client."""

    def __init__(self, client: S3Client, name: str) -> None:
        """Store the client and the bucket name."""
        self._client = client
        self._name = name

    def keys(self) -> list[str]:
        """Return every key, over all pages."""
        pages = self._client.get_paginator("list_objects_v2").paginate(Bucket=self._name)
        return [entry["Key"] for page in pages for entry in page.get("Contents", [])]

    def download(self, key: str, target: Path) -> None:
        """Download one object to ``target``."""
        self._client.download_file(self._name, key, str(target))

    def delete(self, keys: list[str]) -> list[str]:
        """Delete the keys in batches and return the keys that S3 reports as failed."""
        failed: list[str] = []
        for start in range(0, len(keys), DELETE_BATCH):
            batch = keys[start : start + DELETE_BATCH]
            response = self._client.delete_objects(
                Bucket=self._name,
                Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
            )
            failed.extend(error.get("Key", "") for error in response.get("Errors", []))
        return failed


def archive_target(root: Path, key: str) -> Path:
    """Return the path of a key under ``root``.

    Args:
        root: The directory of the copy.
        key: The object key.

    Returns:
        The path of the key under ``root``.

    Raises:
        ValueError: The key is empty, absolute, has an empty, ``.`` or ``..`` path part, or leaves ``root``.
    """
    if any(part in {"", ".", ".."} for part in key.removesuffix("/").split("/")):
        msg = f"unsafe object key {key!r}"
        raise ValueError(msg)
    target = root / key
    if root.resolve() not in target.resolve().parents:
        msg = f"object key {key!r} leaves the target directory"
        raise ValueError(msg)
    return target


def check_collisions(targets: dict[str, Path]) -> None:
    """Refuse keys that share a path, or that need a file to also be a directory.

    Args:
        targets: The path of each key.

    Raises:
        ValueError: Two keys give one path, or a file key is the parent of another key.
    """
    owner: dict[Path, str] = {}
    for key, target in targets.items():
        if target in owner:
            msg = f"object keys {owner[target]!r} and {key!r} give one path"
            raise ValueError(msg)
        owner[target] = key
    for key, target in targets.items():
        for parent in target.parents:
            parent_key = owner.get(parent)
            if parent_key is not None and not parent_key.endswith("/"):
                msg = f"object key {parent_key!r} is a file, but {key!r} needs it as a directory"
                raise ValueError(msg)


def archive(bucket: Bucket, root: Path) -> int:
    """Copy every object of the bucket into the new directory ``root``.

    Args:
        bucket: The bucket to copy.
        root: A directory that does not exist yet.

    Returns:
        The number of files copied. A key that ends in ``/`` gives a directory and does not count.

    Raises:
        FileExistsError: ``root`` exists.
        ValueError: A key is unsafe or two keys collide. Nothing is downloaded then.
    """
    if root.exists():
        msg = f"target directory {root} exists"
        raise FileExistsError(msg)
    keys = bucket.keys()
    targets = {key: archive_target(root, key) for key in keys}
    check_collisions(targets)
    root.mkdir(parents=True)
    count = 0
    for key, target in targets.items():
        if key.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        bucket.download(key, target)
        count += 1
    return count


def empty(bucket: Bucket) -> int:
    """Delete every object of the bucket.

    Args:
        bucket: The bucket to empty.

    Returns:
        The number of objects the bucket held.

    Raises:
        RuntimeError: An object is still there afterwards. The message names the first keys.
    """
    keys = bucket.keys()
    failed = bucket.delete(keys)
    left = sorted({*failed, *bucket.keys()})
    if left:
        msg = f"{len(left)} objects remain, first: {left[:REPORTED_LEFTOVERS]}"
        raise RuntimeError(msg)
    return len(keys)


def main(argv: list[str]) -> None:
    """Run ``copy <target_dir>`` or ``empty`` on the bucket from the ``PADC_LAKE_*`` variables."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    match argv:
        case ["copy", target_dir]:
            command = "copy"
        case ["empty"]:
            command = "empty"
            target_dir = ""
        case _:
            msg = "usage: padc_lake copy <target_dir> | empty"
            raise SystemExit(msg)
    try:
        settings = read_settings(os.environ)
        bucket = S3Bucket(make_client(settings), settings.bucket)
        if command == "copy":
            count = archive(bucket, Path(target_dir))
            logger.info("Copied %s files to %s", count, target_dir)
        else:
            count = empty(bucket)
            logger.info("Deleted %s objects", count)
    except Exception as err:  # noqa: BLE001
        # Edge of the CLI: any failure must end as one message without a traceback that could show a credential.
        msg = f"padc_lake {command} failed: {type(err).__name__}: {err}"
        raise SystemExit(msg) from None


if __name__ == "__main__":
    main(sys.argv[1:])
