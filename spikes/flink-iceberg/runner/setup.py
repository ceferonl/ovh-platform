# SPDX-License-Identifier: MPL-2.0
"""Create the bucket and the Lakekeeper warehouse of the spike. Needs an empty Lakekeeper."""

import json
import urllib.error
import urllib.request

from lake import CATALOG_URL, S3Settings
from pyarrow import fs

BUCKET = "flink-spike"
WAREHOUSE = "flink"
PROJECT_ID = "00000000-0000-0000-0000-000000000000"


def _post(path: str, body: dict[str, object]) -> str:
    """POST a JSON body to Lakekeeper and return the response text.

    Raises:
        RuntimeError: If Lakekeeper answers with an HTTP error, with its message.
    """
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        f"{CATALOG_URL}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.read().decode()
    except urllib.error.HTTPError as err:
        msg = f"POST {path}: HTTP {err.code} {err.read().decode()}"
        raise RuntimeError(msg) from err


def create_warehouse(s3: S3Settings) -> None:
    """Create the bucket and a warehouse without STS and without remote signing."""
    fs.S3FileSystem(
        access_key=s3.access_key_id.get_secret_value(),
        secret_key=s3.secret_access_key.get_secret_value(),
        endpoint_override=s3.endpoint,
        region=s3.region,
        force_virtual_addressing=False,
        allow_bucket_creation=True,
    ).create_dir(BUCKET)
    _post("/management/v1/bootstrap", {"accept-terms-of-use": True})
    _post(
        "/management/v1/warehouse",
        {
            "warehouse-name": WAREHOUSE,
            "project-id": PROJECT_ID,
            "storage-profile": {
                "type": "s3",
                "bucket": BUCKET,
                "key-prefix": WAREHOUSE,
                "endpoint": s3.endpoint,
                "region": s3.region,
                "path-style-access": True,
                "flavor": "s3-compat",
                "sts-enabled": False,
                "remote-signing-enabled": False,
            },
            "storage-credential": {
                "type": "s3",
                "credential-type": "access-key",
                "aws-access-key-id": s3.access_key_id.get_secret_value(),
                "aws-secret-access-key": s3.secret_access_key.get_secret_value(),
            },
            "delete-profile": {"type": "hard"},
        },
    )
