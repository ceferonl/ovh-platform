"""Tests for the public SFTP keys and the SOAP keystores of the integration layer."""

import base64
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from srdp.setup import integration_keys
from srdp.setup.integration_keys import SoapKeystores, sftp_public_keys, soap_keystores

SENDER_PASSWORD = "synthetic-sender-4k7p"  # noqa: S105  # test value
TRUST_PASSWORD = "synthetic-trust-8w2n"  # noqa: S105  # test value
JDK_TRUST_OID = "2.16.840.1.113894.746875.1.1"
JDK_TRUST_NAMES = (JDK_TRUST_OID, "Trusted key usage (Oracle)")


def _tool(name: str, *args: str, stdin: str | None = None, password: str = "") -> subprocess.CompletedProcess[str]:
    """Run a key tool from the PATH, with an optional password in STORE_PASSWORD."""
    return subprocess.run(  # noqa: S603  # fixed key tools on synthetic keys
        [shutil.which(name) or name, *args],
        input=stdin,
        env={**os.environ, "STORE_PASSWORD": password},
        capture_output=True,
        text=True,
        check=False,
    )


def _openssl_too_old() -> bool:
    if shutil.which("openssl") is None:
        return True
    found = re.match(r"OpenSSL (\d+)\.(\d+)", _tool("openssl", "version").stdout)
    return found is None or (int(found[1]), int(found[2])) < (3, 2)


needs_openssl = pytest.mark.skipif(_openssl_too_old(), reason="needs openssl 3.2 or newer")
needs_ssh_keygen = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen")


@pytest.fixture(scope="module")
def keystores() -> SoapKeystores:
    """Make one set of keystores, because each RSA key takes time."""
    return soap_keystores(SENDER_PASSWORD, TRUST_PASSWORD)


def _pkcs12(tmp_path: Path, store_b64: str, password: str, *options: str) -> subprocess.CompletedProcess[str]:
    """Read a keystore with openssl."""
    store = tmp_path / "store.p12"
    store.write_bytes(base64.b64decode(store_b64))
    args = ("pkcs12", "-in", str(store), "-passin", "env:STORE_PASSWORD", *options)
    return _tool("openssl", *args, password=password)


def _certificate(text: str) -> str:
    """Return the only PEM certificate in the text."""
    (pem,) = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", text, re.DOTALL)
    return pem


def _new_key(folder: Path, name: str) -> tuple[str, str]:
    """Return a private key in base64 and its public key without the comment."""
    path = folder / name
    _tool("ssh-keygen", "-t", "ed25519", "-N", "", "-q", "-C", "a comment", "-f", str(path))
    public = " ".join(path.with_suffix(".pub").read_text().split()[:2])
    return base64.b64encode(path.read_bytes()).decode(), public


@needs_ssh_keygen
def test_sftp_public_keys_match_private(tmp_path: Path) -> None:
    """known_hosts holds the host key and authorized_keys the client key, both without a comment."""
    host, host_public = _new_key(tmp_path, "host")
    client, client_public = _new_key(tmp_path, "client")
    keys = sftp_public_keys(host, client)
    assert keys.known_hosts == f"[uc3-sftp-receiver]:2222 {host_public}\n"
    assert keys.authorized_keys == f"{client_public}\n"


@needs_ssh_keygen
@pytest.mark.parametrize("bad", ["bm90LWEta2V5LTV0OHI=", "not-a-key-5t8r"])
def test_bad_sftp_key_names_the_key(tmp_path: Path, bad: str) -> None:
    """A client key that is no private key or no base64 fails with the name of the key, not its value."""
    host, _ = _new_key(tmp_path, "host")
    with pytest.raises(RuntimeError, match="client key") as err:
        sftp_public_keys(host, bad)
    assert "not-a-key-5t8r" not in str(err.value)
    assert bad not in str(err.value)


@needs_openssl
def test_truststore_trusts_only_sender(keystores: SoapKeystores, tmp_path: Path) -> None:
    """The truststore holds one certificate, that of the sender, with the trust attribute that Java needs."""
    trust = _pkcs12(tmp_path, keystores.truststore_p12, TRUST_PASSWORD, "-info", "-noenc")
    sender = _pkcs12(tmp_path, keystores.sender_p12, SENDER_PASSWORD, "-nokeys")
    untrusted = _pkcs12(tmp_path, keystores.untrusted_p12, SENDER_PASSWORD, "-nokeys")
    assert trust.returncode == 0, trust.stderr
    assert _certificate(trust.stdout) == _certificate(sender.stdout)
    assert _certificate(trust.stdout) != _certificate(untrusted.stdout)
    assert any(name in trust.stdout for name in JDK_TRUST_NAMES)
    assert "friendlyName: sender" in trust.stdout
    assert "PRIVATE KEY" not in trust.stdout


