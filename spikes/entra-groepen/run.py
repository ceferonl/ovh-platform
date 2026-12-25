# SPDX-License-Identifier: MPL-2.0
"""Runner of spike #167: ``up``, ``provision``, ``serve`` and ``down``.

``provision`` sets up Zitadel: project, role, OIDC app, webhook user, target and the stub IdP.
"""

import json
import logging
import os
import secrets
import signal
import ssl
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "spikes" / "entra-groepen"
DATA = ROOT / ".data" / "entra-spike"
CA = DATA / "certs" / "rootCA.pem"
SECRETS = Path.home() / ".config" / "platform" / "entra-spike.secrets"
APP_SECRETS = SECRETS.with_name("entra-spike-app.secrets")
ZITADEL = "https://auth.spike167.localhost:8443"
ROLE = "hr-reader"
STUB_GROUP = "11111111-1111-1111-1111-111111111111"
REDIRECT = "http://localhost:8170/callback"
STATE = DATA / "state.json"
logger = logging.getLogger("entra-spike")
PYTHON_PATH = [str(ROOT), str(ROOT / "projects" / "hr" / "src"), str(ROOT / "projects" / "oeapi" / "src")]
sys.path[:0] = PYTHON_PATH


def read_secrets(path: Path = SECRETS) -> dict[str, str]:
    """Read a secret file of the spike."""
    pairs = (line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return dict(pairs)


def write_secrets(values: dict[str, str]) -> None:
    """Replace the secret file with mode 0600."""
    SECRETS.touch(mode=0o600)
    SECRETS.chmod(0o600)
    SECRETS.write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def compose(*args: str) -> None:
    """Run docker compose on the spike project."""
    env = {**os.environ, **read_secrets(), "SRDP_UID": str(os.getuid()), "SRDP_GID": str(os.getgid())}
    subprocess.run(["docker", "compose", "-f", str(HERE / "compose.yml"), *args], check=True, env=env)  # noqa: S603, S607


def up() -> None:
    """Create the secrets on the first run and start the stack."""
    if not SECRETS.exists():
        write_secrets(
            {
                "ENTRA_SPIKE_PG_USER": "postgres",
                "ENTRA_SPIKE_PG_PASSWORD": secrets.token_hex(24),
                "ENTRA_SPIKE_ZITADEL_DB_PASSWORD": secrets.token_hex(24),
                "ENTRA_SPIKE_MASTERKEY": secrets.token_hex(16),
                "ENTRA_SPIKE_ZITADEL_ADMIN_PASSWORD": f"Aa1!{secrets.token_hex(16)}",
            }
        )
    compose("up", "-d", "--wait")


def trust() -> ssl.SSLContext:
    """Return a context that trusts the mkcert root CA."""
    return ssl.create_default_context(cafile=CA)


def admin() -> httpx.Client:
    """Return a client with the token of the first instance admin."""
    token = (DATA / "pat" / "admin.pat").read_text().strip()
    return httpx.Client(base_url=ZITADEL, verify=trust(), headers={"Authorization": f"Bearer {token}"}, timeout=20)


def call(client: httpx.Client, method: str, path: str, body: dict | None = None) -> dict:
    """Call Zitadel and raise with its error body."""
    response = client.request(method, path, json=body)
    if response.is_error:
        msg = f"{method} {path}: {response.status_code} {response.text}"
        raise RuntimeError(msg)
    return response.json()


def add_idp(client: httpx.Client, path: str, body: dict) -> str:
    """Create an IdP and show it on the login screen."""
    options = {"isLinkingAllowed": True, "isCreationAllowed": True, "isAutoCreation": False, "isAutoUpdate": False}
    idp = call(client, "POST", path, {**body, "providerOptions": options})["id"]
    call(client, "POST", "/admin/v1/policies/login/idps", {"idpId": idp})
    return idp


def provision() -> None:
    """Set up a fresh Zitadel for the spike."""
    api = admin()
    call(api, "POST", "/admin/v1/trusted_domains", {"domain": "AUTH.SPIKE167.LOCALHOST"})
    project = call(api, "POST", "/management/v1/projects", {"name": "spike", "projectRoleAssertion": True})["id"]
    call(api, "POST", f"/management/v1/projects/{project}/roles", {"roleKey": ROLE, "displayName": ROLE})
    oidc = {
        "name": "driver", "redirectUris": [REDIRECT], "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"],
        "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"], "appType": "OIDC_APP_TYPE_NATIVE",
        "authMethodType": "OIDC_AUTH_METHOD_TYPE_NONE", "accessTokenType": "OIDC_TOKEN_TYPE_JWT",
        "accessTokenRoleAssertion": True, "devMode": True,
    }  # fmt: skip
    client_id = call(api, "POST", f"/management/v1/projects/{project}/apps/oidc", oidc)["clientId"]

    hook = call(api, "POST", "/management/v1/users/machine", {"userName": "role-sync", "name": "Role sync"})["userId"]
    pat = call(api, "POST", f"/management/v1/users/{hook}/pats", {"expirationDate": "2027-12-31T00:00:00Z"})["token"]
    member = {"userId": hook, "roles": ["ORG_USER_PERMISSION_EDITOR"]}
    call(api, "POST", "/management/v1/orgs/me/members", member)

    target = {
        "name": "role-sync", "restWebhook": {"interruptOnError": True}, "timeout": "10s",
        "endpoint": "http://host.docker.internal:8177/create-session",
    }  # fmt: skip
    created = call(api, "POST", "/v2/actions/targets", target)
    method = "/zitadel.session.v2.SessionService/CreateSession"
    execution = {"condition": {"request": {"method": method}}, "targets": [created["id"]]}
    call(api, "PUT", "/v2/actions/executions", execution)

    stub = {
        "name": "Stub", "issuer": "https://idp.spike167.localhost:8443", "clientId": "zitadel",
        "clientSecret": "stub", "scopes": ["openid", "profile", "email"],
    }  # fmt: skip
    idp = add_idp(api, "/admin/v1/idps/generic_oidc", stub)
    write_secrets(
        read_secrets() | {"ENTRA_SPIKE_HOOK_TOKEN": pat, "ENTRA_SPIKE_HOOK_SIGNING_KEY": created["signingKey"]}
    )
    ids = {"project": project, "client": client_id, "stub_idp": idp, "groups": {STUB_GROUP: ROLE}}
    STATE.write_text(json.dumps(ids, indent=2))
    logger.info("provisioned project %s", project)


