"""Copy the role passwords, the dhi.io pull login and the metrics write password from the data-platform OKMS domain to the integration OKMS domain.

The integration cluster reads the target paths through its own ESO token. Every source path and target
path is read before the first write, so a failed read writes nothing.

Run through ``just padd-secrets <env>``.
"""

import logging
import os
import sys

from pydantic import BaseModel, ConfigDict

from srdp.setup.okms_secrets import OkmsClient, SecretStore, fetch_token

logger = logging.getLogger(__name__)


class Copy(BaseModel):
    """One key copied from a source path to a target path."""

    model_config = ConfigDict(frozen=True)

    source: str
    key: str
    target: str


COPIES: tuple[Copy, ...] = (
    Copy(source="srdp/srdp-ods-pg-reader", key="password", target="integration/srdp-ods-pg-reader"),
    Copy(source="srdp/srdp-uc3", key="db-password", target="integration/srdp-uc3"),
    Copy(source="srdp/srdp-dhi-pull", key="username", target="integration/dhi-pull"),
    Copy(source="srdp/srdp-dhi-pull", key="token", target="integration/dhi-pull"),
    Copy(source="srdp/srdp-monitoring-write", key="password", target="integration/monitoring-write"),
)


def copy_secrets(source: SecretStore, target: SecretStore, copies: tuple[Copy, ...]) -> list[str]:
    """Write each target path once with all its keys, and skip a target that already holds them.

    Args:
        source: The data-platform secret store.
        target: The integration secret store.
        copies: The keys to copy.

    Returns:
        The target paths that were written.

    Raises:
        ValueError: If a source path or its key is missing. Nothing is written then.
        TypeError: If the value of a source key is not a string. Nothing is written then.
    """
    wanted: dict[str, dict[str, object]] = {}
    for item in copies:
        data = source.read(item.source)
        if data is None or item.key not in data:
            msg = f"source secret {item.source} has no key {item.key}"
            raise ValueError(msg)
        value = data[item.key]
        if not isinstance(value, str):
            msg = f"source secret {item.source} has no string value for key {item.key}"
            raise TypeError(msg)
        wanted.setdefault(item.target, {})[item.key] = value
    existing = {path: target.read(path) for path in wanted}
    written: list[str] = []
    for path, keys in wanted.items():
        current = existing[path]
        if current == keys:
            continue
        if current is None:
            target.create(path, keys)
        else:
            target.update(path, keys)
        logger.info("wrote %s with keys %s", path, ", ".join(keys))
        written.append(path)
    return written


def main(argv: list[str]) -> None:
    """Copy the keys of ``COPIES`` with the credentials and OKMS domains from the environment."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if argv:
        msg = f"unexpected arguments: {' '.join(argv)}"
        raise SystemExit(msg)
    token = fetch_token(os.environ["OVH_CLIENT_ID"], os.environ["OVH_CLIENT_SECRET"])
    source = OkmsClient(os.environ["OKMS_REST_ENDPOINT"], os.environ["OKMS_ID"], token)
    target = OkmsClient(os.environ["INTEGRATION_OKMS_REST_ENDPOINT"], os.environ["INTEGRATION_OKMS_ID"], token)
    copy_secrets(source, target, COPIES)


if __name__ == "__main__":
    main(sys.argv[1:])
