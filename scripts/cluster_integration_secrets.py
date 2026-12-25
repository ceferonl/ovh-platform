# SPDX-License-Identifier: MPL-2.0
"""Make the Secrets integration-uc3 and integration-soap in a cluster without a secret store for them.

``uv run python scripts/cluster_integration_secrets.py <accounts_file>`` uses the ``kubectl`` context of
``KUBECONFIG``. SFTP keys, SOAP passwords and SOAP keystores that a Secret already holds are kept.
The UC3 client and the project ID follow the accounts file and the cluster.
A value reaches ``kubectl`` only on stdin.
With ``--check`` before the accounts file, the script only checks that file, ``ssh-keygen`` and ``openssl``.
"""

import base64
import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from srdp.setup.integration_keys import sftp_public_keys, soap_keystores
from srdp.setup.local_secrets import LocalSecret, env_value

NAMESPACE = "integration"
PLATFORM_NAMESPACE = "srdp"
PROJECT_CONFIGMAP = "srdp-oeapi"
UC3_SECRET = "integration-uc3"  # noqa: S105  # name of a Secret, gitleaks:allow
SOAP_SECRET = "integration-soap"  # noqa: S105  # name of a Secret
SFTP_KEYS = ("client-private-key", "host-private-key")
SOAP_PASSWORDS = ("sender-keystore-password", "truststore-password")
SOAP_STORES = ("sender.p12", "untrusted.p12", "truststore.p12")
PASSWORD_FORMAT = "alnum:24"  # noqa: S105  # format of a password
APPLY = ("apply", "--server-side", "--field-manager=platform-integration-secrets", "--force-conflicts")

logger = logging.getLogger(__name__)


def _client_value(accounts: str, name: str) -> bytes:
    value = env_value(accounts, name)
    if not value:
        msg = f"the accounts file has no value for {name}"
        raise ValueError(msg)
    return value.encode()


def uc3_data(existing: Mapping[str, bytes], accounts: str, project_id: str) -> dict[str, bytes]:
    """Return the data of the Secret of UC3.

    Args:
        existing: The data of the live Secret, or an empty mapping.
        accounts: The text of the accounts file with the UC3 client.
        project_id: The ID of the Zitadel project.

    Returns:
        The client, the project ID, the private SFTP keys as base64 text and the public SFTP files.

    Raises:
        ValueError: If the accounts file lacks the UC3 client.
        RuntimeError: If ``ssh-keygen`` is missing or cannot read a key.
    """
    client = {
        "client-id": _client_value(accounts, "CLIENT_ID_UC3"),
        "client-secret": _client_value(accounts, "CLIENT_SECRET_UC3"),
        "project-id": project_id.encode(),
    }
    keys = {key: existing.get(key) or LocalSecret(UC3_SECRET, key, "ssh-ed25519").make().encode() for key in SFTP_KEYS}
    public = sftp_public_keys(keys["host-private-key"].decode(), keys["client-private-key"].decode())
    return {
        **client,
        **keys,
        "known_hosts": public.known_hosts.encode(),
        "authorized_keys": public.authorized_keys.encode(),
    }


def soap_data(existing: Mapping[str, bytes]) -> dict[str, bytes]:
    """Return the data of the Secret of the SOAP integration.

    Args:
        existing: The data of the live Secret, or an empty mapping.

    Returns:
        The live passwords and keystores, or new ones when the Secret holds none of them.

    Raises:
        ValueError: If the Secret holds only a part of the keys.
        RuntimeError: If ``openssl`` is missing, too old or fails.
    """
    names = (*SOAP_PASSWORDS, *SOAP_STORES)
    missing = [name for name in names if not existing.get(name)]
    if not missing:
        return {name: existing[name] for name in names}
    if len(missing) < len(names):
        msg = f"Secret {SOAP_SECRET} is incomplete, it lacks {', '.join(missing)}"
        raise ValueError(msg)
    sender, trust = (LocalSecret(SOAP_SECRET, key, PASSWORD_FORMAT).make() for key in SOAP_PASSWORDS)
    stores = soap_keystores(sender, trust)
    return {
        "sender-keystore-password": sender.encode(),
        "truststore-password": trust.encode(),
        "sender.p12": base64.b64decode(stores.sender_p12),
        "untrusted.p12": base64.b64decode(stores.untrusted_p12),
        "truststore.p12": base64.b64decode(stores.truststore_p12),
    }