@needs_openssl
@pytest.mark.parametrize("alias", ["sender", "untrusted"])
def test_sender_keystore_opens_with_password(keystores: SoapKeystores, tmp_path: Path, alias: str) -> None:
    """Each keystore opens only with the sender password and holds a key and certificate on its alias."""
    store = keystores.sender_p12 if alias == "sender" else keystores.untrusted_p12
    opened = _pkcs12(tmp_path, store, SENDER_PASSWORD, "-noenc")
    assert opened.returncode == 0, opened.stderr
    # Split so that the detect-private-key hook does not read a PEM header in this file.
    assert opened.stdout.count("BEGIN " + "PRIVATE KEY") == 1
    assert opened.stdout.count(f"friendlyName: {alias}\n") == 2
    assert _pkcs12(tmp_path, store, TRUST_PASSWORD, "-noout").returncode != 0


@needs_openssl
def test_certificate_matches_compose(keystores: SoapKeystores, tmp_path: Path) -> None:
    """The certificate has the name, key size, digest and lifetime of soap-keys-init.sh, and is no CA."""
    pem = _certificate(_pkcs12(tmp_path, keystores.sender_p12, SENDER_PASSWORD, "-nokeys").stdout)
    text = _tool("openssl", "x509", "-noout", "-text", "-nameopt", "RFC2253", stdin=pem).stdout
    assert "Subject: CN=soap-stub,O=Demo Hogeschool\n" in text
    assert "Public-Key: (3072 bit)" in text
    assert "Signature Algorithm: sha256WithRSAEncryption" in text
    assert "CA:TRUE" not in text
    for days, returncode in ((729, 0), (731, 1)):
        check = _tool("openssl", "x509", "-noout", "-checkend", str(days * 24 * 3600), stdin=pem)
        assert check.returncode == returncode


def _spy_run(monkeypatch: pytest.MonkeyPatch, seen: Callable[[list[str]], None]) -> None:
    """Call ``seen`` with the arguments after each process that integration_keys runs."""
    # The cast drops the overloads of subprocess.run, which do not accept the options of a wrapper.
    real = cast("Callable[..., subprocess.CompletedProcess[str]]", subprocess.run)

    def run(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        result = real(args, **options)
        seen(args)
        return result

    monkeypatch.setattr(integration_keys.subprocess, "run", run)


@needs_openssl
def test_passwords_never_in_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """No process gets a password as an argument."""
    calls: list[list[str]] = []
    _spy_run(monkeypatch, calls.append)
    soap_keystores(SENDER_PASSWORD, TRUST_PASSWORD)
    arguments = " ".join(arg for call in calls for arg in call)
    assert "env:" in arguments
    assert SENDER_PASSWORD not in arguments
    assert TRUST_PASSWORD not in arguments


@needs_openssl
def test_key_files_are_private_and_removed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every file has mode 600 in a folder with mode 700, and all are gone after an error."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    modes: set[tuple[int, int]] = set()

    def record(args: list[str]) -> None:
        for path in tmp_path.rglob("*"):
            if path.is_file():
                modes.add((stat.S_IMODE(path.parent.stat().st_mode), stat.S_IMODE(path.stat().st_mode)))
        if "-nokeys" in args:
            msg = "stop"
            raise OSError(msg)

    _spy_run(monkeypatch, record)
    with pytest.raises(OSError, match="stop"):
        soap_keystores(SENDER_PASSWORD, TRUST_PASSWORD)
    assert modes == {(0o700, 0o600)}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("version", ["OpenSSL 3.0.13 30 Jan 2024", "LibreSSL 3.9.2"])
def test_old_openssl_stops_with_version(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, version: str) -> None:
    """An OpenSSL without -jdktrust fails with the version that was found."""
    stub = tmp_path / "openssl"
    stub.write_text(f"#!/bin/sh\necho '{version}'\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    with pytest.raises(RuntimeError, match=re.escape(version)):
        soap_keystores(SENDER_PASSWORD, TRUST_PASSWORD)


def test_keystores_hide_their_content() -> None:
    """The repr of the keystores shows no key material."""
    stores = SoapKeystores(sender_p12="c2VuZGVy", untrusted_p12="dW50cnVzdGVk", truststore_p12="dHJ1c3Q=")
    assert "c2VuZGVy" not in repr(stores)
    assert "dW50cnVzdGVk" not in repr(stores)
