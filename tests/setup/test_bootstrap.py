"""Tests for the setup service's database bootstrap config and reconciliation."""

from pathlib import Path
from typing import TYPE_CHECKING

import psycopg2
import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import SettingsConfigDict

from srdp.setup.bootstrap import (
    CONNECT_TIMEOUT_SECONDS,
    DatabaseTarget,
    SetupSettings,
    _connect_with_retry,
    bootstrap_databases,
    check_targets,
    ensure_target,
)

if TYPE_CHECKING:
    from tests.conftest import Postgres

CONFIG_TOML = """
# Tables other than [setup] belong to other consumers and are ignored.
[other]
key = "value"

[[setup.databases]]
name = "zitadel"
role = "zitadel"
enabled = false

[[setup.databases]]
name = "marquez"
role = "marquez"

[[setup.databases]]
name = "ducklake"
"""


class FakeCursor:
    """Records executed statements and answers existence checks from a fixed set."""

    def __init__(  # noqa: D107
        self,
        existing_roles: set[str],
        existing_databases: set[str],
        database_owners: dict[str, str] | None = None,
    ) -> None:
        self.existing_roles = existing_roles
        self.existing_databases = existing_databases
        self.database_owners = database_owners or {}
        self.statements: list[str] = []
        self._result: tuple[object] | None = None

    def execute(self, query: object, params: tuple[str, ...] | None = None) -> None:
        """Record the statement and prime `fetchone` for existence and owner checks."""
        text = query if isinstance(query, str) else repr(query)
        self.statements.append(text)
        if "pg_roles" in text:
            self._result = (1,) if params and params[0] in self.existing_roles else None
        elif "datdba" in text:
            owner = self.database_owners.get(params[0]) if params else None
            self._result = (owner,) if owner else None
        elif "pg_database" in text:
            self._result = (1,) if params and params[0] in self.existing_databases else None

    def fetchone(self) -> tuple[object] | None:
        """Return the result of the last check."""
        return self._result


@pytest.fixture
def settings_from_toml(tmp_path: Path) -> type[SetupSettings]:
    config = tmp_path / "srdp.toml"
    config.write_text(CONFIG_TOML)

    class TomlSettings(SetupSettings):
        model_config = SettingsConfigDict(toml_file=config, toml_table_header=("setup",))

    return TomlSettings


