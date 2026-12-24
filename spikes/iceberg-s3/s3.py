# SPDX-License-Identifier: MPL-2.0
"""S3 access and logging of the Iceberg on S3 spike (#369): settings, a boto3 client, listings, reads and redaction."""

import logging
import os
import sys
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cases import AccessCount, StoredObject, clip, redact, result_line

if TYPE_CHECKING:
    from botocore.client import BaseClient
    from cases import Layout, Result

logger = logging.getLogger(__name__)

ERROR_LENGTH = 400
# Shorter values are not real secrets, and replacing them would garble every log line.
MIN_SECRET_LENGTH = 8
SECRET_SUFFIXES = ("_ACCESS_KEY_ID", "_SECRET_ACCESS_KEY")
DELETE_BATCH = 1000
ACCESS_DENIED = "AccessDenied"


@dataclass(frozen=True)
class S3Key:
    """An S3 access key and its secret."""

    access_key_id: str
    secret_access_key: str = field(repr=False)


@dataclass(frozen=True)
class S3Target:
    """A bucket, its endpoint and its region."""

    bucket: str
    endpoint: str
    region: str


@dataclass(frozen=True)
class OpenUpload:
    """A multipart upload that S3 lists as not completed."""

    key: str
    upload_id: str


class RedactFilter(logging.Filter):
    """Logging filter that replaces every secret value in a log line by ``<key>``."""

    def __init__(self, values: set[str]) -> None:
        """Store the values that no log line may show."""
        super().__init__()
        self.values = values

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact the formatted message of the record.

        Returns:
            True, so the record is always logged.
        """
        record.msg = redact(record.getMessage(), self.values)
        record.args = ()
        return True


def install_redaction() -> None:
    """Log to stdout through a ``RedactFilter``."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    redact_filter = RedactFilter(secret_values())
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact_filter)


def secret_values() -> set[str]:
    """Return every access key id and secret in the environment of the process."""
    return {
        value
        for name, value in os.environ.items()
        if len(value) >= MIN_SECRET_LENGTH and name.endswith(SECRET_SUFFIXES)
    }


def env(name: str) -> str:
    """Return a non-empty environment variable.

    Raises:
        KeyError: If the variable is missing or empty.
    """
    value = os.environ.get(name, "")
    if not value:
        msg = f"{name} is missing or empty, run the spike through just spike-iceberg-s3-run"
        raise KeyError(msg)
    return value


def spike_target() -> S3Target:
    """Return the bucket of this spike."""
    return S3Target(env("ICEBERG_S3_SPIKE_BUCKET"), env("ICEBERG_S3_SPIKE_ENDPOINT"), env("ICEBERG_S3_SPIKE_REGION"))


def owner_key() -> S3Key:
    """Return the key of the owner, which may read and write the whole bucket."""
    return S3Key(env("ICEBERG_S3_SPIKE_OWNER_ACCESS_KEY_ID"), env("ICEBERG_S3_SPIKE_OWNER_SECRET_ACCESS_KEY"))


def reader_key(layout: "Layout") -> S3Key:
    """Return the key of the reader of one table layout."""
    prefix = f"ICEBERG_S3_SPIKE_READER_{layout.upper()}"
    return S3Key(env(f"{prefix}_ACCESS_KEY_ID"), env(f"{prefix}_SECRET_ACCESS_KEY"))


def s3_client(target: S3Target, key: S3Key) -> "BaseClient":
    """Return a boto3 S3 client for the target with the key, which sends no extra checksums in any mode."""
    return boto3.client(
        "s3",
        endpoint_url=target.endpoint,
        region_name=target.region,
        aws_access_key_id=key.access_key_id,
        aws_secret_access_key=key.secret_access_key,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
            retries={"total_max_attempts": 3, "mode": "standard"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def list_keys(client: "BaseClient", bucket: str, prefix: str) -> set[str]:
    """Return every object key under the prefix, across all pages of the listing."""
    keys: set[str] = set()
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys.update(item["Key"] for item in page.get("Contents", []))
    return keys


def stored_objects(client: "BaseClient", bucket: str, keys: set[str]) -> list[StoredObject]:
    """Return the size and the ETag that ``HeadObject`` gives for each key, in order of the keys."""
    heads = {key: client.head_object(Bucket=bucket, Key=key) for key in sorted(keys)}
    return [StoredObject(key, head["ContentLength"], head["ETag"]) for key, head in heads.items()]


def list_open_uploads(client: "BaseClient", bucket: str) -> list[OpenUpload]:
    """Return every open multipart upload of the bucket, across all pages of the listing."""
    uploads: list[OpenUpload] = []
    for page in client.get_paginator("list_multipart_uploads").paginate(Bucket=bucket):
        uploads.extend(OpenUpload(item["Key"], item["UploadId"]) for item in page.get("Uploads", []))
    return uploads


def error_code(err: ClientError) -> str:
    """Return the S3 error code of a boto3 error, or an empty string when the response has none."""
    return err.response.get("Error", {}).get("Code", "")


def count_access(client: "BaseClient", bucket: str, keys: set[str]) -> AccessCount:
    """Read the first byte of every object and count what the service allows.

    Args:
        client: The client with the key to judge.
        bucket: The bucket of the objects.
        keys: The keys to read.

    Returns:
        The allowed reads, the reads refused with ``AccessDenied``, and the redacted text of every other error.
    """
    allowed = 0
    denied = 0
    errors: list[str] = []
    for key in sorted(keys):
        try:
            client.get_object(Bucket=bucket, Key=key, Range="bytes=0-0")["Body"].read()
            allowed += 1
        except ClientError as err:
            if error_code(err) == ACCESS_DENIED:
                denied += 1
            else:
                errors.append(short(f"{key}: {describe(err)}"))
        except BotoCoreError as err:
            errors.append(short(f"{key}: {describe(err)}"))
    return AccessCount(allowed=allowed, denied=denied, errors=tuple(errors))


def delete_keys(client: "BaseClient", bucket: str, keys: set[str]) -> int:
    """Delete the keys in batches of 1000.

    Returns:
        The number of keys that S3 refused to delete.
    """
    refused = 0
    for batch in batched(sorted(keys), DELETE_BATCH, strict=False):
        response = client.delete_objects(
            Bucket=bucket, Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True}
        )
        refused += len(response.get("Errors", []))
    return refused


def short(text: str) -> str:
    """Return the text redacted, on one line and cut to the error length."""
    return clip(text, secret_values(), ERROR_LENGTH)


def describe(err: Exception) -> str:
    """Return the type and the message of any error on one line, with the HTTP status of a boto3 error."""
    if isinstance(err, ClientError):
        status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        message = err.response.get("Error", {}).get("Message", "")
        return short(f"HTTP {status} {error_code(err)}: {message}")
    return short(f"{type(err).__name__}: {err}")


def emit(result: "Result") -> None:
    """Log one result line."""
    logger.info("%s", result_line(result))
