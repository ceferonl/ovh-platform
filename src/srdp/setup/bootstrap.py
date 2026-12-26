"""Idempotent Postgres database/role bootstrap, from the ``[setup]`` table of ``srdp.toml``.

Role passwords come from ``SETUP_PASSWORDS__<ROLE>``. Every run also resets them.
"""

import logging
import time
from pathlib import Path
from typing import Annotated

import psycopg2
import psycopg2.extensions
from psycopg2 import sql
from psycopg2.extensions import encrypt_password
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from srdp.setup.config import CONFIG_PATH, setup_sources
from srdp.setup.garage import GarageTarget
from srdp.setup.lakekeeper import OPENFGA, LakekeeperSetup

logger = logging.getLogger(__name__)

# The databases of Lakekeeper and its authorization model, off without Lakekeeper.
LAKEKEEPER_DATABASES = ("lakekeeper", "openfga")
# Per connection attempt, so an unreachable host fails fast and the retry loop,
# not a hanging socket, decides how long setup waits.
CONNECT_TIMEOUT_SECONDS = 5
CONNECT_ATTEMPTS = 40
CONNECT_RETRY_DELAY_SECONDS = 3.0
# The longest setup waits for Postgres. The chart's setup.activeDeadlineSeconds
# must cover it plus the Garage step's wait, a test checks.
DATABASE_WAIT_SECONDS = CONNECT_ATTEMPTS * (CONNECT_TIMEOUT_SECONDS + CONNECT_RETRY_DELAY_SECONDS)


# Lowercase, and within Postgres's 63-byte identifier limit, since a longer
# name is truncated on creation and never matched again.
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z_][a-z0-9_]{0,62}$")]


class DatabaseTarget(BaseModel):
    """One database (and optionally its own role) the setup service ensures exists."""

    model_config = ConfigDict(extra="forbid")

    name: Identifier
    # Lowercase, SETUP_PASSWORDS__<ROLE> keys are lowercased.
    # None reuses the superuser as owner.
    role: Identifier | None = None
    # A role that can only read. Setup grants it SELECT on every table the owner creates.
    reader_role: Identifier | None = None
    # False leaves the target out of setup, checks included.
    enabled: bool = True
    # False keeps the reader grants but creates no DuckLake tables.
    ducklake_catalog: bool = True

    @property
    def roles(self) -> tuple[str, ...]:
        """The roles of this target, the owner first."""
        return tuple(role for role in (self.role, self.reader_role) if role is not None)

    @model_validator(mode="after")
    def _check_reader(self) -> "DatabaseTarget":
        if self.reader_role is not None and self.role is None:
            msg = f"Database '{self.name}' has a `reader_role`, so it needs a `role` that owns it."
            raise ValueError(msg)
        if self.reader_role is not None and self.reader_role == self.role:
            msg = f"Database '{self.name}' uses '{self.role}' as owner and as reader, give the reader its own role."
            raise ValueError(msg)
        return self