def test_loads_databases_from_toml_and_passwords_from_env(
    settings_from_toml: type[SetupSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SETUP_PASSWORDS__MARQUEZ", "marquez-pw")

    settings = settings_from_toml()  # ty: ignore[missing-argument]

    assert [t.name for t in settings.databases] == ["zitadel", "marquez", "ducklake"]
    assert settings.passwords["marquez"].get_secret_value() == "marquez-pw"


def test_target_has_ducklake_catalog_by_default() -> None:
    """A target without the field keeps the DuckLake catalog."""
    assert DatabaseTarget(name="ducklake", role="w", reader_role="r").ducklake_catalog is True


def test_repo_srdp_toml_loads_next_to_its_deploy_table(monkeypatch: pytest.MonkeyPatch) -> None:
    repo_toml = Path(__file__).resolve().parents[2] / "srdp.toml"

    class TomlSettings(SetupSettings):
        model_config = SettingsConfigDict(toml_file=repo_toml, toml_table_header=("setup",))

    for role in (
        "ZITADEL",
        "DAGSTER",
        "MARQUEZ",
        "DUCKLAKE_WRITER",
        "DUCKLAKE_READER",
        "ODS_WRITER",
        "ODS_READER",
        "MONITORING",
    ):
        monkeypatch.setenv(f"SETUP_PASSWORDS__{role}", "pw")

    settings = TomlSettings()  # ty: ignore[missing-argument]

    assert [t.name for t in settings.databases if t.enabled] == ["zitadel", "dagster", "marquez", "ducklake", "ods"]


def test_missing_password_for_enabled_role_fails(settings_from_toml: type[SetupSettings]) -> None:
    with pytest.raises(ValidationError, match="SETUP_PASSWORDS__MARQUEZ"):
        settings_from_toml()  # ty: ignore[missing-argument]


def test_empty_password_for_enabled_role_fails(
    settings_from_toml: type[SetupSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SETUP_PASSWORDS__MARQUEZ", "")

    with pytest.raises(ValidationError, match="SETUP_PASSWORDS__MARQUEZ"):
        settings_from_toml()  # ty: ignore[missing-argument]


@pytest.fixture(autouse=True)
def _superuser_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_PASSWORD", "superuser-pw")
    # The fake cursor has no connection to hash against.
    monkeypatch.setattr("srdp.setup.bootstrap.encrypt_password", lambda pw, *_: f"hashed:{pw}")


@pytest.mark.parametrize("role", ["Dagster", "my-role", "r" * 64])
def test_invalid_role_name_fails(role: str) -> None:
    with pytest.raises(ValidationError, match="pattern"):
        DatabaseTarget(name="x", role=role)


def test_identifiers_up_to_63_chars_pass() -> None:
    target = DatabaseTarget(name="d" * 63, role="r" * 63)
    assert len(target.name) == len(target.role or "") == 63


def test_role_with_double_underscore_finds_its_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETUP_PASSWORDS__A__B", "pw")
    settings = SetupSettings(databases=[DatabaseTarget(name="x", role="a__b")])  # ty: ignore[missing-argument]
    assert settings.passwords["a__b"].get_secret_value() == "pw"


@pytest.mark.parametrize("name", ["", "Marquez", "my-db", "d" * 64])
def test_invalid_database_name_fails(name: str) -> None:
    with pytest.raises(ValidationError, match="pattern"):
        DatabaseTarget(name=name)


def test_superuser_as_role_fails() -> None:
    with pytest.raises(ValidationError, match="superuser"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="x", role="postgres")],
            passwords={"postgres": SecretStr("pw")},
        )


def test_misspelled_database_key_fails(tmp_path: Path) -> None:
    config = tmp_path / "srdp.toml"
    config.write_text('[[setup.databases]]\nname = "marquez"\nrol = "marquez"\n')

    class TomlSettings(SetupSettings):
        model_config = SettingsConfigDict(toml_file=config, toml_table_header=("setup",))

    with pytest.raises(ValidationError, match="rol"):
        TomlSettings()  # ty: ignore[missing-argument]


def test_misspelled_setup_key_fails(tmp_path: Path) -> None:
    config = tmp_path / "srdp.toml"
    config.write_text('[setup]\npg_hsot = "db"\n\n[[setup.databases]]\nname = "ducklake"\n')

    class TomlSettings(SetupSettings):
        model_config = SettingsConfigDict(toml_file=config, toml_table_header=("setup",))

    with pytest.raises(ValidationError, match="pg_hsot"):
        TomlSettings()  # ty: ignore[missing-argument]


def test_duplicate_database_names_fail() -> None:
    with pytest.raises(ValidationError, match="Duplicate"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="ducklake"), DatabaseTarget(name="ducklake")],
        )


def _settings(*targets: DatabaseTarget) -> SetupSettings:
    return SetupSettings(  # ty: ignore[missing-argument]
        databases=list(targets),
        passwords={"marquez": SecretStr("marquez-pw")},
    )


def test_existing_role_gets_password_reconciled() -> None:
    target = DatabaseTarget(name="marquez", role="marquez")
    cur = FakeCursor(existing_roles={"marquez"}, existing_databases={"marquez"})

    ensure_target(cur, target, _settings(target))

    assert any("ALTER ROLE" in s for s in cur.statements)
    assert not any("CREATE" in s for s in cur.statements)


def test_missing_role_and_database_are_created() -> None:
    target = DatabaseTarget(name="marquez", role="marquez")
    cur = FakeCursor(existing_roles=set(), existing_databases=set())

    ensure_target(cur, target, _settings(target))

    assert any("CREATE ROLE" in s for s in cur.statements)
    assert any("CREATE DATABASE" in s for s in cur.statements)


