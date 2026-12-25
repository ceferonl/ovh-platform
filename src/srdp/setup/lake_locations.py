"""Config check of ``srdp-setup``: DuckLake and the Iceberg warehouse each have a place of their own.

The maintenance of DuckLake deletes the Parquet files below its data path that its catalog does not know.
"""

from typing import Annotated, Literal, NamedTuple

from pydantic import Field, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict

BucketName = Annotated[str, StringConstraints(strip_whitespace=True)]


class S3Location(NamedTuple):
    """A bucket and the key prefix below which one table format keeps its files."""

    bucket: str
    prefix: str

    @property
    def root(self) -> str:
        """The start of every key at this location: the prefix with one ``/`` after it, or nothing."""
        prefix = self.prefix.strip("/")
        return f"{prefix}/" if prefix else ""

    def __str__(self) -> str:
        """Return the ``s3://`` URI."""
        return f"s3://{self.bucket}/{self.root}"

    def overlaps(self, other: "S3Location") -> bool:
        """Tell whether one location lies in the other. Only the bucket and the prefix count, not the endpoint."""
        return self.bucket == other.bucket and (self.root.startswith(other.root) or other.root.startswith(self.root))


class LakeLocations(BaseSettings):
    """The S3 locations of both table formats, from the variables that the clients of the lake read.

    An empty variable counts as unset.
    """

    model_config = SettingsConfigDict(env_ignore_empty=True, extra="ignore")

    ducklake_backend: Literal["local", "s3"] = Field(default="local", validation_alias="DUCKLAKE_STORAGE_BACKEND")
    ducklake_bucket: BucketName = Field(default="", validation_alias="DUCKLAKE_S3_BUCKET")
    ducklake_prefix: str = Field(default="", validation_alias="DUCKLAKE_S3_PREFIX")
    iceberg_bucket: BucketName = Field(default="", validation_alias="ICEBERG_S3_BUCKET")
    iceberg_prefix: str = Field(default="", validation_alias="ICEBERG_S3_PREFIX")

    @property
    def ducklake(self) -> S3Location | None:
        """The location of DuckLake, or None when it keeps its files on local storage."""
        if self.ducklake_backend != "s3" or not self.ducklake_bucket:
            return None
        return S3Location(self.ducklake_bucket, self.ducklake_prefix)

    @property
    def iceberg(self) -> S3Location | None:
        """The location of the Iceberg warehouse, or None when the deploy has none."""
        return S3Location(self.iceberg_bucket, self.iceberg_prefix) if self.iceberg_bucket else None


def check_lake_locations(locations: LakeLocations) -> None:
    """Refuse one S3 location for both table formats, also when only one format is in use.

    Args:
        locations: The locations of the deploy.

    Raises:
        ValueError: If one location is equal to the other or lies in it.
    """
    ducklake, iceberg = locations.ducklake, locations.iceberg
    if ducklake is None or iceberg is None or not ducklake.overlaps(iceberg):
        return
    msg = (
        f"DuckLake (DUCKLAKE_S3_BUCKET and DUCKLAKE_S3_PREFIX, {ducklake}) and the Iceberg warehouse "
        f"(ICEBERG_S3_BUCKET and ICEBERG_S3_PREFIX, {iceberg}) overlap, and each can delete files of the other. "
        "Choose another bucket or prefix for one of them."
    )
    raise ValueError(msg)