def entra(group_id: str) -> None:
    """Add the Entra ID test app as the IdP Microsoft and map one of its groups to the role."""
    ids = json.loads(STATE.read_text())
    if "entra_idp" not in ids:
        app = read_secrets(APP_SECRETS)
        body = {
            "name": "Microsoft", "clientId": app["ENTRA_SPIKE_APP_CLIENT_ID"],
            "clientSecret": app["ENTRA_SPIKE_APP_CLIENT_SECRET"],
            "tenant": {"tenantId": app["ENTRA_SPIKE_APP_TENANT_ID"]}, "emailVerified": True,
        }  # fmt: skip
        with admin() as api:
            ids["entra_idp"] = add_idp(api, "/admin/v1/idps/azure", body)
    ids["groups"][group_id] = ROLE
    STATE.write_text(json.dumps(ids, indent=2))
    logger.info("group %s gives %s, restart the webhook", group_id, ROLE)


def seed_ods() -> dict[str, str]:
    """Fill the ODS of the spike with the synthetic HR seed and return the reader settings."""
    from pydantic import SecretStr  # noqa: PLC0415
    from tests.projects.hr.conftest import _as_bronze  # noqa: PLC0415

    from etl.gold import build_contracts, build_employees, build_organisations  # noqa: PLC0415
    from etl.gold_ods import ODS_TABLES  # noqa: PLC0415
    from etl.silver import clean_employments, clean_organisations, clean_persons  # noqa: PLC0415
    from seed.generate import REFERENCE_DATE, generate  # noqa: PLC0415
    from srdp.layers import current_rows  # noqa: PLC0415
    from srdp.ods.tables import OdsSettings, connect, project  # noqa: PLC0415
    from srdp.setup.bootstrap import DatabaseTarget, SetupSettings, bootstrap_databases  # noqa: PLC0415
    from srdp.setup.catalog import setup_catalogs  # noqa: PLC0415

    values = read_secrets()
    reader, writer = values["ENTRA_SPIKE_ZITADEL_DB_PASSWORD"][:20], values["ENTRA_SPIKE_ZITADEL_DB_PASSWORD"][20:40]
    os.environ["POSTGRES_PASSWORD"] = values["ENTRA_SPIKE_PG_PASSWORD"]
    setup = SetupSettings(  # ty: ignore[missing-argument]
        pg_host="127.0.0.1",
        pg_port=15467,
        databases=[DatabaseTarget(name="ods", role="ods_writer", reader_role="ods_reader", ducklake_catalog=False)],
        passwords={"ods_writer": SecretStr(writer), "ods_reader": SecretStr(reader)},
    )
    bootstrap_databases(setup)
    setup_catalogs(setup)
    bronze = type(generate())(*(_as_bronze(frame) for frame in generate()))
    persons = clean_persons(bronze.employees).valid
    units = clean_organisations(bronze.organisation_units, persons).valid
    employments = clean_employments(bronze.contracts, persons, units).valid
    organisations = build_organisations(units)
    contracts = build_contracts(employments, persons, units)
    employees = build_employees(persons, contracts, organisations, REFERENCE_DATE)
    gold = {"organisation": organisations, "contract": contracts, "employee": employees}
    conn = connect(OdsSettings(host="127.0.0.1", port=15467, db="ods", user="ods_writer", password=SecretStr(writer)))
    with conn, conn.cursor() as cur:
        for entity, table in ODS_TABLES.items():
            project(cur, table, current_rows(gold[entity]).select(table.columns))
    conn.close()
    return {
        "ODS_PG_HOST": "127.0.0.1", "ODS_PG_PORT": "15467", "ODS_PG_DB": "ods",
        "ODS_PG_USER": "ods_reader", "ODS_PG_PASSWORD": reader,
    }  # fmt: skip