def test_roleless_target_is_owned_by_superuser() -> None:
    target = DatabaseTarget(name="ducklake")
    cur = FakeCursor(existing_roles=set(), existing_databases=set())

    ensure_target(cur, target, _settings(target))

    assert not any("ROLE" in s for s in cur.statements)
    assert any("CREATE DATABASE" in s and "'postgres'" in s for s in cur.statements)


def _catalog_settings(*, reader_pw: str = "reader-pw") -> SetupSettings:
    return SetupSettings(  # ty: ignore[missing-argument]
        databases=[DatabaseTarget(name="ducklake", role="ducklake_writer", reader_role="ducklake_reader")],
        passwords={"ducklake_writer": SecretStr("writer-pw"), "ducklake_reader": SecretStr(reader_pw)},
    )


def test_reader_role_is_created_beside_the_owner() -> None:
    """A catalog target gets two login roles, and the owner role owns the database."""
    settings = _catalog_settings()
    cur = FakeCursor(existing_roles=set(), existing_databases=set())

    ensure_target(cur, settings.databases[0], settings)

    created = [s for s in cur.statements if "CREATE ROLE" in s]
    assert len(created) == 2
    assert any("CREATE DATABASE" in s and "ducklake_writer" in s for s in cur.statements)


def test_database_owner_is_handed_to_the_role() -> None:
    """A database that the superuser made, as before the role split, goes to the owner role."""
    settings = _catalog_settings()
    cur = FakeCursor(existing_roles=set(), existing_databases={"ducklake"}, database_owners={"ducklake": "postgres"})

    ensure_target(cur, settings.databases[0], settings)

    assert any("ALTER DATABASE" in s and "ducklake_writer" in s for s in cur.statements)


def test_database_with_the_right_owner_is_left_alone() -> None:
    """A second deploy does not change an owner that is already right."""
    settings = _catalog_settings()
    cur = FakeCursor(
        existing_roles={"ducklake_writer", "ducklake_reader"},
        existing_databases={"ducklake"},
        database_owners={"ducklake": "ducklake_writer"},
    )

    ensure_target(cur, settings.databases[0], settings)

    assert not any("ALTER DATABASE" in s for s in cur.statements)


def test_only_the_target_roles_may_connect() -> None:
    """Postgres lets every role connect by default, so setup takes that right from PUBLIC."""
    settings = _catalog_settings()
    cur = FakeCursor(existing_roles=set(), existing_databases=set())

    ensure_target(cur, settings.databases[0], settings)

    assert any("REVOKE CONNECT" in s and "PUBLIC" in s for s in cur.statements)
    grants = [s for s in cur.statements if "GRANT CONNECT" in s]
    assert any("ducklake_writer" in s for s in grants)
    assert any("ducklake_reader" in s for s in grants)


def test_reader_without_an_owner_fails() -> None:
    """A reader needs an owner role, because the owner is who creates the tables."""
    with pytest.raises(ValidationError, match="needs a `role`"):
        DatabaseTarget(name="ducklake", reader_role="ducklake_reader")


def test_reader_and_owner_must_differ() -> None:
    """The same role as owner and reader would give the apps write access."""
    with pytest.raises(ValidationError, match="own role"):
        DatabaseTarget(name="ducklake", role="ducklake", reader_role="ducklake")


def test_managed_reader_needs_a_password() -> None:
    """A missing reader password stops setup before it changes anything."""
    with pytest.raises(ValidationError, match="ducklake_reader"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="ducklake", role="ducklake_writer", reader_role="ducklake_reader")],
            passwords={"ducklake_writer": SecretStr("writer-pw")},
        )


def test_two_databases_cannot_share_a_role() -> None:
    """A shared role would give one database the rights of the other."""
    with pytest.raises(ValidationError, match="more than one database"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[
                DatabaseTarget(name="a", role="shared"),
                DatabaseTarget(name="b", role="other", reader_role="shared"),
            ],
            passwords={"shared": SecretStr("x"), "other": SecretStr("y")},
        )


