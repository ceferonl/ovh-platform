# SPDX-License-Identifier: MPL-2.0
"""Setup of the Iceberg probe (#382): Zitadel accounts, Garage bucket, Lakekeeper warehouse and grants.

``just iceberg-probe-up`` runs both steps. Each step changes only what is missing, so a second run is safe.
The step ``identities`` needs Zitadel, and writes the project id and the clients to the secret file.
The step ``warehouse`` needs Lakekeeper, which reads that project id as audience at its start.
"""

import logging
import ssl
import sys

from iceberg_probe_client import (
    BUCKET,
    ISSUER,
    KEY_PREFIX,
    S3_REGION,
    SECRET_FILE,
    WAREHOUSE,
    Account,
    Client,
    HttpApi,
    ProbeSettings,
    lakekeeper_api,
    set_warehouse_grants,
    warehouse_id,
)
from pydantic import SecretStr

from srdp.setup.garage import GarageTarget, setup_garage
from srdp.setup.local_secrets import set_env

logger = logging.getLogger(__name__)

GARAGE_ADMIN_URL = "http://127.0.0.1:13903"
PROJECT = "iceberg-probe"
# Question 6 of the probe uses candidate, with other privileges in each round.
ACCOUNTS: tuple[Account, ...] = ("admin", "writer", "reader", "candidate")
DEFAULT_PROJECT_ID = "00000000-0000-0000-0000-000000000000"
# The privileges on the warehouse. Question 6 of the probe measures that the writer needs no more.
GRANTS: dict[Account, tuple[str, ...]] = {"writer": ("create", "modify"), "reader": ("select",)}


def _ensure_project(zitadel: HttpApi) -> str:
    """Return the id of the Zitadel project, and create the project when it is missing."""
    query: dict[str, object] = {"queries": [{"nameQuery": {"name": PROJECT, "method": "TEXT_QUERY_METHOD_EQUALS"}}]}
    found = zitadel.call("POST", "/management/v1/projects/_search", query).get("result") or []
    return found[0]["id"] if found else zitadel.call("POST", "/management/v1/projects", {"name": PROJECT})["id"]


def _ensure_client(zitadel: HttpApi, name: str, stored: Client | None) -> Client:
    """Return the client of a machine user with JWT access tokens, with a new secret when the stored one is not its own."""
    user_name = f"lakekeeper-{name}"
    query: dict[str, object] = {
        "queries": [{"userNameQuery": {"userName": user_name, "method": "TEXT_QUERY_METHOD_EQUALS"}}]
    }
    found = zitadel.call("POST", "/management/v1/users/_search", query).get("result") or []
    if found:
        user_id = found[0]["id"]
    else:
        body: dict[str, object] = {
            "userName": user_name,
            "name": user_name,
            "accessTokenType": "ACCESS_TOKEN_TYPE_JWT",
        }
        user_id = zitadel.call("POST", "/management/v1/users/machine", body)["userId"]
    if stored is not None and stored.user_id == user_id:
        return stored
    logger.info("New client secret for %s.", user_name)
    secret = zitadel.call("PUT", f"/management/v1/users/{user_id}/secret", {})
    return Client(client_id=secret["clientId"], client_secret=SecretStr(secret["clientSecret"]), user_id=user_id)


def setup_identities(settings: ProbeSettings) -> None:
    """Create the bucket with its two keys, the Zitadel project and the accounts, and store the clients."""
    setup_garage(
        GarageTarget(
            enabled=True,
            admin_url=GARAGE_ADMIN_URL,
            bucket=BUCKET,
            admin_token=settings.garage_admin_token,
            writer_key_id=settings.s3_writer_key_id,
            writer_secret=settings.s3_writer_secret,
            reader_key_id=settings.s3_reader_key_id,
            reader_secret=settings.s3_reader_secret,
        )
    )
    token = SecretStr((settings.dir / "pat" / "admin.pat").read_text().strip())
    zitadel = HttpApi(ISSUER, token, ssl.create_default_context(cafile=str(settings.ca_file)))
    values = {"ICEBERG_PROBE_ZITADEL_PROJECT_ID": _ensure_project(zitadel)}
    for name in ACCOUNTS:
        client = _ensure_client(zitadel, name, settings.clients.get(name))
        prefix = f"ICEBERG_PROBE_CLIENTS__{name.upper()}__"
        values[f"{prefix}CLIENT_ID"] = client.client_id
        values[f"{prefix}CLIENT_SECRET"] = client.client_secret.get_secret_value()
        values[f"{prefix}USER_ID"] = client.user_id
    # The file exists with mode 600, and write_text keeps the mode.
    SECRET_FILE.write_text(set_env(SECRET_FILE.read_text(), values))
    logger.info("Zitadel project and %d accounts are ready.", len(ACCOUNTS))


def _create_warehouse(admin: HttpApi, settings: ProbeSettings) -> None:
    """Create the warehouse on Garage, without STS and without remote signing."""
    body: dict[str, object] = {
        "warehouse-name": WAREHOUSE,
        "project-id": DEFAULT_PROJECT_ID,
        "storage-profile": {
            "type": "s3",
            "bucket": BUCKET,
            "key-prefix": KEY_PREFIX,
            "endpoint": f"http://{settings.s3_endpoint}",
            "region": S3_REGION,
            "path-style-access": True,
            "flavor": "s3-compat",
            "sts-enabled": False,
            "remote-signing-enabled": False,
        },
        "storage-credential": {
            "type": "s3",
            "credential-type": "access-key",
            "aws-access-key-id": settings.s3_writer_key_id,
            "aws-secret-access-key": settings.s3_writer_secret.get_secret_value(),
        },
        "delete-profile": {"type": "hard"},
    }
    admin.call("POST", "/management/v1/warehouse", body)


def setup_warehouse(settings: ProbeSettings) -> None:
    """Bootstrap Lakekeeper, create the warehouse and give the writer and the reader their privileges."""
    admin = lakekeeper_api(settings, "admin")
    if not admin.call("GET", "/management/v1/info")["bootstrapped"]:
        admin.call("POST", "/management/v1/bootstrap", {"accept-terms-of-use": True})
        logger.info("Lakekeeper bootstrapped.")
    if warehouse_id(admin) is None:
        _create_warehouse(admin, settings)
    for name in ACCOUNTS:
        user = {"id": settings.clients[name].lakekeeper_id, "name": f"lakekeeper-{name}", "user-type": "application"}
        admin.call("POST", "/management/v1/user", {**user, "update-if-exists": True})
    for name, relations in GRANTS.items():
        set_warehouse_grants(admin, settings.clients[name].lakekeeper_id, relations)
    logger.info("Warehouse %s is ready on %s.", WAREHOUSE, settings.catalog_url)


def main() -> int:
    """Run the setup step that the first argument names."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    steps = {"identities": setup_identities, "warehouse": setup_warehouse}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:  # noqa: PLR2004 - the program name and one step
        logger.error("Give one step: %s", " or ".join(steps))
        return 2
    steps[sys.argv[1]](ProbeSettings())
    return 0


if __name__ == "__main__":
    sys.exit(main())