def service_env() -> dict[str, str]:
    """Return the environment of the webhook and the HR API."""
    ids = json.loads(STATE.read_text())
    return {
        **os.environ, **read_secrets(), "PYTHONPATH": os.pathsep.join(PYTHON_PATH),
        "ENTRA_SPIKE_HOOK_ZITADEL_URL": ZITADEL, "ENTRA_SPIKE_HOOK_CA_BUNDLE": str(CA),
        "ENTRA_SPIKE_HOOK_PROJECT_ID": ids["project"], "ENTRA_SPIKE_HOOK_GROUP_ROLES": json.dumps(ids["groups"]),
        "OEAPI_ISSUER": ZITADEL, "OEAPI_PROJECT_ID": ids["project"],
        "OEAPI_JWKS_URL": f"{ZITADEL}/oauth/v2/keys", "OEAPI_CA_BUNDLE": str(CA),
    }  # fmt: skip


def webhook() -> None:
    """Replace this process with the webhook."""
    os.execve(sys.executable, [sys.executable, str(HERE / "webhook.py")], service_env())  # noqa: S606


def serve() -> None:
    """Run the webhook, the stub IdP and the HR API until interrupted."""
    env = {**service_env(), **seed_ods()}
    commands = [
        [sys.executable, str(HERE / "webhook.py")],
        [sys.executable, str(HERE / "stub_idp.py")],
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8169",
            "--log-level",
            "warning",
        ],
    ]
    running = [subprocess.Popen(command, env=env, cwd=ROOT) for command in commands]  # noqa: S603
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while all(process.poll() is None for process in running):
            time.sleep(1)
        logger.error("a process stopped: %s", [process.returncode for process in running])
    finally:
        for process in running:
            process.terminate()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    actions = {
        "up": up,
        "provision": provision,
        "entra": lambda: entra(sys.argv[2]),
        "serve": serve,
        "webhook": webhook,
        "down": lambda: compose("down", "-v"),
    }
    actions[sys.argv[1]]()