def test_superuser_cannot_be_the_reader() -> None:
    """The superuser name is refused for the reader role as it is for the owner."""
    with pytest.raises(ValidationError, match="superuser"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="ducklake", role="owner", reader_role="postgres")],
            passwords={"owner": SecretStr("x"), "postgres": SecretStr("y")},
        )


def test_connect_retries_with_a_per_attempt_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hanging attempt must not use up the Job's activeDeadlineSeconds."""
    calls: list[dict[str, object]] = []
    connection = object()

    def fake_connect(**kwargs: object) -> object:
        calls.append(kwargs)
        if len(calls) < 3:
            msg = "starting up"
            raise psycopg2.OperationalError(msg)
        return connection

    monkeypatch.setattr("srdp.setup.bootstrap.psycopg2.connect", fake_connect)
    monkeypatch.setattr("srdp.setup.bootstrap.time.sleep", lambda _: None)

    assert _connect_with_retry(_settings()) is connection
    assert len(calls) == 3
    assert all(call["connect_timeout"] == CONNECT_TIMEOUT_SECONDS for call in calls)


def _record_connect_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    def fake_connect(**kwargs: object) -> object:
        calls.append(kwargs)
        return object()

    monkeypatch.setattr("srdp.setup.bootstrap.psycopg2.connect", fake_connect)
    return calls


def test_connect_uses_the_pg_database_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a dbname, setup connects to SETUP_PG_DATABASE."""
    calls = _record_connect_calls(monkeypatch)
    settings = _settings().model_copy(update={"pg_database": "defaultdb"})

    _connect_with_retry(settings)

    assert calls[0]["dbname"] == "defaultdb"


def test_connect_defaults_to_database_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without SETUP_PG_DATABASE, setup still connects to postgres."""
    calls = _record_connect_calls(monkeypatch)

    _connect_with_retry(_settings())

    assert calls[0]["dbname"] == "postgres"


def test_connect_keeps_an_explicit_dbname(monkeypatch: pytest.MonkeyPatch) -> None:
    """A target database, as catalog.py passes it, wins over pg_database."""
    calls = _record_connect_calls(monkeypatch)
    settings = _settings().model_copy(update={"pg_database": "defaultdb"})

    _connect_with_retry(settings, dbname="marquez")

    assert calls[0]["dbname"] == "marquez"


def test_empty_pg_database_is_rejected() -> None:
    """An empty SETUP_PG_DATABASE fails before setup connects."""
    with pytest.raises(ValidationError, match="at least 1 character"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="marquez", role="marquez")],
            passwords={"marquez": SecretStr("marquez-pw")},
            pg_database="",
        )


def test_unmanaged_databases_need_no_role_passwords() -> None:
    settings = SetupSettings(  # ty: ignore[missing-argument]
        databases=[DatabaseTarget(name="marquez", role="marquez")], manage_databases=False
    )

    assert settings.manage_databases is False


def test_unmanaged_databases_are_only_checked() -> None:
    targets = [DatabaseTarget(name="marquez", role="marquez"), DatabaseTarget(name="ducklake")]
    cur = FakeCursor(existing_roles=set(), existing_databases={"marquez", "ducklake"})
    settings = SetupSettings(databases=targets, manage_databases=False)  # ty: ignore[missing-argument]

    check_targets(cur, settings)

    assert not any(("CREATE" in s) or ("ALTER" in s) for s in cur.statements)


def test_unmanaged_missing_database_fails() -> None:
    targets = [DatabaseTarget(name="marquez", role="marquez"), DatabaseTarget(name="ducklake")]
    cur = FakeCursor(existing_roles=set(), existing_databases={"marquez"})
    settings = SetupSettings(databases=targets, manage_databases=False)  # ty: ignore[missing-argument]

    with pytest.raises(RuntimeError, match="ducklake"):
        check_targets(cur, settings)


