"""Copy every object of the old lake bucket of dev to the new bucket, and verify each copy.

Run through ``just padc-lake-switch-copy dev``.
The buckets and keys come from ``PADC_OLD_LAKE_*`` and ``PADC_LAKE_*`` environment variables, never from argv.
"""

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Protocol, TypedDict, cast

from srdp.setup.padc_lake import ENV_PREFIX, LakeSettings, S3Bucket, S3Client, make_client, read_settings
from srdp.setup.padc_s3_keys import describe

logger = logging.getLogger(__name__)

OLD_ENV_PREFIX = "PADC_OLD_LAKE_"


class Body(Protocol):
    """The stream of one downloaded object."""

    def read(self) -> bytes:
        """Return all bytes."""
        ...


class GetResponse(TypedDict):
    """The part of a ``get_object`` response that ``S3Store`` uses."""

    Body: Body


class ObjectClient(S3Client, Protocol):
    """An S3 client that can also read and write one object."""

    def get_object(self, *, Bucket: str, Key: str) -> GetResponse:  # noqa: N803
        """Download one object."""
        ...

    def put_object(self, *, Bucket: str, Key: str, Body: bytes) -> object:  # noqa: N803
        """Upload one object."""
        ...


class ObjectStore(Protocol):
    """A flat store of objects that can be read and written."""

    def keys(self) -> list[str]:
        """Return every key."""
        ...

    def read(self, key: str) -> bytes:
        """Return the bytes of one object."""
        ...

    def write(self, key: str, body: bytes) -> None:
        """Store one object."""
        ...


class S3Store:
    """An ``ObjectStore`` on one S3 bucket."""

    def __init__(self, client: ObjectClient, name: str) -> None:
        """Store the client and the bucket name."""
        self._client = client
        self._name = name

    def keys(self) -> list[str]:
        """Return every key, over all pages."""
        return S3Bucket(self._client, self._name).keys()

    def read(self, key: str) -> bytes:
        """Return the bytes of one object."""
        return self._client.get_object(Bucket=self._name, Key=key)["Body"].read()

    def write(self, key: str, body: bytes) -> None:
        """Store one object."""
        self._client.put_object(Bucket=self._name, Key=key, Body=body)


@dataclass(frozen=True)
class CopyReport:
    """The number of objects and bytes of a verified copy."""

    objects: int
    size: int


def list_keys(store: ObjectStore, side: str) -> list[str]:
    """Return every key of ``store``.

    Args:
        store: The store to list.
        side: The name of the store in the error message.

    Returns:
        The keys.

    Raises:
        RuntimeError: The listing fails.
    """
    try:
        return store.keys()
    except Exception as err:  # noqa: BLE001  # raised again below, without the foreign text
        # The text of a foreign exception can hold a key.
        msg = f"listing of the {side} bucket failed: {describe(err)}"
        raise RuntimeError(msg) from None


def copy_all(source: ObjectStore, target: ObjectStore) -> CopyReport:
    """Copy every object of ``source`` to ``target``, and overwrite objects that are there.

    Args:
        source: The store to copy.
        target: A store that holds no key outside ``source``.

    Returns:
        The number of objects and bytes, as read back from ``target``.

    Raises:
        ValueError: ``target`` holds a key that ``source`` does not have. Nothing is written then.
        RuntimeError: A listing, get or put fails, a copy reads back with another sha256, or the key lists differ
            afterwards.
    """
    keys = list_keys(source, "source")
    extra = sorted(set(list_keys(target, "target")) - set(keys))
    if extra:
        msg = f"the target holds {len(extra)} objects that the source does not have: {extra}"
        raise ValueError(msg)
    size = 0
    for key in keys:
        try:
            body = source.read(key)
            target.write(key, body)
            stored = target.read(key)
        except Exception as err:  # noqa: BLE001  # raised again below, without the foreign text
            # The text of a foreign exception can hold a key.
            msg = f"copy of {key!r} failed: {describe(err)}"
            raise RuntimeError(msg) from None
        if sha256(stored).digest() != sha256(body).digest():
            msg = f"checksum of {key!r} differs after the copy"
            raise RuntimeError(msg)
        size += len(stored)
    differ = sorted(set(list_keys(source, "source")) ^ set(list_keys(target, "target")))
    if differ:
        msg = f"the key lists differ after the copy: {differ}"
        raise RuntimeError(msg)
    return CopyReport(objects=len(keys), size=size)


def read_old_settings(environ: Mapping[str, str]) -> LakeSettings:
    """Read the ``PADC_OLD_LAKE_*`` variables.

    Args:
        environ: The environment to read.

    Returns:
        The settings of the old bucket.

    Raises:
        KeyError: A variable is missing. The message holds its name without ``OLD_``.
    """
    renamed = {
        ENV_PREFIX + name.removeprefix(OLD_ENV_PREFIX): value
        for name, value in environ.items()
        if name.startswith(OLD_ENV_PREFIX)
    }
    return read_settings(renamed)


def make_store(settings: LakeSettings) -> S3Store:
    """Return the store of the bucket in the settings."""
    return S3Store(cast("ObjectClient", make_client(settings)), settings.bucket)


def main() -> None:
    """Copy the bucket of ``PADC_OLD_LAKE_*`` to the bucket of ``PADC_LAKE_*``."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        old = read_old_settings(os.environ)
        new = read_settings(os.environ)
        report = copy_all(make_store(old), make_store(new))
    except Exception as err:  # noqa: BLE001
        # Edge of the CLI: any failure must end as one message without a traceback that could show a credential.
        msg = f"padc_lake_switch failed: {type(err).__name__}: {err}"
        raise SystemExit(msg) from None
    for label, name in (("old", old.bucket), ("new", new.bucket)):
        logger.info("%s bucket %s: %s objects, %s bytes", label, name, report.objects, report.size)


if __name__ == "__main__":
    main()
