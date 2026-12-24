"""Create the oauth2-proxy OIDC client in Zitadel and store it in OVHcloud Secret Manager."""

import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from srdp.setup.local_secrets import (
    DemoSetup,
    ensure_demo_project,
    ensure_entra_idp,
    env_value,
    gated_hosts,
    provision_oidc,
    secret_value,
    usable_client_id,
    zitadel_admin,
    zitadel_admin_api,
)
from srdp.setup.okms_secrets import ENTRA_FIELDS, ENTRA_PATH, OkmsClient, SecretStore, fetch_token, put_data

logger = logging.getLogger(__name__)

OIDC_PATH = "srdp/srdp-oauth2-proxy"
UC3_CLIENT_PATH = "integration/uc3-client"
PAT_SECRET = "iam-admin-pat"  # noqa: S105  # name of a Secret, not a value
IDP_FIELDS = ("tenant-id", "client-id", "client-secret")


@dataclass(frozen=True)
class EntraLogin:
    """The Entra IdP settings and the Entra test user of pad C."""

    idp: str = field(repr=False)
    user: str


def put_oidc_client(store: SecretStore, client_id: str, client_secret: str) -> None:
    """Write the client on the oauth2-proxy path and keep every other key there.

    Args:
        store: The secret store.
        client_id: The Zitadel client ID.
        client_secret: The Zitadel client secret.
    """
    current = store.read(OIDC_PATH)
    data = {**(current or {}), "client-id": client_id, "client-secret": client_secret}
    if current is None:
        store.create(OIDC_PATH, data)
    else:
        store.update(OIDC_PATH, data)


def stored_client(store: SecretStore) -> tuple[str | None, str | None]:
    """Return the client ID and secret on the oauth2-proxy path, with ``None`` for a missing value.

    Raises:
        TypeError: If a key holds a value that is not a string.
    """
    current = store.read(OIDC_PATH) or {}
    return _optional_text(current, "client-id"), _optional_text(current, "client-secret")


def _optional_text(data: Mapping[str, object], key: str) -> str | None:
    """Return the string on ``key``, or ``None`` when the key is missing."""
    value = data.get(key)
    if value is None or isinstance(value, str):
        return value
    msg = f"key {key} on {OIDC_PATH} is not a string but {type(value).__name__}"
    raise TypeError(msg)


def stored_entra(store: SecretStore) -> EntraLogin:
    """Read the Entra login settings from ``srdp/srdp-entra``.

    Args:
        store: The secret store.

    Returns:
        The IdP settings as ``KEY=value`` lines and the Entra test user.

    Raises:
        RuntimeError: If the path is missing, or a field is missing, empty or not a string.
            The message names the path and the field, never a value.
    """
    current = store.read(ENTRA_PATH)
    if current is None:
        msg = f"{ENTRA_PATH} missing in Secret Manager, run just padc-secrets"
        raise RuntimeError(msg)
    values: dict[str, str] = {}
    for name in ENTRA_FIELDS:
        value = current.get(name)
        if not isinstance(value, str) or not value.strip():
            msg = f"field {name} on {ENTRA_PATH} is missing or empty"
            raise RuntimeError(msg)
        values[name] = value.strip()
    idp = "\n".join(f"{ENTRA_FIELDS[name]}={values[name]}" for name in IDP_FIELDS)
    return EntraLogin(idp=idp, user=values["hr-demo-user"])


def put_uc3_client(store: SecretStore, setup: DemoSetup) -> bool:
    """Write the Zitadel client of UC3 with the project ID, when the stored data differs.

    Args:
        store: The secret store of the integration domain.
        setup: The project ID and the service accounts.

    Returns:
        True when the call wrote a version.

    Raises:
        RuntimeError: If the accounts hold no client ID or client secret of UC3.
    """
    data = {"project-id": setup.project_id}
    for key, name in (("client-id", "CLIENT_ID_UC3"), ("client-secret", "CLIENT_SECRET_UC3")):
        value = env_value(setup.accounts, name)
        if not value:
            msg = f"{name} missing in the service accounts"
            raise RuntimeError(msg)
        data[key] = value
    return put_data(store, UC3_CLIENT_PATH, data)


def accounts_file(folder: Path, env: str) -> Path:
    """Return the accounts file of one environment, and rename a ``<prefix>-`` variant of it to that name.

    Args:
        folder: The folder of the file. It can be missing.
        env: The environment name.

    Returns:
        The path ``folder / padc-<env>-accounts``. The file does not have to exist.

    Raises:
        RuntimeError: If the file is missing and more than one ``<prefix>-`` variant exists.
            The message names the variants.
    """
    path = folder / f"padc-{env}-accounts"
    old = sorted(folder.glob(f"*-{path.name}"))
    if path.exists():
        if old:
            logger.warning("%s exists, ignored: %s", path.name, ", ".join(p.name for p in old))
        return path
    if len(old) > 1:
        msg = f"more than one old accounts file in {folder}: {', '.join(p.name for p in old)}"
        raise RuntimeError(msg)
    if old:
        old[0].rename(path)
        logger.info("Renamed %s to %s.", old[0].name, path.name)
    return path


def main(argv: list[str]) -> None:
    """Provision the Zitadel client for ``argv = [namespace, domain, env]`` and write its client ID to stdout.

    The Entra values come from ``srdp/srdp-entra`` in Secret Manager, where ``just padc-secrets`` puts them.
    It sets the Zitadel IdP ``Microsoft`` from them. It also makes the demo project, gives the Entra user the role
    ``hr-reader``, writes the project ID to ConfigMap ``srdp-oeapi`` and keeps the service accounts
    in ``~/.config/platform/padc-<env>-accounts`` with mode 600.

    The credentials for Secret Manager come from ``OVH_CLIENT_ID``, ``OVH_CLIENT_SECRET``, ``OKMS_ID``
    and ``OKMS_REST_ENDPOINT``. The Zitadel admin token comes from the Secret ``iam-admin-pat``.
    With ``INTEGRATION_OKMS_ID`` and ``INTEGRATION_OKMS_REST_ENDPOINT``, the client of UC3 also goes to the integration domain.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    namespace, domain, env = argv
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    store = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    entra = stored_entra(store)
    api = zitadel_admin(
        lambda: secret_value(namespace, PAT_SECRET, "pat"),
        f"Secret {PAT_SECRET} not found, is Zitadel deployed?",
        domain,
    )
    client_id, client_secret = stored_client(store)
    new = provision_oidc(api, gated_hosts(namespace), usable_client_id(client_id, client_secret))
    if new is None:
        logger.info("oauth2-proxy already has the Zitadel app.")
    else:
        client_id = new[0]
        put_oidc_client(store, *new)
        logger.info("wrote %s with keys client-id, client-secret", OIDC_PATH)
    pat = (secret_value(namespace, PAT_SECRET, "pat") or "").strip()
    ensure_entra_idp(zitadel_admin_api(domain, pat), entra.idp)
    accounts_path = accounts_file(Path.home() / ".config" / "platform", env)
    setup = ensure_demo_project(api, namespace, accounts_path, entra.user)
    integration_id = os.environ.get("INTEGRATION_OKMS_ID")
    integration_endpoint = os.environ.get("INTEGRATION_OKMS_REST_ENDPOINT")
    if not integration_id or not integration_endpoint:
        logger.info("no integration domain set, %s is not written", UC3_CLIENT_PATH)
    elif put_uc3_client(OkmsClient(integration_endpoint, integration_id, token), setup):
        logger.info("wrote %s with keys client-id, client-secret, project-id", UC3_CLIENT_PATH)
    sys.stdout.write(f"{client_id}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