GARAGE_TOML = """
[[setup.databases]]
name = "ducklake"

[setup.garage]
enabled = true
admin_url = "http://garage:3903"
bucket = "ducklake"
"""

GARAGE_SECRETS = {
    "SETUP_GARAGE__ADMIN_TOKEN": "admin-token-9f2c",
    "SETUP_GARAGE__WRITER_SECRET": "c" * 64,
    "SETUP_GARAGE__READER_SECRET": "d" * 64,
}
GARAGE_ENV = {
    **GARAGE_SECRETS,
    "SETUP_GARAGE__WRITER_KEY_ID": "GK" + "a" * 24,
    "SETUP_GARAGE__READER_KEY_ID": "GK" + "b" * 24,
}


def settings_class_for(config: Path) -> type[SetupSettings]:
    """A SetupSettings that reads this TOML file instead of /etc/srdp/srdp.toml."""

    class TomlSettings(SetupSettings):
        model_config = SettingsConfigDict(toml_file=config, toml_table_header=("setup",))

    return TomlSettings


def settings_class(tmp_path: Path, toml: str) -> type[SetupSettings]:
    """A SetupSettings that reads this TOML text instead of /etc/srdp/srdp.toml."""
    config = tmp_path / "srdp.toml"
    config.write_text(toml)
    return settings_class_for(config)


def test_garage_table_and_garage_secrets_from_env_make_one_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in GARAGE_ENV.items():
        monkeypatch.setenv(name, value)

    garage = settings_class(tmp_path, GARAGE_TOML)().garage  # ty: ignore[missing-argument]

    assert garage.enabled is True
    assert garage.admin_url == "http://garage:3903"
    assert garage.bucket == "ducklake"
    assert garage.admin_token.get_secret_value() == "admin-token-9f2c"
    assert garage.writer_key_id == "GK" + "a" * 24
    assert garage.reader_secret.get_secret_value() == "d" * 64


def test_invalid_garage_config_never_shows_a_secret(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in GARAGE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SETUP_GARAGE__WRITER_KEY_ID", "not-a-garage-key")

    with pytest.raises(ValidationError) as exc:
        settings_class(tmp_path, GARAGE_TOML)()  # ty: ignore[missing-argument]

    message = str(exc.value)
    assert "SETUP_GARAGE__WRITER_KEY_ID must be GK followed by 24 hex characters" in message
    # Pydantic shows the start and end of the raw input, which here holds the secrets.
    assert "input_value" not in message
    for secret in GARAGE_SECRETS.values():
        assert secret[:8] not in message
        assert secret[-8:] not in message


def test_unknown_key_in_garage_table_fails(tmp_path: Path) -> None:
    toml = GARAGE_TOML.replace('bucket = "ducklake"', 'bucket = "ducklake"\nadmin_port = 3903')

    with pytest.raises(ValidationError, match="admin_port"):
        settings_class(tmp_path, toml)()  # ty: ignore[missing-argument]


@pytest.mark.parametrize(
    "env",
    [
        # What Compose passes without the s3 profile.
        dict.fromkeys(GARAGE_ENV, ""),
        # Another S3 server's keys, e.g. Scaleway's, which the Garage step never imports.
        {"SETUP_GARAGE__WRITER_KEY_ID": "SCWABCDEFGHIJKLMNOPQ", "SETUP_GARAGE__WRITER_SECRET": "not-hex"},
    ],
)
def test_disabled_garage_step_ignores_garage_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    toml = GARAGE_TOML.replace("enabled = true", "enabled = false")

    assert settings_class(tmp_path, toml)().garage.enabled is False  # ty: ignore[missing-argument]


def test_repo_srdp_toml_keeps_the_garage_step_off(monkeypatch: pytest.MonkeyPatch) -> None:
    repo_toml = Path(__file__).resolve().parents[2] / "srdp.toml"
    for role in (
        "ZITADEL",
        "DAGSTER",
        "MARQUEZ",
        "DUCKLAKE_WRITER",
        "DUCKLAKE_READER",
        "ODS_WRITER",
        "ODS_READER",
        "MONITORING",
    ):
        monkeypatch.setenv(f"SETUP_PASSWORDS__{role}", "pw")

    garage = settings_class_for(repo_toml)().garage  # ty: ignore[missing-argument]

    assert garage.enabled is False
    assert garage.admin_url == "http://garage:3903"
    assert garage.bucket == "ducklake"


def test_monitoring_role_needs_a_password() -> None:
    """A managed monitoring role without a password fails and names the variable."""
    with pytest.raises(ValidationError, match="SETUP_PASSWORDS__MONITORING"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="ducklake")], monitoring_role="monitoring", passwords={}
        )


