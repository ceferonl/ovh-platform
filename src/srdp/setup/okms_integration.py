"""Fill the integration OKMS domain from the data-platform OKMS domain.

The integration cluster reads the paths under ``integration/`` through its own ESO token.
``COPIES`` names the secrets that are copied. The public SFTP keys follow the copied private keys.
The SOAP keystores are made once, and an existing path is never replaced.
Every source path is read and every key is made before the first write, so a failure there writes nothing.
An optional copy is skipped when its source path does not exist.

Run through ``just padd-secrets <env>``.
"""

import logging
import os
import sys
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from srdp.setup.integration_keys import sftp_public_keys, soap_keystores
from srdp.setup.okms_secrets import OkmsClient, SecretStore, fetch_token, put_data

logger = logging.getLogger(__name__)

SFTP_PATH = "srdp/srdp-uc3-sftp"
SOAP_PATH = "srdp/srdp-soap"
SFTP_PUBLIC_PATH = "integration/srdp-uc3-sftp-public"
SOAP_KEYS_PATH = "integration/srdp-soap-keys"
SFTP_KEYS = ("client-private-key", "host-private-key")
SOAP_PASSWORDS = ("sender-keystore-password", "truststore-password")


class Copy(BaseModel):
    """The keys copied from a source path to a target path."""

    model_config = ConfigDict(frozen=True)

    source: str
    keys: tuple[str, ...]
    target: str
    optional: bool = False


COPIES: tuple[Copy, ...] = (
    Copy(source="srdp/srdp-ods-pg-reader", keys=("password",), target="integration/srdp-ods-pg-reader"),
    Copy(source="srdp/srdp-uc3", keys=("db-password",), target="integration/srdp-uc3"),
    Copy(source="srdp/srdp-hr-cdc", keys=("password",), target="integration/srdp-hr-cdc", optional=True),
    Copy(
        source="srdp/srdp-gravitee",
        keys=("db-password", "admin-password", "jwt-secret", "node-password", "properties-encryption-secret"),
        target="integration/srdp-gravitee",
    ),
    Copy(source=SFTP_PATH, keys=SFTP_KEYS, target="integration/srdp-uc3-sftp"),
    Copy(source=SOAP_PATH, keys=SOAP_PASSWORDS, target="integration/srdp-soap"),
    Copy(source="srdp/srdp-dhi-pull", keys=("username", "token"), target="integration/dhi-pull"),
    Copy(source="srdp/srdp-monitoring-write", keys=("password",), target="integration/monitoring-write"),
)


def _select_keys(path: str, data: Mapping[str, object] | None, keys: tuple[str, ...]) -> dict[str, str]:
    """Return the values of the keys from the data of a source path.

    Raises:
        ValueError: If the path or a key is missing.
        TypeError: If the value of a key is not a string.
    """
    values: dict[str, str] = {}
    for key in keys:
        if data is None or key not in data:
            msg = f"source secret {path} has no key {key}"
            raise ValueError(msg)
        value = data[key]
        if not isinstance(value, str):
            msg = f"source secret {path} has no string value for key {key}"
            raise TypeError(msg)
        values[key] = value
    return values


def copy_secrets(source: SecretStore, target: SecretStore, copies: tuple[Copy, ...]) -> list[str]:
    """Copy the keys to their target path and skip a target that already holds the values.

    An optional copy without a source path gives a warning and is skipped.

    Args:
        source: The data-platform secret store.
        target: The integration secret store.
        copies: The keys to copy.

    Returns:
        The target paths that were written.

    Raises:
        ValueError: If a required source path or a key is missing. Nothing is written then.
        TypeError: If the value of a source key is not a string. Nothing is written then.
    """
    planned: list[tuple[Copy, dict[str, str], dict[str, object] | None]] = []
    for item in copies:
        data = source.read(item.source)
        if data is None and item.optional:
            logger.warning("source secret %s does not exist, %s is not written", item.source, item.target)
            continue
        planned.append((item, _select_keys(item.source, data, item.keys), target.read(item.target)))
    written: list[str] = []
    for item, wanted, current in planned:
        if current == wanted:
            continue
        if current is None:
            target.create(item.target, wanted)
        else:
            target.update(item.target, wanted)
        logger.info("wrote %s with keys %s", item.target, ", ".join(item.keys))
        written.append(item.target)
    return written


def _derived_secrets(source: SecretStore, target: SecretStore) -> dict[str, dict[str, str]]:
    """Return the data per target path that is made from the source, without keystores that already exist."""
    sftp = _select_keys(SFTP_PATH, source.read(SFTP_PATH), SFTP_KEYS)
    public = sftp_public_keys(sftp["host-private-key"], sftp["client-private-key"])
    derived = {SFTP_PUBLIC_PATH: {"known-hosts": public.known_hosts, "authorized-keys": public.authorized_keys}}
    if target.read(SOAP_KEYS_PATH) is None:
        soap = _select_keys(SOAP_PATH, source.read(SOAP_PATH), SOAP_PASSWORDS)
        stores = soap_keystores(soap["sender-keystore-password"], soap["truststore-password"])
        derived[SOAP_KEYS_PATH] = {
            "sender-p12": stores.sender_p12,
            "untrusted-p12": stores.untrusted_p12,
            "truststore-p12": stores.truststore_p12,
        }
    return derived


def fill_integration_domain(source: SecretStore, target: SecretStore) -> None:
    """Copy the secrets, and write the public SFTP keys and the first SOAP keystores.

    Args:
        source: The data-platform secret store.
        target: The integration secret store.

    Raises:
        ValueError: If a required source path or a key is missing. Nothing is written then.
        TypeError: If the value of a source key is not a string. Nothing is written then.
        RuntimeError: If ``ssh-keygen`` or ``openssl`` fails. Nothing is written then.
    """
    derived = _derived_secrets(source, target)
    copy_secrets(source, target, COPIES)
    for path, data in derived.items():
        if put_data(target, path, data):
            logger.info("wrote %s with keys %s", path, ", ".join(data))


def main(argv: list[str]) -> None:
    """Fill the integration domain with the credentials and OKMS domains from the environment."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if argv:
        msg = f"unexpected arguments: {' '.join(argv)}"
        raise SystemExit(msg)
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    source = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    target = OkmsClient(os.environ["INTEGRATION_OKMS_REST_ENDPOINT"], os.environ["INTEGRATION_OKMS_ID"], token)
    fill_integration_domain(source, target)


if __name__ == "__main__":
    main(sys.argv[1:])
