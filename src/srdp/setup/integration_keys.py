"""Make the public SFTP keys and the SOAP keystores of the integration layer.

A private key touches the disk only in a temporary folder with mode 700, in files with mode 600.
A password goes to ``openssl`` through the environment and never as an argument.
"""

import base64
import binascii
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, Field

SFTP_HOST = "[uc3-sftp-receiver]:2222"
SOAP_SUBJECT = "/O=Demo Hogeschool/CN=soap-stub"
RSA_BITS = 3072
VALID_DAYS = 730
# The first OpenSSL with pkcs12 -jdktrust.
MIN_OPENSSL = (3, 2)
# Without x509_extensions, so that the certificate is no CA. The default config of OpenSSL makes one.
REQ_CONFIG = "[req]\ndistinguished_name = dn\n[dn]\n"
PRIVATE_UMASK = 0o077


class SftpPublicKeys(BaseModel):
    """The public halves of the SFTP keys, as the files of the client and the server."""

    known_hosts: str
    authorized_keys: str


class SoapKeystores(BaseModel):
    """The PKCS12 keystores of the SOAP integration, each in base64."""

    sender_p12: str = Field(repr=False)
    untrusted_p12: str = Field(repr=False)
    truststore_p12: str = Field(repr=False)


def _tool(name: str) -> str:
    """Return the path of a command.

    Raises:
        RuntimeError: If the command is not installed.
    """
    path = shutil.which(name)
    if path is None:
        msg = f"{name} not found"
        raise RuntimeError(msg)
    return path


def _run(args: list[str], purpose: str, env: Mapping[str, str] | None = None) -> str:
    """Run a command that makes only private files, and return its output.

    Args:
        args: The command with its arguments, without a secret.
        purpose: What the command does, for the error message.
        env: Extra environment variables, which can hold a password.

    Raises:
        RuntimeError: If the command fails.
    """
    result = subprocess.run(  # noqa: S603  # fixed commands from this module
        args,
        env={**os.environ, **(env or {})},
        umask=PRIVATE_UMASK,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        msg = f"cannot {purpose}: {result.stderr.strip()}"
        raise RuntimeError(msg)
    return result.stdout


def _public_key(key_b64: str, name: str) -> str:
    """Return the type and the public key of a private key in base64, without its comment."""
    try:
        private = base64.b64decode(key_b64, validate=True)
    except binascii.Error as err:
        msg = f"the {name} is not valid base64"
        raise RuntimeError(msg) from err
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "key"
        path.touch(mode=0o600)
        path.write_bytes(private)
        public = _run([_tool("ssh-keygen"), "-y", "-f", str(path)], f"read the {name}")
    return " ".join(public.split()[:2])


def sftp_public_keys(host_key_b64: str, client_key_b64: str) -> SftpPublicKeys:
    """Return the public halves of the SFTP keys.

    Args:
        host_key_b64: The private host key of the SFTP receiver, in base64.
        client_key_b64: The private key of the SFTP client, in base64.

    Raises:
        RuntimeError: If ``ssh-keygen`` is missing or cannot read a key. The message names the key.
    """
    return SftpPublicKeys(
        known_hosts=f"{SFTP_HOST} {_public_key(host_key_b64, 'host key')}\n",
        authorized_keys=f"{_public_key(client_key_b64, 'client key')}\n",
    )


def _checked_openssl() -> str:
    """Return the path of an ``openssl`` that can mark a certificate as trusted for Java.

    Raises:
        RuntimeError: If ``openssl`` is missing or too old. The message names the version.
    """
    openssl = _tool("openssl")
    version = _run([openssl, "version"], "read the OpenSSL version").strip()
    found = re.match(r"OpenSSL (\d+)\.(\d+)", version)
    if found is None or (int(found[1]), int(found[2])) < MIN_OPENSSL:
        msg = f"need OpenSSL {MIN_OPENSSL[0]}.{MIN_OPENSSL[1]} or newer, found {version}"
        raise RuntimeError(msg)
    return openssl


def _key_pair_store(openssl: str, folder: Path, alias: str, password: str) -> str:
    """Make ``<alias>.crt`` in the folder, and return a keystore in base64 with its new key pair."""
    config, key, cert, store = (folder / f"{alias}.{suffix}" for suffix in ("cnf", "key", "crt", "p12"))
    config.touch(mode=0o600)
    config.write_text(REQ_CONFIG)
    _run(
        [
            *[openssl, "req", "-x509", "-config", str(config), "-subj", SOAP_SUBJECT, "-days", str(VALID_DAYS)],
            *["-newkey", f"rsa:{RSA_BITS}", "-sha256", "-noenc", "-keyout", str(key), "-out", str(cert)],
        ],
        f"make the {alias} key pair",
    )
    _run(
        [
            *[openssl, "pkcs12", "-export", "-name", alias, "-inkey", str(key), "-in", str(cert)],
            *["-passout", "env:SOAP_SENDER_KEYSTORE_PASSWORD", "-out", str(store)],
        ],
        f"make the {alias} keystore",
        {"SOAP_SENDER_KEYSTORE_PASSWORD": password},
    )
    return base64.b64encode(store.read_bytes()).decode()


def soap_keystores(sender_password: str, trust_password: str) -> SoapKeystores:
    """Make two new key pairs and a truststore that trusts only the sender.

    Args:
        sender_password: The password of the sender keystore and of the untrusted keystore.
        trust_password: The password of the truststore.

    Raises:
        RuntimeError: If ``openssl`` is missing, older than 3.2 or fails.
    """
    openssl = _checked_openssl()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        sender = _key_pair_store(openssl, folder, "sender", sender_password)
        untrusted = _key_pair_store(openssl, folder, "untrusted", sender_password)
        truststore = folder / "truststore.p12"
        _run(
            [
                *[openssl, "pkcs12", "-export", "-nokeys", "-jdktrust", "anyExtendedKeyUsage", "-caname", "sender"],
                *["-in", str(folder / "sender.crt")],
                *["-passout", "env:SOAP_TRUSTSTORE_PASSWORD", "-out", str(truststore)],
            ],
            "make the truststore",
            {"SOAP_TRUSTSTORE_PASSWORD": trust_password},
        )
        return SoapKeystores(
            sender_p12=sender,
            untrusted_p12=untrusted,
            truststore_p12=base64.b64encode(truststore.read_bytes()).decode(),
        )