def test_monitoring_role_is_not_a_db_role() -> None:
    """The monitoring role cannot also own or read a database."""
    with pytest.raises(ValidationError, match="monitoring_role"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="marquez", role="marquez")],
            monitoring_role="marquez",
            passwords={"marquez": SecretStr("pw")},
        )


def test_monitoring_role_is_not_the_superuser() -> None:
    """The superuser cannot be the monitoring role."""
    with pytest.raises(ValidationError, match="superuser"):
        SetupSettings(  # ty: ignore[missing-argument]
            databases=[DatabaseTarget(name="ducklake")], monitoring_role="postgres", passwords={}
        )


def test_no_monitoring_role_by_default() -> None:
    """Without the key there is no monitoring role and bootstrap creates none."""
    settings = SetupSettings(databases=[DatabaseTarget(name="ducklake")])  # ty: ignore[missing-argument]

    assert settings.monitoring_role is None


def test_unmanaged_monitoring_role_must_exist() -> None:
    """With manage_databases off, a missing monitoring role fails the check."""
    cur = FakeCursor(existing_roles=set(), existing_databases={"ducklake"})
    settings = SetupSettings(  # ty: ignore[missing-argument]
        databases=[DatabaseTarget(name="ducklake")], monitoring_role="monitoring", manage_databases=False
    )

    with pytest.raises(RuntimeError, match="monitoring"):
        check_targets(cur, settings)


