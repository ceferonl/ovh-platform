# SPDX-License-Identifier: MPL-2.0
"""Render the Compose stack with the profile iceberg and check Lakekeeper, OpenFGA and the clients of the lake."""

import json
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest
from tests.deploy.test_compose import COMPOSE_FILE, DOMAIN, REPO_ROOT, render_project
from tests.deploy.test_compose_beelink import PLATFORM_REQUIRED_ENV, beelink_files

from srdp.io.iceberg import IcebergSettings
from srdp.io.lake import LakeSettings
from srdp.io.storage import IcebergS3Settings
from srdp.setup import lakekeeper as lakekeeper_init
from srdp.setup.garage import GarageTarget
from srdp.setup.lake_locations import LakeLocations, check_lake_locations
from srdp.setup.lakekeeper import LakekeeperInitSettings

pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="needs docker compose")

PROD_FILE = COMPOSE_FILE.parent / "docker-compose.prod.yml"
LAKEKEEPER_SERVERS = {"openfga-migrate", "openfga", "lakekeeper-migrate", "lakekeeper"}
LAKEKEEPER_SERVICES = LAKEKEEPER_SERVERS | {"lakekeeper-init"}
WRITERS = {"dagster-code", "dagster-code-hr"}
READERS = {"marimo", "streamlit", "api", "duckdb-ui"}
CLIENTS = WRITERS | READERS
ROOT_CA = "/etc/certs/mkcert-root-ca.pem"
PROJECT_ID = "111111111111111111"
S3_KEYS = {
    "ICEBERG_S3_WRITER_KEY_ID": "GK" + "1" * 24,
    "ICEBERG_S3_READER_KEY_ID": "GK" + "2" * 24,
    "LAKEKEEPER_S3_KEY_ID": "GK" + "3" * 24,
    "ICEBERG_S3_WRITER_SECRET": "a1" * 32,
    "ICEBERG_S3_READER_SECRET": "b2" * 32,
    "LAKEKEEPER_S3_SECRET": "c3" * 32,
}
# Every secret, with the only services that may hold it.
HOLDERS = {
    "ICEBERG_S3_WRITER_SECRET": {"srdp-setup", *WRITERS},
    "ICEBERG_S3_READER_SECRET": {"srdp-setup", *READERS},
    "LAKEKEEPER_S3_SECRET": {"srdp-setup", "lakekeeper-init"},
    "LAKEKEEPER_ADMIN_CLIENT_SECRET": {"lakekeeper-init"},
    "LAKEKEEPER_WRITER_CLIENT_SECRET": WRITERS,
    "LAKEKEEPER_READER_CLIENT_SECRET": READERS,
    "LAKEKEEPER_DB_PASSWORD": {"srdp-setup", "lakekeeper-migrate", "lakekeeper"},
    "LAKEKEEPER_ENCRYPTION_KEY": {"lakekeeper-migrate", "lakekeeper"},
    "OPENFGA_DB_PASSWORD": {"srdp-setup", "openfga-migrate", "openfga"},
    "OPENFGA_PRESHARED_KEY": {"openfga", "lakekeeper-migrate", "lakekeeper"},
}
ACCOUNTS = {
    f"LAKEKEEPER_{role}_{field}": f"synthetic-{role}-{field}".lower()
    for role in ("ADMIN", "WRITER", "READER")
    for field in ("CLIENT_ID", "CLIENT_SECRET", "USER_ID")
    if (role, field) != ("ADMIN", "USER_ID")
}
ICEBERG_ENV = {
    "COMPOSE_PROFILES": "iceberg,s3",
    "LAKE_FORMAT": "iceberg",
    "SETUP_GARAGE_ENABLED": "true",
    "LAKEKEEPER_PROJECT_ID": PROJECT_ID,
    **{name: f"synthetic-{name}".lower() for name in HOLDERS},
    **S3_KEYS,
    **ACCOUNTS,
}
LAKES = ("DUCKLAKE", "ICEBERG")
Services = dict[str, Any]


