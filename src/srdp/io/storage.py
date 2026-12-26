"""Storage backends for the lake data files, with their settings."""

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Annotated, Literal

import duckdb
from pydantic import BaseModel, Field, Secret, StringConstraints, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.extensions import load_extension

logger = logging.getLogger(__name__)


class StorageBackend(ABC):
    """Base class for lake storage backends.

    Each backend defines where the lake stores its Parquet data files
    and how DuckDB connects to that storage.
    """

    @abstractmethod
    def get_base_path(self) -> str:
        """Return the root path of the data files.

        For local storage this is a filesystem path.
        For cloud storage this is a URI (e.g. ``s3://bucket/prefix/``).

        Returns:
            The root path or URI of the data files.
        """

    @abstractmethod
    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Configure a DuckDB connection to access this storage.

        Install and load any required extensions and set any credentials
        needed to reach the storage location.

        Args:
            conn: An open DuckDB connection to configure.
        """


# Compose turns an unset ``${VAR:-}`` into an empty string, which DuckDB would
# read as "use the AWS default". ``env_ignore_empty`` makes an empty variable
# count as unset, and this type also rejects a blank value passed in directly.
RequiredStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class S3StorageSettings(BaseSettings):
    """Where and how to reach the bucket that holds the data files of the lake.

    This class reads the settings of DuckLake, only when ``DUCKLAKE_STORAGE_BACKEND=s3``.
    Every field can be set via an environment variable prefixed with
    ``DUCKLAKE_S3_`` (e.g. ``DUCKLAKE_S3_BUCKET``). ``IcebergS3Settings`` has
    the same fields under another prefix. Endpoint, URL style and region have no AWS
    fallback on purpose: AWS defaults do not work against Scaleway, Hetzner
    or Garage.

    Each process gets one key pair. The deployment decides whether that is a
    read-only key (query-serving apps) or a writer key (Dagster and dbt).
    """

    model_config = SettingsConfigDict(
        env_prefix="DUCKLAKE_S3_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,  # errors end up in logs and must not echo a password or key
    )

    bucket: RequiredStr
    prefix: str = ""
    endpoint: RequiredStr = Field(description="Bare host[:port], e.g. s3.nl-ams.scw.cloud or garage:3900.")
    url_style: Literal["path", "vhost"]
    region: RequiredStr = Field(description="Region used to sign requests, e.g. nl-ams.")
    use_ssl: bool = True
    key_id: RequiredStr
    secret: Secret[RequiredStr]

    @field_validator("endpoint")
    @classmethod
    def _bare_host(cls, endpoint: str) -> str:
        """Refuse a scheme, because DuckDB builds the URL from ``endpoint`` and ``use_ssl``."""
        if "://" in endpoint:
            msg = f"takes a bare host[:port]; choose http or https with {cls.model_config.get('env_prefix')}USE_SSL"
            raise ValueError(msg)
        return endpoint


class IcebergS3Settings(S3StorageSettings):
    """Where and how to reach the bucket that holds the Iceberg warehouse.

    Every field can be set via an environment variable prefixed with ``ICEBERG_S3_`` (e.g. ``ICEBERG_S3_BUCKET``).
    ``prefix`` is the key prefix of the warehouse in Lakekeeper.
    """

    model_config = SettingsConfigDict(env_prefix="ICEBERG_S3_")

    @model_validator(mode="before")
    @classmethod
    def _name_missing(cls, data: dict[str, object]) -> dict[str, object]:
        """Name the variables of missing fields, because the default error names only the fields."""
        require_variables("LAKE_FORMAT=iceberg", "ICEBERG_S3_", required_fields(cls), data)
        return data


def required_fields(model: type[BaseModel]) -> list[str]:
    """Return the names of the fields of ``model`` that have no default."""
    return [name for name, field in model.model_fields.items() if field.is_required()]


def require_variables(setting: str, env_prefix: str, fields: Sequence[str], values: Mapping[str, object]) -> None:
    """Refuse ``values`` that lack one of ``fields``, and name the environment variables to set.

    Args:
        setting: The setting that needs the fields, for the message.
        env_prefix: Prefix of the environment variables.
        fields: Names of the fields that must have a value.
        values: Values by field name.

    Raises:
        ValueError: If a field has no value.
    """
    missing = [f"{env_prefix}{field.upper()}" for field in fields if values.get(field) is None]
    if missing:
        msg = f"{setting} needs {', '.join(missing)}"
        raise ValueError(msg)


# ---------------------------------------------------------------------------
# Storage backend — local filesystem
# ---------------------------------------------------------------------------


class LocalStorageBackend(StorageBackend):
    """Store DuckLake data files on the local filesystem.

    Args:
        base_path: Root directory for file storage. Created automatically
            if it does not exist.
    """

    def __init__(self, base_path: str) -> None:
        """See class docstring for `base_path`."""
        self._base_path = Path(base_path).resolve()
        self._base_path.mkdir(parents=True, exist_ok=True)

    def get_base_path(self) -> str:
        """Return the absolute path to the storage root directory.

        Returns:
            Absolute filesystem path used as DuckLake's DATA_PATH.
        """
        return str(self._base_path)

    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """No-op — local filesystem needs no extra DuckDB configuration.

        Args:
            conn: An open DuckDB connection (unused for local storage).
        """


# ---------------------------------------------------------------------------
# Storage backend — S3-compatible object storage
# ---------------------------------------------------------------------------


class S3StorageBackend(StorageBackend):
    """Store the data files of the lake in an S3-compatible bucket.

    Args:
        settings: Bucket, endpoint and key to use.
    """

    def __init__(self, settings: S3StorageSettings) -> None:
        """See class docstring for `settings`."""
        self._s3 = settings

    @property
    def settings(self) -> S3StorageSettings:
        """The bucket, endpoint and key of this backend."""
        return self._s3

    def get_base_path(self) -> str:
        """Return the ``s3://`` URI of the lake root.

        Returns:
            ``s3://<bucket>/<prefix>/``, or ``s3://<bucket>/`` without a prefix.
        """
        prefix = self._s3.prefix.strip("/")
        path = f"{self._s3.bucket}/{prefix}" if prefix else self._s3.bucket
        return f"s3://{path}/"

    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Load ``httpfs`` and create the S3 secret for this lake.

        The secret is scoped to the lake root, so it is only used for paths
        under ``s3://<bucket>/<prefix>/``.

        Args:
            conn: An open DuckDB connection to configure.
        """
        s3 = self._s3
        load_extension(conn, "httpfs")
        conn.execute(
            "CREATE OR REPLACE SECRET ducklake_s3 ("
            "TYPE s3, "
            f"KEY_ID {sql_string(s3.key_id)}, "
            f"SECRET {sql_string(s3.secret.get_secret_value())}, "
            f"ENDPOINT {sql_string(s3.endpoint)}, "
            f"URL_STYLE {sql_string(s3.url_style)}, "
            f"REGION {sql_string(s3.region)}, "
            f"USE_SSL {str(s3.use_ssl).lower()}, "
            f"SCOPE {sql_string(self.get_base_path())})"
        )
        logger.info("Configured S3 secret for %s (endpoint=%s).", self.get_base_path(), s3.endpoint)


def sql_string(value: str) -> str:
    """Quote ``value`` as a SQL string literal, doubling embedded quotes."""
    escaped = value.replace("'", "''")
    return f"'{escaped}'"


def sql_identifier(name: str) -> str:
    """Quote ``name`` as a SQL identifier, doubling embedded quotes."""
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def get_storage_backend(
    backend: Literal["local", "s3"], data_path: str, s3: S3StorageSettings | None
) -> StorageBackend:
    """Build the storage backend that ``backend`` selects.

    Args:
        backend: ``local`` or ``s3``.
        data_path: Root directory for ``local``.
        s3: Bucket, endpoint and key for ``s3``.

    Returns:
        The configured storage backend.

    Raises:
        ValueError: If ``s3`` is selected without ``s3`` settings.
    """
    if backend == "s3":
        if s3 is None:
            msg = "storage backend 's3' needs S3StorageSettings"
            raise ValueError(msg)
        return S3StorageBackend(s3)
    return LocalStorageBackend(data_path)