def test_monitoring_role_gets_pg_monitor(postgres_cluster: "Postgres", monkeypatch: pytest.MonkeyPatch) -> None:
    """Bootstrap against a real Postgres makes the role a non-superuser member of pg_monitor."""
    monkeypatch.setenv("POSTGRES_PASSWORD", "pw")
    settings = SetupSettings(  # ty: ignore[missing-argument]
        pg_host="127.0.0.1",
        pg_port=postgres_cluster.port,
        databases=[],
        monitoring_role="monitoring",
        passwords={"monitoring": SecretStr("monitoring-pw")},
    )

    bootstrap_databases(settings)
    bootstrap_databases(settings)

    with (
        psycopg2.connect(
            host="127.0.0.1",
            port=postgres_cluster.port,
            user="postgres",
            password="pw",  # noqa: S106
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute(
            "SELECT pg_has_role('monitoring', 'pg_monitor', 'MEMBER'), rolsuper, rolcanlogin"
            " FROM pg_roles WHERE rolname = 'monitoring'"
        )
        assert cur.fetchone() == (True, False, True)


def test_monitoring_role_without_pg_monitor(postgres_cluster: "Postgres", monkeypatch: pytest.MonkeyPatch) -> None:
    """An admin that cannot grant pg_monitor sets up the role twice, and the role opens no platform database."""
    monkeypatch.setenv("POSTGRES_PASSWORD", "pw")
    settings = SetupSettings(  # ty: ignore[missing-argument]
        pg_host="127.0.0.1",
        pg_port=postgres_cluster.port,
        pg_user="limited_admin",
        databases=[DatabaseTarget(name="platform_data")],
        monitoring_role="monitoring_basic",
        monitoring_pg_monitor=False,
        passwords={"monitoring_basic": SecretStr("monitoring-pw")},
    )
    conn = psycopg2.connect(
        host="127.0.0.1",
        port=postgres_cluster.port,
        user="postgres",
        password="pw",  # noqa: S106
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE ROLE limited_admin LOGIN CREATEROLE CREATEDB PASSWORD 'pw'")

            bootstrap_databases(settings)
            bootstrap_databases(settings)

            cur.execute(
                "SELECT pg_has_role('monitoring_basic', 'pg_monitor', 'MEMBER'), rolsuper, rolcanlogin"
                " FROM pg_roles WHERE rolname = 'monitoring_basic'"
            )
            assert cur.fetchone() == (False, False, True)
            cur.execute("SELECT has_database_privilege('monitoring_basic', 'platform_data', 'CONNECT')")
            assert cur.fetchone() == (False,)
    finally:
        with conn.cursor() as cur:
            cur.execute("DROP DATABASE IF EXISTS platform_data")
            cur.execute("DROP ROLE IF EXISTS monitoring_basic")
            cur.execute("DROP ROLE IF EXISTS limited_admin")
        conn.close()


REPO_TOML = Path(__file__).resolve().parents[2] / "srdp.toml"
REPO_ROLES = (
    "ZITADEL",
    "DAGSTER",
    "MARQUEZ",
    "DUCKLAKE_WRITER",
    "DUCKLAKE_READER",
    "ODS_WRITER",
    "ODS_READER",
    "MONITORING",
)


@pytest.fixture
def repo_settings(monkeypatch: pytest.MonkeyPatch) -> type[SetupSettings]:
    """SetupSettings on the srdp.toml of the repo, with a password for each role of the default deploy."""
    for role in REPO_ROLES:
        monkeypatch.setenv(f"SETUP_PASSWORDS__{role}", "pw")
    return settings_class_for(REPO_TOML)


def _enabled(settings: SetupSettings) -> set[str]:
    return {target.name for target in settings.databases if target.enabled}


def test_lakekeeper_db_disabled_by_default(repo_settings: type[SetupSettings]) -> None:
    """srdp.toml keeps Lakekeeper and its two databases off, with authorization on."""
    settings = repo_settings()

    assert settings.lakekeeper.enabled is False
    assert settings.lakekeeper.authorization is True
    assert {"lakekeeper", "openfga"} <= {target.name for target in settings.databases}
    assert _enabled(settings).isdisjoint({"lakekeeper", "openfga"})
    assert not [t.name for t in settings.databases if t.name in {"lakekeeper", "openfga"} and t.ducklake_catalog]


@pytest.mark.parametrize(("name", "value"), [("COMPOSE_PROFILES", "iceberg,s3"), ("SETUP_LAKEKEEPER__ENABLED", "true")])
def test_lakekeeper_enables_its_databases(
    repo_settings: type[SetupSettings], monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """With the profile in Compose, or the switch of the chart, both databases need their password."""
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match="SETUP_PASSWORDS__LAKEKEEPER, SETUP_PASSWORDS__OPENFGA"):
        repo_settings()
    monkeypatch.setenv("SETUP_PASSWORDS__LAKEKEEPER", "pw")
    monkeypatch.setenv("SETUP_PASSWORDS__OPENFGA", "pw")

    settings = repo_settings()

    assert settings.lakekeeper.enabled is True
    assert {"lakekeeper", "openfga"} <= _enabled(settings)


def test_other_profiles_leave_lakekeeper_off(
    repo_settings: type[SetupSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default deploy on S3 needs no new password."""
    monkeypatch.setenv("COMPOSE_PROFILES", "s3,monitoring")

    assert repo_settings().lakekeeper.enabled is False


def test_lakekeeper_needs_its_targets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A config without the two databases fails, because nothing would create them."""
    monkeypatch.setenv("COMPOSE_PROFILES", "iceberg,s3")
    toml = '[[setup.databases]]\nname = "openfga"\n'

    with pytest.raises(ValidationError, match=r"\[\[setup.databases\]\] has no lakekeeper"):
        settings_class(tmp_path, toml)()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SETUP_LAKEKEEPER__AUTHORIZATION", "false"),
        ("SETUP_LAKEKEEPER__AUTHORIZATION", "0"),
        ("SETUP_LAKEKEEPER__AUTHORIZATION", ""),
        ("setup_lakekeeper__authorization", "OFF"),
        ("SETUP_LAKEKEEPER", '{"authorization": false}'),
        ("SETUP_LAKEKEEPER", '{"Authorization": false}'),
    ],
)
def test_authorization_off_only_from_toml(
    repo_settings: type[SetupSettings], monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """The environment cannot set authorization, in any spelling that pydantic accepts."""
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=r"Only `authorization` in \[setup.lakekeeper\] of srdp.toml"):
        repo_settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SETUP_LAKEKEEPER__AUTHORISATION", "false"),
        ("SETUP_LAKEKEEPER__AUTHORIZATION__X", "false"),
    ],
)
def test_misspelled_authorization_fails(
    repo_settings: type[SetupSettings], monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    """A name that is almost the switch is an unknown key."""
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        repo_settings()


def test_toml_turns_authorization_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The explicit setting in srdp.toml works."""
    monkeypatch.setenv("SETUP_PASSWORDS__MARQUEZ", "pw")
    toml = CONFIG_TOML + "\n[setup.lakekeeper]\nauthorization = false\n"

    assert settings_class(tmp_path, toml)().lakekeeper.authorization is False


ICEBERG_GARAGE_ENV = {
    "SETUP_GARAGE__ICEBERG_WRITER_KEY_ID": "GK" + "1" * 24,
    "SETUP_GARAGE__ICEBERG_WRITER_SECRET": "1" * 64,
    "SETUP_GARAGE__ICEBERG_READER_KEY_ID": "GK" + "2" * 24,
    "SETUP_GARAGE__ICEBERG_READER_SECRET": "2" * 64,
    "SETUP_GARAGE__LAKEKEEPER_KEY_ID": "GK" + "3" * 24,
    "SETUP_GARAGE__LAKEKEEPER_SECRET": "3" * 64,
}


@pytest.fixture
def iceberg_env(repo_settings: type[SetupSettings], monkeypatch: pytest.MonkeyPatch) -> type[SetupSettings]:
    """The environment of srdp-setup with the profiles iceberg and s3."""
    values = {
        **GARAGE_ENV,
        **ICEBERG_GARAGE_ENV,
        "SETUP_GARAGE__ENABLED": "true",
        "SETUP_PASSWORDS__LAKEKEEPER": "pw",
        "SETUP_PASSWORDS__OPENFGA": "pw",
        "COMPOSE_PROFILES": "iceberg,s3",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return repo_settings


def test_iceberg_bucket_comes_from_toml(iceberg_env: type[SetupSettings]) -> None:
    """srdp.toml names the bucket of the warehouse, apart from the one of DuckLake."""
    garage = iceberg_env().garage

    assert (garage.bucket, garage.iceberg_bucket) == ("ducklake", "iceberg")


@pytest.mark.parametrize("name", list(ICEBERG_GARAGE_ENV))
def test_lakekeeper_needs_its_garage_keys(
    iceberg_env: type[SetupSettings], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """With Lakekeeper and Garage on, an empty or malformed key names its variable, never its value."""
    monkeypatch.setenv(name, "")
    with pytest.raises(ValidationError, match=f"Set {name}"):
        iceberg_env()

    monkeypatch.setenv(name, "malformed-9f2c")
    with pytest.raises(ValidationError, match=f"{name} must be") as err:
        iceberg_env()
    assert "malformed-9f2c" not in str(err.value)


def test_garage_alone_ignores_iceberg_keys(iceberg_env: type[SetupSettings], monkeypatch: pytest.MonkeyPatch) -> None:
    """DuckLake on Garage passes with the empty values that an older .env gives."""
    monkeypatch.setenv("COMPOSE_PROFILES", "s3")
    for name in ICEBERG_GARAGE_ENV:
        monkeypatch.setenv(name, "")

    assert iceberg_env().garage.enabled is True
