"""Create the oauth2-proxy OIDC client in Zitadel and store it in OVHcloud Secret Manager."""

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from srdp.setup.local_secrets import (
    ensure_hhs_project,
    gated_hosts,
    provision_oidc,
    secret_value,
    usable_client_id,
    zitadel_admin,
)
from srdp.setup.okms_secrets import OkmsClient, SecretStore, fetch_token

logger = logging.getLogger(__name__)

OIDC_PATH = "srdp/srdp-oauth2-proxy"
PAT_SECRET = "iam-admin-pat"  # noqa: S105  # name of a Secret, not a value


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


def main(argv: list[str]) -> None:
    """Provision the Zitadel client for ``argv = [namespace, domain, env]`` and write its client ID to stdout.

    It also makes the HHs project, writes its ID to ConfigMap ``srdp-hhs-oeapi`` and keeps the service accounts
    in ``~/.config/srdp-hhs/hhs-padc-<env>-accounts`` with mode 600.

    The credentials for Secret Manager come from ``OVH_CLIENT_ID``, ``OVH_CLIENT_SECRET``, ``OKMS_ID``
    and ``OKMS_REST_ENDPOINT``. The Zitadel admin token comes from the Secret ``iam-admin-pat``.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    namespace, domain, env = argv
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    store = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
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
    accounts_path = Path.home() / ".config" / "srdp-hhs" / f"hhs-padc-{env}-accounts"
    ensure_hhs_project(api, namespace, accounts_path, None)
    sys.stdout.write(f"{client_id}\n")


if __name__ == "__main__":
    main(sys.argv[1:])