@pytest.fixture(autouse=True)
def _own_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the variables of the host out of each render."""
    storage = ("DUCKLAKE_STORAGE_BACKEND", *(f"{lake}_S3_{part}" for lake in LAKES for part in ("BUCKET", "PREFIX")))
    for name in (*PLATFORM_REQUIRED_ENV, *ICEBERG_ENV, *storage, "LAKEKEEPER_AUTHZ_BACKEND"):
        monkeypatch.delenv(name, raising=False)


def render(tmp_path: Path, env: dict[str, str]) -> Services:
    """Return the services of the whole stack, with every overlay of the Beelink."""
    return render_project(tmp_path, {**PLATFORM_REQUIRED_ENV, **env}, files=tuple(beelink_files()))["services"]


@pytest.fixture
def iceberg(tmp_path: Path) -> Services:
    """The whole stack on Iceberg."""
    return render(tmp_path, ICEBERG_ENV)


@pytest.fixture
def ducklake(tmp_path: Path) -> Services:
    """The whole stack without any setting of this feature."""
    return render(tmp_path, {})


def conditions(service: dict[str, Any]) -> dict[str, str]:
    """Return the condition of each dependency."""
    return {name: entry["condition"] for name, entry in service.get("depends_on", {}).items()}


def use_env(monkeypatch: pytest.MonkeyPatch, service: dict[str, Any]) -> None:
    """Give this process the environment of a service."""
    for name, value in service["environment"].items():
        monkeypatch.setenv(name, str(value))


def test_lakekeeper_only_in_iceberg_profile(
    ducklake: Services, iceberg: Services, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Without COMPOSE_PROFILES=iceberg no server runs, and lakekeeper-init ends well."""
    assert set(ducklake) & LAKEKEEPER_SERVICES == {"lakekeeper-init"}
    assert set(iceberg) >= LAKEKEEPER_SERVICES

    caplog.set_level("INFO")
    use_env(monkeypatch, ducklake["lakekeeper-init"])
    lakekeeper_init.main()
    assert "Lakekeeper is off" in caplog.text


