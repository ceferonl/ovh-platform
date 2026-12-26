# SPDX-License-Identifier: MPL-2.0
import base64
import hashlib
import io
import time
import traceback
import uuid
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from pydantic import SecretStr
from tests.containers import docker

from srdp.backup.settings import BackupBucketSettings
from srdp.backup.store import MAX_PUT_BYTES, BackupError, S3ObjectStore, open_store
from srdp.setup.garage import GarageTarget, setup_garage

ROOT = Path(__file__).resolve().parents[2]
GARAGE_IMAGE = "dxflrs/garage:v2.4.1@sha256:9c96caa2612d3411acc5b0e6701fb238dbfba33e533a6d7d3d811a4b12d0d020"
KEY_ID = "GK" + "a" * 24
SECRET = "c" * 64


def host_port(name: str, port: int) -> str:
    return docker("port", name, f"{port}/tcp").stdout.decode().split()[0]


@pytest.fixture(scope="module")
def garage_endpoint() -> Iterator[str]:
    """The S3 endpoint of a throwaway Garage with the bucket `backup`."""
    name = f"srdp-test-garage-{uuid.uuid4().hex[:8]}"
    created = docker(
        "create", "--rm", "--name", name, "-p", "127.0.0.1::3900", "-p", "127.0.0.1::3903",
        "-e", f"GARAGE_RPC_SECRET={'e' * 64}", "-e", "GARAGE_ADMIN_TOKEN=synthetic-token", GARAGE_IMAGE,
    )  # fmt: skip
    if created.returncode != 0:
        pytest.skip(f"cannot create Garage in Docker: {created.stderr.decode().strip()}")
    try:
        config = str(ROOT / "deploy" / "docker" / "garage.toml")
        assert docker("cp", config, f"{name}:/etc/garage.toml").returncode == 0
        assert docker("start", name).returncode == 0
        time.sleep(1)
        setup_garage(
            GarageTarget(
                enabled=True,
                admin_url=f"http://{host_port(name, 3903)}",
                bucket="backup",
                admin_token=SecretStr("synthetic-token"),
                writer_key_id=KEY_ID,
                writer_secret=SecretStr(SECRET),
                reader_key_id="GK" + "b" * 24,
                reader_secret=SecretStr("d" * 64),
            )
        )
        yield host_port(name, 3900)
    finally:
        docker("rm", "-f", "-v", name)


def store_with_key(endpoint: str, key_id: str) -> S3ObjectStore:
    return open_store(
        BackupBucketSettings(
            bucket="backup",
            endpoint=endpoint,
            url_style="path",
            region="garage",
            use_ssl=False,
            key_id=key_id,
            secret=SECRET,
        )
    )


@pytest.fixture(scope="module")
def garage(garage_endpoint) -> S3ObjectStore:
    """A store with the writer key of the throwaway Garage."""
    return store_with_key(garage_endpoint, KEY_ID)


@pytest.mark.parametrize(
    ("method", "operation"), [("sizes", "ListObjectsV2"), ("download", "GetObject"), ("upload", "PutObject")]
)
def test_rejected_key_is_not_in_error(garage_endpoint, tmp_path, method, operation):
    """A key that the server rejects gives a BackupError with operation, bucket and code, without the key id."""
    unknown = "GK" + "f" * 24
    store = store_with_key(garage_endpoint, unknown)
    source = tmp_path / "in"
    source.write_bytes(b"synthetic")
    calls = {
        "sizes": lambda: store.sizes("run/"),
        "download": lambda: store.download("run/a", tmp_path / "out"),
        "upload": lambda: store.upload("run/a", source),
    }
    with pytest.raises(BackupError) as error:
        calls[method]()
    assert str(error.value) == f"{operation} on bucket backup failed with AccessDenied"
    assert unknown not in "".join(traceback.format_exception(error.value))


def test_error_on_later_page_is_cleaned():
    """A ClientError on the second page of a listing gives a BackupError without the server message."""

    def pages(**_arguments: str) -> Iterator[dict[str, list[dict[str, object]]]]:
        yield {"Contents": [{"Key": "p/a", "Size": 1}]}
        response = {"Error": {"Code": "SlowDown", "Message": "server text"}}
        raise ClientError(response, "ListObjectsV2")

    client = MagicMock()
    client.exceptions.ClientError = ClientError
    client.get_paginator.return_value.paginate.side_effect = pages
    with pytest.raises(BackupError) as error:
        S3ObjectStore(client, "bucket").sizes("p/")
    assert str(error.value) == "ListObjectsV2 on bucket bucket failed with SlowDown"
    assert "server text" not in "".join(traceback.format_exception(error.value))


def test_round_trip_keeps_bytes(garage, tmp_path):
    """An uploaded file is listed with its size and downloads with the same bytes."""
    content = bytes(range(256)) * 4096
    (tmp_path / "in").write_bytes(content)
    garage.upload("run/lake/a.parquet", tmp_path / "in")
    assert garage.sizes("run/") == {"run/lake/a.parquet": len(content)}
    garage.download("run/lake/a.parquet", tmp_path / "out")
    assert (tmp_path / "out").read_bytes() == content


def test_download_of_gone_object_fails(garage, tmp_path):
    """A download of a key without an object raises BackupError with the key."""
    with pytest.raises(BackupError, match=r"run/gone\.parquet"):
        garage.download("run/gone.parquet", tmp_path / "out")


def test_sizes_reads_every_page():
    """A listing of two pages gives the objects of both."""
    client = MagicMock()
    client.get_paginator.return_value.paginate.return_value = [
        {"Contents": [{"Key": "p/a", "Size": 1}]},
        {"Contents": [{"Key": "p/b", "Size": 2}]},
    ]
    assert S3ObjectStore(client, "bucket").sizes("p/") == {"p/a": 1, "p/b": 2}
    client.get_paginator.return_value.paginate.assert_called_once_with(Bucket="bucket", Prefix="p/")


def test_upload_sends_content_md5(tmp_path):
    """One put carries the base64 MD5 of the file and the whole file."""
    source = tmp_path / "in"
    source.write_bytes(b"synthetic")
    sent: dict[str, object] = {}

    def put_object(**arguments: io.BufferedReader | str) -> None:
        body = arguments.pop("Body")
        sent.update(arguments, content=body.read())

    client = MagicMock()
    client.put_object.side_effect = put_object
    S3ObjectStore(client, "bucket").upload("k", source)
    md5 = base64.b64encode(hashlib.md5(b"synthetic", usedforsecurity=False).digest()).decode()
    assert sent == {"Bucket": "bucket", "Key": "k", "ContentMD5": md5, "content": b"synthetic"}


def test_file_over_one_put_fails(tmp_path):
    """A file over the limit of one PUT raises BackupError with key and size, and sends nothing."""
    source = tmp_path / "large"
    with source.open("wb") as handle:
        handle.truncate(MAX_PUT_BYTES + 1)
    client = MagicMock()
    with pytest.raises(BackupError, match=rf"lake/large.*{MAX_PUT_BYTES + 1}"):
        S3ObjectStore(client, "bucket").upload("lake/large", source)
    client.put_object.assert_not_called()
