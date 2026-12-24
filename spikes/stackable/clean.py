# SPDX-License-Identifier: MPL-2.0
"""Delete every object under ``stackable-spike/`` in the bucket of the Iceberg spike (#176)."""

import os
import sys

PREFIX = "stackable-spike/"
ALLOWED_PREFIX = "stackable-spike/"
REQUIRED_VARIABLES = (
    "TRINO_SPIKE_S3_BUCKET",
    "TRINO_SPIKE_S3_ENDPOINT",
    "TRINO_SPIKE_S3_REGION",
    "TRINO_SPIKE_S3_ACCESS_KEY_ID",
    "TRINO_SPIKE_S3_SECRET_ACCESS_KEY",
)
DELETE_BATCH = 1000


def clean_prefix() -> int:
    """Delete the objects under ``PREFIX`` and return their count.

    Returns:
        The number of deleted objects.

    Raises:
        ValueError: If ``PREFIX`` is not under ``stackable-spike/``.
        KeyError: If a ``TRINO_SPIKE_S3_*`` variable is missing or empty. The message names every missing variable.
    """
    if not PREFIX.startswith(ALLOWED_PREFIX):
        msg = f"refusing prefix {PREFIX!r}: only {ALLOWED_PREFIX!r} is cleaned"
        raise ValueError(msg)
    missing = [name for name in REQUIRED_VARIABLES if not os.environ.get(name)]
    if missing:
        msg = f"missing environment variables: {', '.join(missing)}"
        raise KeyError(msg)
    # The test environment has no boto3, so the import waits until the prefix and the variables pass.
    import boto3  # noqa: PLC0415

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["TRINO_SPIKE_S3_ENDPOINT"],
        region_name=os.environ["TRINO_SPIKE_S3_REGION"],
        aws_access_key_id=os.environ["TRINO_SPIKE_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["TRINO_SPIKE_S3_SECRET_ACCESS_KEY"],
    )
    bucket = os.environ["TRINO_SPIKE_S3_BUCKET"]
    deleted = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=PREFIX):
        keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
        for start in range(0, len(keys), DELETE_BATCH):
            batch = keys[start : start + DELETE_BATCH]
            client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
            deleted += len(batch)
    return deleted


def main() -> int:
    """Run the clean and print the count.

    Returns:
        The exit code.
    """
    try:
        deleted = clean_prefix()
    except (ValueError, KeyError) as err:
        print(f"clean.py: {err}", file=sys.stderr)  # noqa: T201
        return 1
    print(f"deleted {deleted} objects under {PREFIX}")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
