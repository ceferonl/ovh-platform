"""Delete every object under ``trino-spike/ovh/`` in the bucket of the Iceberg spike (#94)."""

import os
import sys

import boto3

PREFIX_ROOT = "trino-spike"
ALLOWED_TARGET = "ovh"
REQUIRED_VARIABLES = (
    "TRINO_SPIKE_S3_BUCKET",
    "TRINO_SPIKE_S3_ENDPOINT",
    "TRINO_SPIKE_S3_REGION",
    "TRINO_SPIKE_S3_ACCESS_KEY_ID",
    "TRINO_SPIKE_S3_SECRET_ACCESS_KEY",
)
DELETE_BATCH = 1000


def clean_prefix(target: str) -> int:
    """Delete the objects under ``trino-spike/<target>/`` and return their count.

    Args:
        target: The storage target. Only ``ovh`` is allowed.

    Returns:
        The number of deleted objects.

    Raises:
        ValueError: If the target is not ``ovh``.
        KeyError: If a ``TRINO_SPIKE_S3_*`` variable is missing or empty. The message names the variable.
    """
    if target != ALLOWED_TARGET:
        msg = f"refusing target {target!r}: only {ALLOWED_TARGET!r} is cleaned"
        raise ValueError(msg)
    missing = [name for name in REQUIRED_VARIABLES if not os.environ.get(name)]
    if missing:
        msg = f"missing environment variables: {', '.join(missing)}"
        raise KeyError(msg)
    prefix = f"{PREFIX_ROOT}/{target}/"
    if not prefix.startswith(f"{PREFIX_ROOT}/{ALLOWED_TARGET}/"):
        msg = f"refusing prefix {prefix!r}"
        raise ValueError(msg)
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["TRINO_SPIKE_S3_ENDPOINT"],
        region_name=os.environ["TRINO_SPIKE_S3_REGION"],
        aws_access_key_id=os.environ["TRINO_SPIKE_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["TRINO_SPIKE_S3_SECRET_ACCESS_KEY"],
    )
    bucket = os.environ["TRINO_SPIKE_S3_BUCKET"]
    deleted = 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
        for start in range(0, len(keys), DELETE_BATCH):
            batch = keys[start : start + DELETE_BATCH]
            client.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
            deleted += len(batch)
    return deleted


def main(argv: list[str]) -> int:
    """Run the clean for the target in ``argv`` and print the count.

    Args:
        argv: The command-line arguments after the script name.

    Returns:
        The exit code.
    """
    if len(argv) != 1:
        print("usage: clean.py ovh", file=sys.stderr)  # noqa: T201
        return 2
    try:
        deleted = clean_prefix(argv[0])
    except (ValueError, KeyError) as err:
        print(f"clean.py: {err}", file=sys.stderr)  # noqa: T201
        return 1
    print(f"deleted {deleted} objects under {PREFIX_ROOT}/{argv[0]}/")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
