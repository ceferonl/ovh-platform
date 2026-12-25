# SPDX-License-Identifier: MPL-2.0
"""Tests of the JWT validation: every failure denies access."""

import base64
import datetime as dt
import hashlib
import hmac
import http.server
import ipaddress
import json
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from tests.oeapi.conftest import ISSUER, KID, PROJECT, ROLE_CLAIM, FakeKeys, mint, public_jwk, settings

from srdp.oeapi.auth import OeapiProblemError, TokenValidator, jwks_client

REQUIRED_ROLE = "hr-reader"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def hand_made(header: dict[str, str], signature: bytes, key: rsa.RSAPrivateKey, public_pem: bytes | None) -> str:
    """Build a token with a chosen header and signing input."""
    payload = {"iss": ISSUER, "aud": PROJECT, "exp": int(time.time()) + 300, ROLE_CLAIM: {"hr-reader": {}}}
    signing_input = f"{b64(json.dumps(header).encode())}.{b64(json.dumps(payload).encode())}".encode()
    if public_pem is not None:
        signature = hmac.new(public_pem, signing_input, hashlib.sha256).digest()
    return f"{signing_input.decode()}.{b64(signature)}"


def status_of(validator: TokenValidator, authorization: str | None) -> OeapiProblemError:
    with pytest.raises(OeapiProblemError) as caught:
        validator.authorize(authorization)
    return caught.value


@pytest.fixture
def validator(rsa_key: rsa.RSAPrivateKey) -> TokenValidator:
    return TokenValidator(settings(), FakeKeys(rsa_key), REQUIRED_ROLE)


