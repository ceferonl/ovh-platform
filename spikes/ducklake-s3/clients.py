# SPDX-License-Identifier: MPL-2.0
"""One S3 client against the spike bucket (#368): write, read, list and delete a small file.

Usage: ``python clients.py <client>``, with client ``dlt-s3fs``, ``boto3``, ``duckdb-httpfs`` or ``polars``.
``spike.py`` starts this file once for each row of ``cases.CLIENT_MATRIX``, in its own uv environment.
This file imports only the packages of the client that it runs.
"""

import logging
import os
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Protocol

from cases import Result, clip, redact, result_line, virtual_host_endpoint

if TYPE_CHECKING:
    import duckdb
    import s3fs
    from botocore.client import BaseClient

logger = logging.getLogger(__name__)

ERROR_LENGTH = 400
# Shorter values are not real secrets, and replacing them would garble every log line.
MIN_SECRET_LENGTH = 8
ROW_COUNT = 10
EXTRA_PACKAGES = ("botocore", "s3fs", "pyarrow")
MAIN_PACKAGE = {"dlt-s3fs": "dlt", "boto3": "boto3", "duckdb-httpfs": "duckdb", "polars": "polars"}
ROWS = [
    {"person_id": number, "org": "HHS-ICT", "name": f"Person{number}", "scale": number} for number in range(ROW_COUNT)
]
CSV_BODY = "person_id,org,name,scale\n" + "".join(f"{r['person_id']},HHS-ICT,{r['name']},{r['scale']}\n" for r in ROWS)
Steps = dict[str, Callable[[], str]]


@dataclass(frozen=True)
class Settings:
    """The bucket, the key and the prefix of one run."""

    bucket: str
    endpoint: str
    region: str
    key_id: str
    secret: str = field(repr=False)
    prefix: str

    def url(self, name: str) -> str:
        """Return the ``s3://`` URL of a name under the prefix."""
        return f"s3://{self.bucket}/{self.prefix}{name}"


class Client(Protocol):
    """A client under test: the steps that it runs, in order."""

    def steps(self) -> Steps:
        """Return the steps by name. A step returns its detail and raises on failure."""
        ...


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


def secret_values() -> set[str]:
    """Return every access key id, secret and password in the environment of the process."""
    return {
        value
        for name, value in os.environ.items()
        if len(value) >= MIN_SECRET_LENGTH and name.endswith(("_ACCESS_KEY_ID", "_SECRET_ACCESS_KEY", "_PG_PASSWORD"))
    }