def test_init_turns_on_with_the_profile(iceberg: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the profile, lakekeeper-init sees the same switch as srdp-setup."""
    use_env(monkeypatch, iceberg["lakekeeper-init"])
    assert LakekeeperInitSettings().lakekeeper.enabled is True
    profiles = {iceberg[name]["environment"]["COMPOSE_PROFILES"] for name in ("srdp-setup", "lakekeeper-init")}
    assert profiles == {"iceberg,s3"}


@pytest.mark.parametrize("key", ["LAKEKEEPER_ENCRYPTION_KEY", "OPENFGA_PRESHARED_KEY"])
def test_setup_sees_only_that_a_key_is_set(iceberg: Services, tmp_path: Path, key: str) -> None:
    """srdp-setup gets a flag per key, which is empty for an empty key."""
    empty = render(tmp_path, {**ICEBERG_ENV, key: ""})
    assert iceberg["srdp-setup"]["environment"][f"{key}_SET"] == "true"
    assert empty["srdp-setup"]["environment"][f"{key}_SET"] == ""


def test_default_clients_run_on_ducklake(ducklake: Services) -> None:
    """Without LAKE_FORMAT, setup and each client get DuckLake, also from an older .env."""
    for name in ("srdp-setup", *CLIENTS):
        assert ducklake[name]["environment"]["LAKE_FORMAT"] == "ducklake", name


@pytest.mark.parametrize("secret", HOLDERS)
def test_secret_reaches_only_its_holders(iceberg: Services, secret: str) -> None:
    """Dagster gets the writer, the apps the reader, and the admin account goes only to lakekeeper-init."""
    holders = {name for name, service in iceberg.items() if ICEBERG_ENV[secret] in json.dumps(service)}
    assert holders == HOLDERS[secret]


def test_apps_get_no_iceberg_writer_secret(iceberg: Services) -> None:
    """No app service sees a key or an account of the writer."""
    writer = {value for name, value in ICEBERG_ENV.items() if "WRITER" in name}
    for name in READERS:
        assert not [value for value in writer if value in json.dumps(iceberg[name])], name


def test_every_lake_client_is_wired(iceberg: Services) -> None:
    """The services with a DuckLake login are the ones that get the Iceberg settings."""
    on_ducklake = {n for n, s in iceberg.items() if "DUCKLAKE_PG_USER" in (s.get("environment") or {})}
    on_iceberg = {n for n, s in iceberg.items() if "ICEBERG_CATALOG_URL" in (s.get("environment") or {})}
    assert on_ducklake == CLIENTS
    assert on_iceberg == CLIENTS | {"lakekeeper-init"}


@pytest.mark.parametrize(
    ("name", "role"), [*((n, "WRITER") for n in sorted(WRITERS)), *((n, "READER") for n in sorted(READERS))]
)
def test_client_settings_load(iceberg: Services, monkeypatch: pytest.MonkeyPatch, name: str, role: str) -> None:
    """The code reads complete settings from the environment of each client, with the login of its role."""
    use_env(monkeypatch, iceberg[name])

    settings = IcebergSettings()
    s3 = IcebergS3Settings()

    assert LakeSettings().format == "iceberg"
    assert settings.catalog_url == "http://lakekeeper:8181/catalog"
    assert settings.authorization is True
    assert settings.client_id == ICEBERG_ENV[f"LAKEKEEPER_{role}_CLIENT_ID"]
    assert settings.oauth2_token_url == f"https://auth.{DOMAIN}/oauth/v2/token"
    assert settings.oauth2_scope == f"openid urn:zitadel:iam:org:project:id:{PROJECT_ID}:aud"
    assert (s3.key_id, s3.bucket, s3.endpoint, s3.use_ssl) == (
        ICEBERG_ENV[f"ICEBERG_S3_{role}_KEY_ID"],
        "iceberg",
        "garage:3900",
        False,
    )


def test_init_settings_load(iceberg: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    """Lakekeeper-init gets the admin account, the S3 key of Lakekeeper and the place that the clients use."""
    use_env(monkeypatch, iceberg["lakekeeper-init"])

    settings, s3 = LakekeeperInitSettings(), IcebergS3Settings()

    setup = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())["setup"]["lakekeeper"]
    assert IcebergSettings().client_id == ICEBERG_ENV["LAKEKEEPER_ADMIN_CLIENT_ID"]
    assert IcebergSettings().warehouse == setup["warehouse"]
    assert (settings.writer_user_id, settings.reader_user_id) == (
        ICEBERG_ENV["LAKEKEEPER_WRITER_USER_ID"],
        ICEBERG_ENV["LAKEKEEPER_READER_USER_ID"],
    )
    assert s3.key_id == ICEBERG_ENV["LAKEKEEPER_S3_KEY_ID"]
    for key in ("BUCKET", "PREFIX", "ENDPOINT", "URL_STYLE", "REGION", "USE_SSL"):
        values = {iceberg[name]["environment"][f"ICEBERG_S3_{key}"] for name in ("lakekeeper-init", *CLIENTS)}
        assert len(values) == 1, key


def test_openfga_migrates_before_run(iceberg: Services) -> None:
    """Openfga waits on openfga-migrate, and lakekeeper-migrate on a healthy openfga."""
    assert conditions(iceberg["openfga-migrate"])["srdp-setup"] == "service_completed_successfully"
    assert conditions(iceberg["openfga"]) == {"openfga-migrate": "service_completed_successfully"}
    migrate = conditions(iceberg["lakekeeper-migrate"])
    assert migrate == {"srdp-setup": "service_completed_successfully", "openfga": "service_healthy"}


@pytest.mark.parametrize("stack", ["ducklake", "iceberg"])
def test_failed_init_blocks_every_client(stack: str, request: pytest.FixtureRequest) -> None:
    """The dependency is required, because Compose starts a client after an optional one that failed."""
    services = request.getfixturevalue(stack)
    wanted = {"condition": "service_completed_successfully", "required": True}
    for name in CLIENTS:
        assert services[name]["depends_on"]["lakekeeper-init"] == wanted, name


def test_clients_wait_for_lakekeeper_init(iceberg: Services) -> None:
    """Lakekeeper starts after its migration and the issuer, then lakekeeper-init, then every client."""
    assert conditions(iceberg["lakekeeper"]) == {
        "lakekeeper-migrate": "service_completed_successfully",
        "openfga": "service_healthy",
        "traefik": "service_healthy",
    }
    # Optional, because Lakekeeper is absent without the profile. The step checks the health itself.
    assert iceberg["lakekeeper-init"]["depends_on"] == {
        "lakekeeper": {"condition": "service_healthy", "required": False}
    }
    for name in CLIENTS:
        assert conditions(iceberg[name])["lakekeeper-init"] == "service_completed_successfully", name


def test_setup_sees_profiles_and_authz(tmp_path: Path) -> None:
    """srdp-setup gets COMPOSE_PROFILES, LAKE_FORMAT and the backend that Lakekeeper runs with."""
    services = render(tmp_path, {**ICEBERG_ENV, "LAKEKEEPER_AUTHZ_BACKEND": "allowall"})
    env = services["srdp-setup"]["environment"]
    assert (env["COMPOSE_PROFILES"], env["LAKE_FORMAT"]) == ("iceberg,s3", "iceberg")
    for name in ("srdp-setup", "lakekeeper-init"):
        assert services[name]["environment"]["LAKEKEEPER_AUTHZ_BACKEND"] == "allowall", name
    for name in ("lakekeeper-migrate", "lakekeeper"):
        assert services[name]["environment"]["LAKEKEEPER__AUTHZ_BACKEND"] == "allowall", name


@pytest.mark.parametrize("backend", ["local", "s3"])
@pytest.mark.parametrize("env", [{}, ICEBERG_ENV], ids=["ducklake", "iceberg"])
def test_default_places_do_not_overlap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], backend: str
) -> None:
    """Both formats start with the default buckets, on each DuckLake backend, and setup sees both places."""
    services = render(tmp_path, {**env, "DUCKLAKE_STORAGE_BACKEND": backend})
    use_env(monkeypatch, services["srdp-setup"])

    locations = LakeLocations()
    check_lake_locations(locations)

    places = (locations.ducklake and str(locations.ducklake), str(locations.iceberg))
    assert places == ("s3://ducklake/compose/" if backend == "s3" else None, "s3://iceberg/compose/")


@pytest.mark.parametrize("env", [{}, ICEBERG_ENV], ids=["ducklake", "iceberg"])
def test_setup_refuses_one_shared_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """The bucket of DuckLake for Iceberg is enough to overlap, because both prefixes have the same default."""
    shared = {"DUCKLAKE_STORAGE_BACKEND": "s3", "ICEBERG_S3_BUCKET": "ducklake"}
    use_env(monkeypatch, render(tmp_path, {**env, **shared})["srdp-setup"])

    with pytest.raises(ValueError, match="another bucket or prefix"):
        check_lake_locations(LakeLocations())


def test_setup_sees_the_place_of_the_clients(iceberg: Services) -> None:
    """srdp-setup checks the bucket and the prefix that the clients write to."""
    for name in ("ICEBERG_S3_BUCKET", "ICEBERG_S3_PREFIX"):
        assert iceberg["srdp-setup"]["environment"][name] == iceberg["dagster-code"]["environment"][name], name


def test_authorization_is_on_by_default(iceberg: Services) -> None:
    """Lakekeeper checks privileges with OpenFGA, and no service overrides the switch of srdp.toml."""
    assert iceberg["lakekeeper"]["environment"]["LAKEKEEPER__AUTHZ_BACKEND"] == "openfga"
    assert "SETUP_LAKEKEEPER__AUTHORIZATION" not in json.dumps(iceberg)


def test_setup_gives_garage_the_client_keys(iceberg: Services) -> None:
    """The Garage step makes the bucket and the three keys that the clients and Lakekeeper use."""
    env = iceberg["srdp-setup"]["environment"]
    fields = {
        name.removeprefix("SETUP_GARAGE__").lower(): value for name, value in env.items() if "SETUP_GARAGE__I" in name
    } | {f"lakekeeper_{part}": env[f"SETUP_GARAGE__LAKEKEEPER_{part.upper()}"] for part in ("key_id", "secret")}
    target = GarageTarget(**fields)

    target.check_iceberg()

    assert target.iceberg_bucket == iceberg["dagster-code"]["environment"]["ICEBERG_S3_BUCKET"]
    assert target.iceberg_writer_key_id == iceberg["dagster-code"]["environment"]["ICEBERG_S3_KEY_ID"]
    assert target.iceberg_reader_key_id == iceberg["marimo"]["environment"]["ICEBERG_S3_KEY_ID"]
    assert target.lakekeeper_key_id == iceberg["lakekeeper-init"]["environment"]["ICEBERG_S3_KEY_ID"]


def test_iceberg_clients_trust_root_ca(iceberg: Services) -> None:
    """Every service with ICEBERG_CATALOG_URL mounts the mkcert root CA, as does Lakekeeper."""
    trust = {n: s["environment"]["ICEBERG_CA_CERT_FILE"] for n, s in iceberg.items() if n in CLIENTS}
    trust["lakekeeper-init"] = iceberg["lakekeeper-init"]["environment"]["ICEBERG_CA_CERT_FILE"]
    trust["lakekeeper"] = iceberg["lakekeeper"]["environment"]["SSL_CERT_FILE"]
    for name, ca_file in trust.items():
        mounts = {mount["target"]: mount for mount in iceberg[name]["volumes"]}
        assert ca_file == ROOT_CA, name
        assert mounts[ROOT_CA]["source"].endswith("/certs/mkcert-root-ca.pem"), name
        assert mounts[ROOT_CA]["read_only"] is True, name


@pytest.mark.parametrize("stack", ["ducklake", "iceberg"])
def test_issuer_network_holds_only_its_services(stack: str, request: pytest.FixtureRequest) -> None:
    """The code servers and Lakekeeper reach the issuer over a network of their own, and never join app."""
    services = request.getfixturevalue(stack)
    members = {name for name, service in services.items() if "issuer" in (service.get("networks") or {})}
    assert members == {"traefik", *WRITERS, "lakekeeper", "lakekeeper-init"} & set(services)
    for name in members - {"traefik"}:
        assert set(services[name]["networks"]) == {"db", "issuer"}, name
    for name in READERS:
        assert set(services[name]["networks"]) >= {"app", "db"}, name
    for name in ("app", "issuer"):
        assert f"auth.{DOMAIN}" in services["traefik"]["networks"][name]["aliases"], name


def test_prod_keeps_code_servers_off_app(tmp_path: Path) -> None:
    """No service that faces the users reaches the gRPC port of a code server in production."""
    env = {"ACME_EMAIL": "ops@example.test"}
    services = render_project(tmp_path, env, files=(COMPOSE_FILE, PROD_FILE))["services"]
    assert set(services["dagster-code"]["networks"]) == {"db", "issuer"}
    assert set(services["traefik"]["networks"]) == {"app", "issuer"}


def test_lakekeeper_checks_the_audience(iceberg: Services, tmp_path: Path) -> None:
    """Lakekeeper takes only tokens for its own project, and none before that project exists."""
    env = iceberg["lakekeeper"]["environment"]
    assert env["LAKEKEEPER__OPENID_PROVIDER_URI"] == f"https://auth.{DOMAIN}"
    assert (env["LAKEKEEPER__OPENID_AUDIENCE"], env["LAKEKEEPER__OPENID_SUBJECT_CLAIM"]) == (PROJECT_ID, "sub")
    # Lakekeeper skips the check without an audience, so an empty project ID must not leave it empty.
    empty = render(tmp_path, {**ICEBERG_ENV, "LAKEKEEPER_PROJECT_ID": ""})
    assert empty["lakekeeper"]["environment"]["LAKEKEEPER__OPENID_AUDIENCE"] == "unset"


@pytest.mark.parametrize("name", sorted(LAKEKEEPER_SERVICES))
def test_lakekeeper_services_run_hardened(iceberg: Services, name: str) -> None:
    """Each new service runs read-only, without capabilities, not as root and without a host port."""
    service = iceberg[name]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert not service.get("ports")
    # The images of OpenFGA and srdp-setup name their own user, the one of Lakekeeper runs as root.
    assert name not in {"lakekeeper", "lakekeeper-migrate"} or service["user"] == "65532:65532"


def test_lakekeeper_has_no_route() -> None:
    """Traefik gives neither Lakekeeper nor OpenFGA a route."""
    for path in (REPO_ROOT / "config" / "traefik").rglob("*.yml"):
        assert "lakekeeper" not in path.read_text().lower(), path
        assert "openfga" not in path.read_text().lower(), path


def test_prod_needs_no_mkcert_ca(tmp_path: Path) -> None:
    """With the certificates of Let's Encrypt, no lake client mounts or trusts the mkcert CA."""
    env = {**ICEBERG_ENV, "ACME_EMAIL": "ops@example.test"}
    services = render_project(tmp_path, env, files=(COMPOSE_FILE, PROD_FILE))["services"]
    lake = {name: services[name] for name in services if name in CLIENTS | LAKEKEEPER_SERVICES}
    assert len(lake) == len(CLIENTS | LAKEKEEPER_SERVICES) - 1
    assert [name for name, service in lake.items() if "mkcert" in json.dumps(service)] == []
    assert "SSL_CERT_FILE" not in services["lakekeeper"]["environment"]


def test_prod_keeps_the_other_mounts(tmp_path: Path) -> None:
    """The prod overlay drops only the CA from the volumes of the base file."""
    env = {**ICEBERG_ENV, "ACME_EMAIL": "ops@example.test"}
    base = render_project(tmp_path, env)["services"]
    prod = render_project(tmp_path, env, files=(COMPOSE_FILE, PROD_FILE))["services"]
    for name in (CLIENTS | LAKEKEEPER_SERVICES) & set(prod):
        wanted = [mount for mount in base[name].get("volumes", []) if mount["target"] != ROOT_CA]
        assert prod[name].get("volumes", []) == wanted, name