def secret_manifest(name: str, data: Mapping[str, bytes]) -> dict[str, object]:
    """Return the manifest of an Opaque Secret in the integration namespace."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": NAMESPACE},
        "type": "Opaque",
        "data": {key: base64.b64encode(value).decode() for key, value in data.items()},
    }


def _kubectl(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        msg = "kubectl not found"
        raise RuntimeError(msg)
    return subprocess.run([kubectl, *args], input=stdin, capture_output=True, text=True, check=False)  # noqa: S603


def _get(kind: str, name: str, namespace: str) -> dict[str, str] | None:
    """Return the data of an object, or ``None`` when it does not exist.

    Raises:
        RuntimeError: If ``kubectl`` fails for another reason.
    """
    result = _kubectl("get", kind, name, "--namespace", namespace, "--output", "json")
    if result.returncode != 0:
        if "(NotFound)" in result.stderr:
            return None
        msg = f"cannot read {kind} {name}: {result.stderr.strip()}"
        raise RuntimeError(msg)
    return json.loads(result.stdout).get("data") or {}


def _live_data(name: str) -> dict[str, bytes]:
    data = _get("secret", name, NAMESPACE) or {}
    return {key: base64.b64decode(value) for key, value in data.items()}


def _project_id() -> str:
    data = _get("configmap", PROJECT_CONFIGMAP, PLATFORM_NAMESPACE) or {}
    if not data.get("project-id"):
        msg = f"ConfigMap {PROJECT_CONFIGMAP} in namespace {PLATFORM_NAMESPACE} has no project-id"
        raise RuntimeError(msg)
    return data["project-id"]


def _apply(name: str, data: Mapping[str, bytes]) -> None:
    """Apply a Secret with its manifest on stdin.

    Raises:
        RuntimeError: If ``kubectl`` fails. The message holds no value of the Secret.
    """
    manifest = secret_manifest(name, data)
    result = _kubectl(*APPLY, "--filename", "-", stdin=json.dumps(manifest))
    if result.returncode != 0:
        error = result.stderr.strip()
        encoded = (base64.b64encode(value).decode() for value in data.values())
        for secret in (*encoded, *(value.decode(errors="ignore") for value in data.values())):
            if secret:
                error = error.replace(secret, "***")
        msg = f"cannot apply Secret {name}: {error}"
        raise RuntimeError(msg)


def check(accounts_file: Path) -> None:
    """Make the data of both Secrets without a cluster, and drop it.

    Args:
        accounts_file: The accounts file with the UC3 client.

    Raises:
        SystemExit: If the file or a key in it is missing, or if a tool is missing or too old. No value is in the message.
    """
    try:
        uc3_data({}, accounts_file.read_text(), project_id="")
        soap_data({})
    except (OSError, ValueError, RuntimeError) as err:
        raise SystemExit(str(err)) from err


def main(argv: list[str]) -> None:
    """Make both Secrets, after every value is read or made.

    Args:
        argv: The path of the accounts file with the UC3 client, after ``--check`` for only the check.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    check_only = argv[:1] == ["--check"]
    paths = argv[1:] if check_only else argv
    if len(paths) != 1:
        msg = "usage: cluster_integration_secrets.py [--check] <accounts_file>"
        raise SystemExit(msg)
    accounts_file = Path(paths[0]).expanduser()
    if check_only:
        check(accounts_file)
        return
    accounts = accounts_file.read_text()
    secrets = {
        UC3_SECRET: uc3_data(_live_data(UC3_SECRET), accounts, _project_id()),
        SOAP_SECRET: soap_data(_live_data(SOAP_SECRET)),
    }
    for name, data in secrets.items():
        _apply(name, data)
        logger.info("Secret %s: applied with keys %s", name, ", ".join(data))


if __name__ == "__main__":
    main(sys.argv[1:])