class SetupSettings(BaseSettings):
    """Superuser connection, database targets, and per-role passwords."""

    model_config = SettingsConfigDict(
        env_prefix="SETUP_",
        env_nested_delimiter="__",
        # Split only once, so a role named a__b still maps to passwords["a__b"].
        env_nested_max_split=1,
        toml_file=CONFIG_PATH,
        toml_table_header=("setup",),
        extra="forbid",
        # The input holds role passwords and Garage's keys.
        hide_input_in_errors=True,
    )

    pg_host: str = Field(default="postgres")
    pg_port: int = Field(default=5432)
    pg_user: str = Field(default="postgres")
    pg_database: str = Field(default="postgres", min_length=1)
    pg_password: SecretStr = Field(validation_alias="POSTGRES_PASSWORD")
    # The DuckLake data volume, when this deployment mounts it into setup (Compose does).
    data_dir: Path | None = Field(default=None)
    databases: list[DatabaseTarget]
    # False for a managed Postgres. Setup then only checks the databases.
    manage_databases: bool = True
    # The optional role of the monitoring profile's postgres-exporter. It gets no database.
    monitoring_role: Identifier | None = None
    # False grants the monitoring role no pg_monitor, for an admin that cannot grant it.
    monitoring_pg_monitor: bool = True
    # Keyed by role name, e.g. SETUP_PASSWORDS__MARQUEZ -> passwords["marquez"].
    passwords: dict[str, SecretStr] = Field(default_factory=dict)
    # The optional Garage step, [setup.garage] plus SETUP_GARAGE__* secrets.
    garage: GarageTarget = Field(default_factory=GarageTarget)
    # The optional Lakekeeper, [setup.lakekeeper]. Its profile in COMPOSE_PROFILES turns it on in Compose.
    lakekeeper: LakekeeperSetup = Field(default_factory=LakekeeperSetup)
    compose_profiles: str | None = Field(default=None, validation_alias="COMPOSE_PROFILES")
    # The same variable configures Lakekeeper itself, see check_authz_backend.
    lakekeeper_authz_backend: str = Field(default=OPENFGA, validation_alias="LAKEKEEPER_AUTHZ_BACKEND")
    # Empty when the key is empty, see check_lakekeeper_keys. Setup gets no key.
    lakekeeper_encryption_key_set: str = Field(default="", validation_alias="LAKEKEEPER_ENCRYPTION_KEY_SET")
    openfga_preshared_key_set: str = Field(default="", validation_alias="OPENFGA_PRESHARED_KEY_SET")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003 -- fixed hook signature
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read init kwargs, then env vars, then the TOML config file."""
        return setup_sources(settings_cls, init_settings)

    # Stands before _check_targets, because validators run in this order and that one checks the databases turned on here.
    @model_validator(mode="after")
    def _turn_on_lakekeeper(self) -> "SetupSettings":
        """Turn on Lakekeeper with its Compose profile, and its databases and Garage keys with Lakekeeper."""
        self.lakekeeper = self.lakekeeper.with_profiles(self.compose_profiles)
        if not self.lakekeeper.enabled:
            return self
        missing = sorted(set(LAKEKEEPER_DATABASES) - {target.name for target in self.databases})
        if missing:
            msg = f"Lakekeeper is on, but [[setup.databases]] has no {', '.join(missing)}."
            raise ValueError(msg)
        self.databases = [
            target.model_copy(update={"enabled": True}) if target.name in LAKEKEEPER_DATABASES else target
            for target in self.databases
        ]
        if self.garage.enabled:
            self.garage.check_iceberg()
        return self

    @model_validator(mode="after")
    def _check_targets(self) -> "SetupSettings":
        names = [target.name for target in self.databases]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            msg = f"Duplicate database names in setup config: {', '.join(duplicates)}."
            raise ValueError(msg)

        roles = [role for target in self.databases for role in target.roles]
        if self.pg_user in roles:
            msg = f"Role '{self.pg_user}' is the superuser, leave `role` out to use it."
            raise ValueError(msg)
        shared = sorted({role for role in roles if roles.count(role) > 1})
        if shared:
            msg = f"Role(s) {', '.join(shared)} belong to more than one database, give each database its own roles."
            raise ValueError(msg)

        if self.monitoring_role == self.pg_user:
            msg = f"Role '{self.pg_user}' is the superuser, it cannot be the `monitoring_role`."
            raise ValueError(msg)
        if self.monitoring_role in roles:
            msg = f"`monitoring_role` '{self.monitoring_role}' is also a database role, give it its own name."
            raise ValueError(msg)

        if not self.manage_databases:
            return self

        required = [role for target in self.databases if target.enabled for role in target.roles]
        if self.monitoring_role is not None:
            required.append(self.monitoring_role)
        missing = sorted(
            role for role in required if not (role in self.passwords and self.passwords[role].get_secret_value())
        )
        if missing:
            env_vars = ", ".join(f"SETUP_PASSWORDS__{role.upper()}" for role in missing)
            msg = f"No password set for enabled role(s) {', '.join(missing)}. Set {env_vars}."
            raise ValueError(msg)
        return self


def _role_exists(cur: psycopg2.extensions.cursor, role: str) -> bool:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
    return cur.fetchone() is not None


def _database_exists(cur: psycopg2.extensions.cursor, database: str) -> bool:
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (database,))
    return cur.fetchone() is not None


def _ensure_role(cur: psycopg2.extensions.cursor, role: str, settings: SetupSettings) -> None:
    """Create ``role`` with login, or reset its password when it exists."""
    # Hashed client-side, so a logged statement never holds the plain password.
    password = encrypt_password(settings.passwords[role].get_secret_value(), role, cur, "scram-sha-256")
    identifier = sql.Identifier(role)
    if _role_exists(cur, role):
        cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD %s").format(identifier), (password,))
        logger.info("Role '%s' already exists, password reconciled.", role)
    else:
        cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD %s").format(identifier), (password,))
        logger.info("Created role '%s'.", role)


def _reconcile_owner(cur: psycopg2.extensions.cursor, database: str, owner: str) -> None:
    """Hand ``database`` to ``owner`` when someone else owns it, as on an install from before the role split."""
    cur.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (database,))
    row = cur.fetchone()
    if row is not None and row[0] != owner:
        cur.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(sql.Identifier(database), sql.Identifier(owner)))
        logger.info("Database '%s' now belongs to '%s' (was '%s').", database, owner, row[0])


def _restrict_connect(cur: psycopg2.extensions.cursor, target: DatabaseTarget) -> None:
    """Let only the target's own roles connect, because Postgres lets every role connect by default."""
    database = sql.Identifier(target.name)
    cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(database))
    for role in target.roles:
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, sql.Identifier(role)))