def install_redaction() -> None:
    """Log to stdout through a ``RedactFilter``."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    redact_filter = RedactFilter(secret_values())
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact_filter)


def env(name: str) -> str:
    """Return a non-empty environment variable.

    Raises:
        KeyError: If the variable is missing or empty.
    """
    value = os.environ.get(name, "")
    if not value:
        msg = f"{name} is missing or empty, run the spike through just spike-ducklake-run clients"
        raise KeyError(msg)
    return value


def settings_from_env(client: str) -> Settings:
    """Return the settings of this run from the environment that ``spike.py`` passes."""
    return Settings(
        bucket=env("DUCKLAKE_S3_SPIKE_S3_BUCKET"),
        endpoint=env("DUCKLAKE_S3_SPIKE_S3_ENDPOINT"),
        region=env("DUCKLAKE_S3_SPIKE_S3_REGION"),
        key_id=env("DUCKLAKE_S3_SPIKE_ACCESS_KEY_ID"),
        secret=env("DUCKLAKE_S3_SPIKE_SECRET_ACCESS_KEY"),
        prefix=f"clients/{client}/{env('DUCKLAKE_S3_SPIKE_RUN_ID')}/",
    )


def check_rows(rows: int) -> str:
    """Return the detail ``rows=<n>``.

    Raises:
        ValueError: If the count is not ``ROW_COUNT``.
    """
    if rows != ROW_COUNT:
        msg = f"read {rows} rows, expected {ROW_COUNT}"
        raise ValueError(msg)
    return f"rows={rows}"


class Boto3Client:
    """The boto3 S3 client. It has no Parquet writer, so the file is a CSV of the same ten rows."""

    def __init__(self, settings: Settings) -> None:
        """Store the settings."""
        self.settings = settings
        self.key = f"{settings.prefix}rows.csv"

    def client(self) -> "BaseClient":
        """Return an S3 client. It leaves the checksum settings to the environment."""
        import boto3  # noqa: PLC0415 - only this client installs boto3
        from botocore.config import Config  # noqa: PLC0415

        return boto3.client(
            "s3",
            endpoint_url=self.settings.endpoint,
            region_name=self.settings.region,
            aws_access_key_id=self.settings.key_id,
            aws_secret_access_key=self.settings.secret,
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}, retries={"max_attempts": 1}),
        )

    def write(self) -> str:
        """Put the CSV object."""
        self.client().put_object(Bucket=self.settings.bucket, Key=self.key, Body=CSV_BODY.encode())
        return f"put {self.key}"

    def read(self) -> str:
        """Get the CSV object and count its rows."""
        body = self.client().get_object(Bucket=self.settings.bucket, Key=self.key)["Body"].read().decode()
        return check_rows(len(body.splitlines()) - 1)

    def listing(self) -> str:
        """List the prefix and check that it holds the object."""
        response = self.client().list_objects_v2(Bucket=self.settings.bucket, Prefix=self.settings.prefix)
        keys = [item["Key"] for item in response.get("Contents", [])]
        if self.key not in keys:
            msg = f"{self.key} is not in the listing: {keys}"
            raise LookupError(msg)
        return f"keys={len(keys)}"

    def delete(self) -> str:
        """Delete the object."""
        self.client().delete_object(Bucket=self.settings.bucket, Key=self.key)
        return f"deleted {self.key}"

    def steps(self) -> Steps:
        """Return the four steps."""
        return {"write": self.write, "read": self.read, "list": self.listing, "delete": self.delete}


class DuckdbClient:
    """DuckDB with httpfs. SQL has no delete, so ``spike.py clean`` removes the file."""

    def __init__(self, settings: Settings) -> None:
        """Store the settings."""
        self.settings = settings
        self.url = settings.url("rows.parquet")

    def connection(self) -> "duckdb.DuckDBPyConnection":
        """Return a DuckDB connection with httpfs and the S3 secret."""
        import duckdb  # noqa: PLC0415 - only this client installs duckdb

        con = duckdb.connect()
        con.execute("INSTALL httpfs; LOAD httpfs")
        con.execute(
            "CREATE SECRET spike_s3 (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'vhost', USE_SSL ?)",
            [
                self.settings.key_id,
                self.settings.secret,
                self.settings.region,
                self.settings.endpoint.split("://", 1)[1],
                self.settings.endpoint.startswith("https://"),
            ],
        )
        return con

    def write(self) -> str:
        """Copy ten rows to a Parquet object."""
        query = (
            "SELECT range AS person_id, 'HHS-ICT' AS org, 'Person' || range AS name, range AS scale "  # noqa: S608 - constants only
            f"FROM range({ROW_COUNT})"
        )
        # The URL is built from constants and the run id; COPY takes no parameter for its target.
        self.connection().execute(f"COPY ({query}) TO '{self.url}' (FORMAT parquet)")
        return f"copied to {self.url}"

    def read(self) -> str:
        """Read the Parquet object and count its rows."""
        row = self.connection().execute("SELECT count(*) FROM read_parquet(?)", [self.url]).fetchone()
        return check_rows(int(row[0]) if row else 0)

    def listing(self) -> str:
        """List the prefix with ``glob`` and check that it holds the object."""
        pattern = self.settings.url("*")
        files = [item[0] for item in self.connection().execute("SELECT file FROM glob(?)", [pattern]).fetchall()]
        if self.url not in files:
            msg = f"{self.url} is not in the listing: {files}"
            raise LookupError(msg)
        return f"files={len(files)}"

    def steps(self) -> Steps:
        """Return the steps. DuckDB has no delete."""
        return {"write": self.write, "read": self.read, "list": self.listing}


class PolarsClient:
    """Polars with its own object store reader. It has no delete, so ``spike.py clean`` removes the file."""

    def __init__(self, settings: Settings) -> None:
        """Store the settings."""
        self.settings = settings
        self.url = settings.url("rows.parquet")
        self.options = {
            "aws_access_key_id": settings.key_id,
            "aws_secret_access_key": settings.secret,
            "aws_region": settings.region,
            "aws_endpoint_url": virtual_host_endpoint(settings.endpoint, settings.bucket),
            "aws_virtual_hosted_style_request": "true",
        }

    def write(self) -> str:
        """Write ten rows to a Parquet object."""
        import polars as pl  # noqa: PLC0415 - only this client installs polars

        pl.DataFrame(ROWS).write_parquet(self.url, storage_options=self.options)
        return f"wrote {self.url}"

    def read(self) -> str:
        """Scan the Parquet object and count its rows."""
        import polars as pl  # noqa: PLC0415

        frame = pl.scan_parquet(self.url, storage_options=self.options).collect()
        return check_rows(frame.height)

    def listing(self) -> str:
        """List the prefix through a glob scan that returns the file paths."""
        import polars as pl  # noqa: PLC0415

        paths = (
            pl.scan_parquet(self.settings.url("*.parquet"), storage_options=self.options, include_file_paths="path")
            .select("path")
            .unique()
            .collect()["path"]
            .to_list()
        )
        if self.url not in paths:
            msg = f"{self.url} is not in the listing: {paths}"
            raise LookupError(msg)
        return f"files={len(paths)}"

    def steps(self) -> Steps:
        """Return the steps. Polars has no delete."""
        return {"write": self.write, "read": self.read, "list": self.listing}


class DltClient:
    """A dlt pipeline to the filesystem destination, read back with s3fs."""

    def __init__(self, settings: Settings) -> None:
        """Store the settings."""
        self.settings = settings
        self.root = f"{settings.bucket}/{settings.prefix}"

    def filesystem(self) -> "s3fs.S3FileSystem":
        """Return an s3fs file system. It leaves the checksum settings to the environment."""
        import s3fs  # noqa: PLC0415 - only this client installs s3fs

        return s3fs.S3FileSystem(
            key=self.settings.key_id,
            secret=self.settings.secret,
            endpoint_url=self.settings.endpoint,
            client_kwargs={"region_name": self.settings.region},
        )

    def write(self) -> str:
        """Load ten rows with a dlt pipeline as Parquet."""
        import dlt  # noqa: PLC0415 - only this client installs dlt
        from dlt.destinations import filesystem  # noqa: PLC0415

        destination = filesystem(
            bucket_url=f"s3://{self.root}".rstrip("/"),
            credentials={
                "aws_access_key_id": self.settings.key_id,
                "aws_secret_access_key": self.settings.secret,
                "endpoint_url": self.settings.endpoint,
                "region_name": self.settings.region,
            },
        )
        pipeline = dlt.pipeline(
            pipeline_name="spike_clients",
            destination=destination,
            dataset_name="people_set",
            pipelines_dir=tempfile.mkdtemp(),
        )
        info = pipeline.run(ROWS, table_name="people", loader_file_format="parquet")
        return f"loaded {len(info.loads_ids)} load"

    def read(self) -> str:
        """Read the Parquet object that dlt wrote with s3fs and pyarrow."""
        import pyarrow.parquet as pq  # noqa: PLC0415 - dlt[parquet] installs pyarrow

        fs = self.filesystem()
        files = fs.glob(f"{self.root}people_set/people/*.parquet")
        if not files:
            msg = f"no Parquet file under {self.root}people_set/people/"
            raise LookupError(msg)
        return check_rows(sum(pq.read_table(path, filesystem=fs).num_rows for path in files))

    def listing(self) -> str:
        """List the prefix with s3fs."""
        paths = self.filesystem().find(self.root)
        if not paths:
            msg = f"nothing under {self.root}"
            raise LookupError(msg)
        return f"files={len(paths)}"

    def delete(self) -> str:
        """Delete the prefix with s3fs."""
        self.filesystem().rm(self.root, recursive=True)
        return f"deleted {self.root}"

    def steps(self) -> Steps:
        """Return the four steps."""
        return {"write": self.write, "read": self.read, "list": self.listing, "delete": self.delete}


CLIENTS: dict[str, Callable[[Settings], Client]] = {
    "dlt-s3fs": DltClient,
    "boto3": Boto3Client,
    "duckdb-httpfs": DuckdbClient,
    "polars": PolarsClient,
}


def log_versions(client: str) -> None:
    """Log ``VERSIONS <package> <version>`` for the main package and for the packages that are installed."""
    for package in (MAIN_PACKAGE[client], *EXTRA_PACKAGES):
        try:
            logger.info("VERSIONS %s %s", package, version(package))
        except PackageNotFoundError:
            continue


def run_step(case: str, checksum_env: str, action: Callable[[], str]) -> Result:
    """Run one step and judge it: ``werkt`` when it returns, ``faalt`` with the redacted error when it raises."""
    prefix = f"checksum_env={checksum_env}"
    try:
        detail = action()
    except Exception as err:  # noqa: BLE001 - a failing client is a spike result, logged without a secret
        return Result(
            "clients", case, "faalt", f"{prefix}; {clip(f'{type(err).__name__}: {err}', secret_values(), ERROR_LENGTH)}"
        )
    return Result("clients", case, "werkt", f"{prefix}; {clip(detail, secret_values(), ERROR_LENGTH)}")


def main(client: str) -> int:
    """Run the steps of one client and log one result for each.

    Returns:
        0 after the last step, whatever the results are.

    Raises:
        ValueError: If the client is unknown.
    """
    install_redaction()
    if client not in CLIENTS:
        msg = f"Unknown client {client!r}, expected one of {', '.join(CLIENTS)}"
        raise ValueError(msg)
    log_versions(client)
    label = env("DUCKLAKE_S3_SPIKE_CLIENT_LABEL")
    checksum_env = os.environ.get("AWS_REQUEST_CHECKSUM_CALCULATION", "unset")
    for step, action in CLIENTS[client](settings_from_env(client)).steps().items():
        logger.info("%s", result_line(run_step(f"{client} {label} {step}", checksum_env, action)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