def test_valid_token_with_role_passes(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A signed, unexpired token with the role passes."""
    validator.authorize("Bearer " + mint(None, rsa_key))


def test_lowercase_scheme_passes(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """The Bearer scheme is matched case-insensitively."""
    validator.authorize("bearer " + mint(None, rsa_key))


def test_bare_scheme_is_401(validator: TokenValidator) -> None:
    """A Bearer header without a token gives 401."""
    assert status_of(validator, "Bearer").status == 401


def test_token_without_exp_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A correctly signed token without exp gives 401."""
    payload = {"iss": ISSUER, "aud": PROJECT, ROLE_CLAIM: {"hr-reader": {}}}
    token = jwt.encode(payload, rsa_key, algorithm="RS256", headers={"kid": KID})
    assert status_of(validator, "Bearer " + token).status == 401


@pytest.mark.parametrize("url", ["http://auth.example.test/keys", "file:///etc/keys", "keys"])
def test_non_https_jwks_url_is_rejected(url: str) -> None:
    """Settings reject a JWKS URL that is not https."""
    with pytest.raises(ValueError, match="https"):
        settings(jwks_url=url)


def test_missing_header_is_401(validator: TokenValidator) -> None:
    """No header gives 401 with a Bearer challenge."""
    err = status_of(validator, None)
    assert err.status == 401
    assert err.headers == {"WWW-Authenticate": "Bearer"}


def test_non_bearer_header_is_401(validator: TokenValidator) -> None:
    """A Basic header gives 401."""
    assert status_of(validator, "Basic abc").status == 401


def test_expired_token_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A token past its exp gives 401."""
    token = mint({"exp": int(time.time()) - 10}, rsa_key)
    assert status_of(validator, "Bearer " + token).status == 401


def test_wrong_audience_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A valid signature with another audience gives 401."""
    assert status_of(validator, "Bearer " + mint({"aud": ["other"]}, rsa_key)).status == 401


def test_wrong_issuer_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A valid signature with another issuer gives 401."""
    assert status_of(validator, "Bearer " + mint({"iss": "https://evil.test"}, rsa_key)).status == 401


def test_foreign_key_is_401(validator: TokenValidator) -> None:
    """A token signed with another key gives 401."""
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert status_of(validator, "Bearer " + mint(None, other)).status == 401


def test_hs256_with_public_key_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """HS256 signed with the public key as secret gives 401."""
    pem = rsa_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    token = hand_made({"alg": "HS256", "typ": "JWT", "kid": KID}, b"", rsa_key, pem)
    assert status_of(validator, "Bearer " + token).status == 401


def test_alg_none_is_401(validator: TokenValidator, rsa_key: rsa.RSAPrivateKey) -> None:
    """A token with alg none gives 401."""
    token = hand_made({"alg": "none", "typ": "JWT", "kid": KID}, b"", rsa_key, None)
    assert status_of(validator, "Bearer " + token).status == 401


@pytest.mark.parametrize("claims", [{ROLE_CLAIM: {"other": {}}}, {ROLE_CLAIM: None}])
def test_token_without_role_is_403(
    validator: TokenValidator, rsa_key: rsa.RSAPrivateKey, claims: dict[str, object]
) -> None:
    """A valid token without hr-reader gives 403."""
    assert status_of(validator, "Bearer " + mint(claims, rsa_key)).status == 403


def test_other_role_is_forbidden(rsa_key: rsa.RSAPrivateKey) -> None:
    """A token with only hr-reader gives 403 when the API requires edu-reader."""
    validator = TokenValidator(settings(), FakeKeys(rsa_key), required_role="edu-reader")
    token = mint({ROLE_CLAIM: {"hr-reader": {}}}, rsa_key)
    assert status_of(validator, "Bearer " + token).status == 403


def test_unknown_kid_is_401(rsa_key: rsa.RSAPrivateKey) -> None:
    """An unknown kid gives 401, not 503."""
    keys = FakeKeys(error=jwt.PyJWKClientError('Unable to find a signing key that matches: "x"'))
    err = status_of(TokenValidator(settings(), keys, REQUIRED_ROLE), "Bearer " + mint(None, rsa_key))
    assert err.status == 401


def test_unreachable_keys_is_503(rsa_key: rsa.RSAPrivateKey) -> None:
    """A connection error to the key source gives 503."""
    keys = FakeKeys(error=jwt.PyJWKClientConnectionError("down"))
    err = status_of(TokenValidator(settings(), keys, REQUIRED_ROLE), "Bearer " + mint(None, rsa_key))
    assert err.status == 503


def self_signed(tmp_path: Path, name: str) -> tuple[Path, Path]:
    """Write a self-signed certificate for 127.0.0.1 and its key."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / f"{name}.pem"
    key_path = tmp_path / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


class JwksServer:
    """HTTPS server that serves one JWKS document."""

    def __init__(self, port: int, cert: Path) -> None:
        """Store the port and the certificate of the server."""
        self.port = port
        self.cert = cert


@pytest.fixture
def jwks_server(tmp_path: Path, rsa_key: rsa.RSAPrivateKey) -> Iterator[JwksServer]:
    """Serve the public JWKS over HTTPS with a self-signed certificate."""
    body = json.dumps({"keys": [public_jwk(rsa_key)]}).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            del format, args

    cert, key = self_signed(tmp_path, "server")
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield JwksServer(server.server_address[1], cert)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_tls_failure_is_503(jwks_server: JwksServer, tmp_path: Path, rsa_key: rsa.RSAPrivateKey) -> None:
    """A server certificate outside the CA bundle gives 503."""
    other_cert, _ = self_signed(tmp_path, "other")
    cfg = settings(jwks_url=f"https://127.0.0.1:{jwks_server.port}/keys", ca_bundle=other_cert)
    err = status_of(TokenValidator(cfg, jwks_client(cfg), REQUIRED_ROLE), "Bearer " + mint(None, rsa_key))
    assert err.status == 503


def test_trusted_ca_passes(jwks_server: JwksServer, rsa_key: rsa.RSAPrivateKey) -> None:
    """A server certificate in the CA bundle gives a valid login."""
    cfg = settings(jwks_url=f"https://127.0.0.1:{jwks_server.port}/keys", ca_bundle=jwks_server.cert)
    TokenValidator(cfg, jwks_client(cfg), REQUIRED_ROLE).authorize("Bearer " + mint(None, rsa_key))


def test_closed_port_is_503(rsa_key: rsa.RSAPrivateKey) -> None:
    """A closed JWKS port gives 503."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    cfg = settings(jwks_url=f"https://127.0.0.1:{port}/keys")
    err = status_of(TokenValidator(cfg, jwks_client(cfg), REQUIRED_ROLE), "Bearer " + mint(None, rsa_key))
    assert err.status == 503