def ensure_target(cur: psycopg2.extensions.cursor, target: DatabaseTarget, settings: SetupSettings) -> None:
    """Idempotently create one target's roles and database, and reconcile passwords, owner and connect rights.

    Args:
        cur: An autocommit cursor connected as the Postgres superuser.
        target: The database (and optional roles) to ensure exists.
        settings: Validated settings, holding the role passwords.
    """
    for role in target.roles:
        _ensure_role(cur, role, settings)

    owner = target.role or settings.pg_user
    if _database_exists(cur, target.name):
        logger.info("Database '%s' already exists.", target.name)
        _reconcile_owner(cur, target.name, owner)
    else:
        cur.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(target.name), sql.Identifier(owner)),
        )
        logger.info("Created database '%s' (owner '%s').", target.name, owner)
    _restrict_connect(cur, target)


def ensure_monitoring_role(cur: psycopg2.extensions.cursor, settings: SetupSettings) -> None:
    """Idempotently create the monitoring role with login.

    With ``monitoring_pg_monitor`` on, the role also becomes a member of ``pg_monitor``.
    With it off, an existing membership stays.

    Args:
        cur: An autocommit cursor connected as the Postgres admin.
        settings: Validated settings with ``monitoring_role`` set and its password.
    """
    role = settings.monitoring_role
    if role is None:
        return
    _ensure_role(cur, role, settings)
    if not settings.monitoring_pg_monitor:
        logger.info("Role '%s' gets no pg_monitor, monitoring_pg_monitor is off.", role)
        return
    cur.execute(sql.SQL("GRANT pg_monitor TO {}").format(sql.Identifier(role)))
    logger.info("Role '%s' is a member of pg_monitor.", role)


def check_targets(cur: psycopg2.extensions.cursor, settings: SetupSettings) -> None:
    """Fail unless every enabled target database and the monitoring role already exist.

    Used when ``manage_databases`` is off. It changes nothing.

    Args:
        cur: A cursor connected to Postgres.
        settings: Validated settings, holding the targets.

    Raises:
        RuntimeError: If one or more databases are missing.
    """
    missing = [
        target.name for target in settings.databases if target.enabled and not _database_exists(cur, target.name)
    ]
    if missing:
        msg = f"Database(s) {', '.join(missing)} do not exist, and manage_databases is off. Create them first."
        raise RuntimeError(msg)
    if settings.monitoring_role is not None and not _role_exists(cur, settings.monitoring_role):
        msg = f"Role '{settings.monitoring_role}' does not exist, and manage_databases is off. Create it first."
        raise RuntimeError(msg)
    logger.info("manage_databases is off, all databases exist.")


def _connect_with_retry(
    settings: SetupSettings,
    max_attempts: int = CONNECT_ATTEMPTS,
    delay_seconds: float = CONNECT_RETRY_DELAY_SECONDS,
    dbname: str | None = None,
) -> psycopg2.extensions.connection:
    """Connect to Postgres, retrying while it's still starting up.

    On Kubernetes this Job runs as a post-install/post-upgrade hook: the
    Postgres resource exists by then, but its pod may not be accepting
    connections yet. Retrying here (rather than relying solely on the Job's
    own `backoffLimit`/pod restarts) avoids CrashLoopBackOff noise and is
    more forgiving of slow-starting clusters (PVC provisioning, cold pulls).

    Args:
        settings: Superuser connection settings.
        max_attempts: How many times to try before giving up.
        delay_seconds: Delay between attempts.
        dbname: The database to connect to. Defaults to ``settings.pg_database``, where role and database changes run.

    Returns:
        An open connection.
    """
    last_error: psycopg2.OperationalError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return psycopg2.connect(
                host=settings.pg_host,
                port=settings.pg_port,
                user=settings.pg_user,
                password=settings.pg_password.get_secret_value(),
                dbname=dbname if dbname is not None else settings.pg_database,
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
            )
        except psycopg2.OperationalError as exc:
            last_error = exc
            logger.warning("Postgres not ready yet (attempt %d/%d): %s", attempt, max_attempts, exc)
            if attempt < max_attempts:
                time.sleep(delay_seconds)
    assert last_error is not None  # noqa: S101 -- loop always sets it before exhausting attempts
    raise last_error


def bootstrap_databases(settings: SetupSettings | None = None) -> None:
    """Ensure every enabled target database (and its role) exists, idempotently.

    Settings are validated before connecting, so a missing password fails the
    run before anything is created.

    Args:
        settings: Setup settings. Loaded from the environment and the TOML
            config file if not provided.
    """
    if settings is None:
        settings = SetupSettings()

    conn = _connect_with_retry(settings)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            if not settings.manage_databases:
                check_targets(cur, settings)
                return
            for target in settings.databases:
                if not target.enabled:
                    logger.info("Skipping '%s', disabled in setup config.", target.name)
                    continue
                ensure_target(cur, target, settings)
            ensure_monitoring_role(cur, settings)
    finally:
        conn.close()
