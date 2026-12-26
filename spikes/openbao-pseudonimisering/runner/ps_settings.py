# SPDX-License-Identifier: MPL-2.0
"""Settings of the spike, and the storage of each run."""

from pathlib import Path
from typing import NamedTuple

from psycopg2.extensions import make_dsn
from pydantic import Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, storage_backend_from_env
from srdp.ods.tables import OdsSettings

ENV_PREFIX = "OPENBAO_SPIKE_"
RUNS = ("bron", "pseudo", "storing")
_LAKE_HOST = "lake-db"
_LAKE_USER = "spike"
_ADMIN_DB = "spike"


class RunPaths(NamedTuple):
    """The databases and directories of one run."""

    catalog_db: str
    ods_db: str
    data_path: Path
    workdir: Path


def run_paths(run: str) -> RunPaths:
    """Return the storage of a run.

    Raises:
        ValueError: If ``run`` is not one of ``RUNS``.
    """
    if run not in RUNS:
        msg = f"unknown run {run!r}, expected one of {RUNS}"
        raise ValueError(msg)
    return RunPaths(f"catalog_{run}", f"ods_{run}", Path("/lake") / run, Path("/work") / run)


class SpikeSettings(BaseSettings):
    """The secrets of the spike. The tokens and keys exist after the vaults are set up."""

    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    pg_password: Secret[str]
    klant_token: Secret[str] | None = None
    klant_unseal_key: Secret[str] | None = None
    seal_token: Secret[str] | None = None
    seal_accessor: Secret[str] | None = None
    kluis_token: Secret[str] | None = None
    pipeline_token: Secret[str] | None = None

    def required(self, name: str) -> str:
        """Return the value of a secret.

        Args:
            name: Name of the field.

        Raises:
            ValueError: If the secret is not set.
        """
        secret = getattr(self, name)
        if secret is None:
            msg = f"{ENV_PREFIX}{name.upper()} is not set"
            raise ValueError(msg)
        return secret.get_secret_value()

    def source_dsn(self) -> str:
        """Return the connection string of the source Postgres, with its password."""
        return make_dsn(host="hr-source", dbname="hr", user="hr", password=self.pg_password.get_secret_value())

    def lake_admin(self) -> OdsSettings:
        """Return the connection that creates and drops the databases of the runs."""
        return self._lake_db(_ADMIN_DB)

    def ods(self, run: str) -> OdsSettings:
        """Return the connection to the ODS of a run."""
        return self._lake_db(run_paths(run).ods_db)

    def catalog(self, run: str) -> OdsSettings:
        """Return the connection to the Postgres database behind the DuckLake catalog of a run."""
        return self._lake_db(run_paths(run).catalog_db)

    def lake(self, run: str) -> DuckLakeCatalog:
        """Return the DuckLake catalog of a run, with its data files in the directory of the run."""
        paths = run_paths(run)
        ducklake = DuckLakeSettings(
            pg_host=_LAKE_HOST,
            pg_user=_LAKE_USER,
            pg_password=self.pg_password.get_secret_value(),
            pg_db=paths.catalog_db,
            data_path=str(paths.data_path),
        )
        return DuckLakeCatalog(ducklake, storage_backend_from_env(ducklake))

    def _lake_db(self, name: str) -> OdsSettings:
        return OdsSettings(host=_LAKE_HOST, db=name, user=_LAKE_USER, password=self.pg_password.get_secret_value())
