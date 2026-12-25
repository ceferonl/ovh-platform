# SPDX-License-Identifier: MPL-2.0
"""The four DuckLake catalogs of each route, each with its own database, roles and data directory."""

from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from ps_settings import SpikeSettings
from psycopg2 import sql
from pydantic import Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

from srdp.io.ducklake import DuckLakeCatalog, DuckLakeSettings, storage_backend_from_env
from srdp.io.extensions import install_extensions
from srdp.ods.tables import OdsSettings, connect
from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases
from srdp.setup.catalog import reconcile_catalog_access

ROUTES = ("batch", "cdc")
CATALOGS = ("werk", "gold", "identity", "sensitive")
ODS_KINDS = ("direct", "split")
EXTENSIONS = "/cache/extensions"
_LAKE_HOST = "lake-db"


class Storage(NamedTuple):
    """The database, the roles and the data directory of one catalog."""

    db: str
    writer: str
    reader: str
    data_path: Path


def storage(route: str, catalog: str) -> Storage:
    """Return the storage of one catalog of a route.

    Raises:
        ValueError: If ``route`` is not in ``ROUTES`` or ``catalog`` is not in ``CATALOGS``.
    """
    _check_name(route, ROUTES)
    _check_name(catalog, CATALOGS)
    db = f"{route}_{catalog}"
    data_path = Path("/gold") / route if catalog == "gold" else Path("/lake/split") / route / catalog
    return Storage(db, f"{db}_writer", f"{db}_reader", data_path)


def list_files(root: Path) -> list[Path]:
    """Return every file below ``root``, in order of its path.

    Raises:
        OSError: If ``root`` or a directory below it cannot be read.
    """
    return sorted(directory / name for directory, _, names in root.walk(on_error=_raise) for name in names)


class AnalystSettings(BaseSettings):
    """The only secret of the analyst: the password of the roles that read ``gold``."""

    model_config = SettingsConfigDict(env_prefix="SPLIT_SPIKE_", env_ignore_empty=True, hide_input_in_errors=True)

    analyst_password: Secret[str]

    def gold(self, route: str) -> DuckLakeCatalog:
        """Return the ``gold`` catalog of a route, read-only."""
        found = storage(route, "gold")
        return _lake(found, found.reader, self.analyst_password)


class SplitSettings(AnalystSettings):
    """The passwords of all roles. Roles of one kind share a password."""

    writer_password: Secret[str]
    reader_password: Secret[str]

    def catalog(self, route: str, catalog: str, *, writer: bool = False) -> DuckLakeCatalog:
        """Return a catalog of a route.

        Args:
            route: One of ``ROUTES``.
            catalog: One of ``CATALOGS``.
            writer: Use the role that writes. The other role attaches the catalog read-only.
        """
        found = storage(route, catalog)
        if writer:
            return _lake(found, found.writer, self.writer_password)
        return self.gold(route) if catalog == "gold" else _lake(found, found.reader, self.reader_password)


def ods(spike: SpikeSettings, route: str, kind: str) -> OdsSettings:
    """Return the connection to an ODS of a route, as the superuser.

    Raises:
        ValueError: If ``route`` is not in ``ROUTES`` or ``kind`` is not in ``ODS_KINDS``.
    """
    _check_name(route, ROUTES)
    _check_name(kind, ODS_KINDS)
    return _superuser(spike, f"{route}_ods_{kind}")


def catalog_db(spike: SpikeSettings, route: str, catalog: str) -> OdsSettings:
    """Return the connection to the Postgres database behind a catalog, as the superuser."""
    return _superuser(spike, storage(route, catalog).db)


def prepare_storage(spike: SpikeSettings, settings: SplitSettings) -> None:
    """Create the databases, roles and data directories of every route, on empty volumes.

    Afterwards a role can connect only to the database of its own catalog.

    Args:
        spike: Settings with the superuser of the lake database.
        settings: The passwords of the roles.
    """
    install_extensions(EXTENSIONS)
    catalogs = [(route, catalog) for route in ROUTES for catalog in CATALOGS]
    targets = {names: _target(storage(*names)) for names in catalogs}
    bootstrap_databases(_setup_settings(spike, settings, list(targets.values())))
    _create_ods_and_revoke_connect(spike)
    for (route, catalog), target in targets.items():
        with closing(connect(catalog_db(spike, route, catalog))) as conn, conn, conn.cursor() as cur:
            reconcile_catalog_access(cur, target)
        settings.catalog(route, catalog, writer=True).initialize()


def _raise(error: OSError) -> None:
    raise error


def _check_name(name: str, known: tuple[str, ...]) -> None:
    if name not in known:
        msg = f"unknown name {name!r}, expected one of {known}"
        raise ValueError(msg)


def _lake(found: Storage, user: str, password: Secret[str]) -> DuckLakeCatalog:
    ducklake = DuckLakeSettings(
        pg_host=_LAKE_HOST,
        pg_user=user,
        pg_password=password.get_secret_value(),
        pg_db=found.db,
        read_only=user == found.reader,
        data_path=str(found.data_path),
        extension_directory=EXTENSIONS,
    )
    return DuckLakeCatalog(ducklake, storage_backend_from_env(ducklake))


def _superuser(spike: SpikeSettings, db: str) -> OdsSettings:
    return spike.lake_admin().model_copy(update={"db": db})


def _target(found: Storage) -> DatabaseTarget:
    return DatabaseTarget(name=found.db, role=found.writer, reader_role=found.reader)


def _setup_settings(spike: SpikeSettings, settings: SplitSettings, targets: list[DatabaseTarget]) -> SetupSettings:
    admin = spike.lake_admin()
    passwords = {}
    for route in ROUTES:
        for catalog in CATALOGS:
            found = storage(route, catalog)
            reader = settings.analyst_password if catalog == "gold" else settings.reader_password
            passwords[found.writer] = settings.writer_password.get_secret_value()
            passwords[found.reader] = reader.get_secret_value()
    return SetupSettings(
        pg_host=admin.host,
        pg_user=admin.user,
        pg_database=admin.db,
        POSTGRES_PASSWORD=admin.password,
        databases=targets,
        passwords=passwords,
    )


def _create_ods_and_revoke_connect(spike: SpikeSettings) -> None:
    """Create the ODS databases, and let no role connect to a database without its own grant."""
    with closing(connect(spike.lake_admin())) as conn:
        # Postgres cannot create a database in a transaction.
        conn.autocommit = True
        with conn.cursor() as cur:
            for route in ROUTES:
                for kind in ODS_KINDS:
                    cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(ods(spike, route, kind).db)))
            cur.execute("SELECT datname FROM pg_database")
            for (name,) in cur.fetchall():
                cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
