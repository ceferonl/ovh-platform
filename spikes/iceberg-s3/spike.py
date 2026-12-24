# SPDX-License-Identifier: MPL-2.0
"""Iceberg on S3 spike (#369): Lakekeeper, DuckDB, PyIceberg, Trino and Flink on OVHcloud Object Storage.

Usage: ``python spike.py <part>``, with part ``clean``.
Every outcome is one ``RESULT`` log line.
Every log line passes through ``cases.redact`` first.
"""

import logging
import sys
import time
from collections.abc import Callable
from contextlib import closing
from importlib.metadata import version

import boto3
import duckdb
from botocore.exceptions import ClientError
from cases import Result, empty_refusal
from engines import cluster_overview, trino_query
from s3 import (
    delete_keys,
    describe,
    emit,
    env,
    error_code,
    install_redaction,
    list_keys,
    list_open_uploads,
    owner_key,
    s3_client,
    spike_target,
)

logger = logging.getLogger(__name__)

NO_BUCKET = "NoSuchBucket"


# ─── Part clean ───────────────────────────────────────────────────────────────


def part_clean(run_id: str) -> int:  # noqa: ARG001 - every part takes the run id
    """Empty the spike bucket: abort every open upload and delete every object. A missing bucket counts as empty.

    Returns:
        1 when the bucket is not a spike bucket or when an abort or a delete failed, else 0.
    """
    target = spike_target()
    reason = empty_refusal(target.bucket)
    if reason is not None:
        logger.error("%s", reason)
        return 1
    client = s3_client(target, owner_key())
    try:
        uploads = list_open_uploads(client, target.bucket)
    except ClientError as err:
        if error_code(err) != NO_BUCKET:
            raise
        logger.info("CLEAN the bucket does not exist")
        return 0
    failed = 0
    for upload in uploads:
        try:
            client.abort_multipart_upload(Bucket=target.bucket, Key=upload.key, UploadId=upload.upload_id)
        except ClientError as err:
            failed += 1
            logger.error("Abort of an upload of %s failed: %s", upload.key, describe(err))  # noqa: TRY400 - a traceback is not redacted
    keys = list_keys(client, target.bucket, "")
    refused = delete_keys(client, target.bucket, keys)
    logger.info("CLEAN aborted=%d deleted=%d", len(uploads) - failed, len(keys) - refused)
    return 1 if failed or refused else 0


# ─── Entry point ──────────────────────────────────────────────────────────────

PARTS: dict[str, Callable[[str], int]] = {
    "clean": part_clean,
}


def duckdb_extensions() -> str:
    """Return the names and versions of the extensions that DuckDB loads for Iceberg on S3."""
    with closing(duckdb.connect()) as con:
        con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs")
        rows = con.execute(
            "SELECT extension_name, extension_version FROM duckdb_extensions() "
            "WHERE extension_name IN ('iceberg', 'httpfs') ORDER BY extension_name"
        ).fetchall()
    return ", ".join(f"{name} {extension_version}" for name, extension_version in rows)


def log_versions(run_id: str) -> None:
    """Log the version of every client and engine, the checksum mode and the run id."""
    logger.info(
        "VERSIONS duckdb %s (%s), pyiceberg %s, pyarrow %s, s3fs %s, boto3 %s, trino %s, flink %s, mode %s, run %s",
        duckdb.__version__,
        duckdb_extensions(),
        version("pyiceberg"),
        version("pyarrow"),
        version("s3fs"),
        boto3.__version__,
        trino_query("SELECT version()")[0][0],
        cluster_overview().version,
        env("ICEBERG_S3_SPIKE_MODE"),
        run_id,
    )


def main(part: str) -> int:
    """Run one part and log its results.

    Returns:
        The exit code of the part, or 1 when the part itself breaks off. A measured failure gives 0.

    Raises:
        ValueError: If the part is unknown.
    """
    install_redaction()
    if part not in PARTS:
        msg = f"Unknown part {part!r}, expected one of {', '.join(PARTS)}"
        raise ValueError(msg)
    run_id = time.strftime("%Y%m%d-%H%M%S")
    try:
        # The recipe starts no engine for clean.
        if part == "clean":
            logger.info("VERSIONS boto3 %s, run %s", boto3.__version__, run_id)
        else:
            log_versions(run_id)
        return PARTS[part](run_id)
    except Exception as err:  # noqa: BLE001 - a broken part is a spike result, logged without a secret
        emit(Result(part, part, "faalt", describe(err)))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
