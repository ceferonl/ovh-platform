# SPDX-License-Identifier: MPL-2.0
"""The access check against a throwaway Kafka broker with an mTLS and a SASL listener."""

import ipaddress
import logging
import secrets
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml
from confluent_kafka import KafkaException
from confluent_kafka.admin import (
    AclBinding,
    AclBindingFilter,
    AclOperation,
    AclPermissionType,
    AdminClient,
    NewTopic,
    ResourcePatternType,
    ResourceType,
)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from tests.conftest import _free_port, docker
from tests.deploy.test_pinning import ComposeLoader

if TYPE_CHECKING:
    from confluent_kafka import KafkaError

from srdp.events import access_check
from srdp.events.access_check import check_subscriber_cannot_publish, forged_client_certificate
from srdp.events.model import TOPIC, GoldEventSettings, kafka_client_config

pytestmark = pytest.mark.xdist_group("kafka-broker")

ROOT = Path(__file__).parents[2]
COMPOSE_FILE = ROOT / "deploy/docker/docker-compose.integration.yml"
USERS_FILE = ROOT / "deploy/kubernetes/kafka-profile/base/users.yaml"
PRINCIPAL = "User:subscriber"
START_SECONDS = 60
ADMIN_SECONDS = 15
JAAS = 'org.apache.kafka.common.security.plain.PlainLoginModule required user_subscriber="{password}";'


@dataclass(frozen=True)
class Issuer:
    """A throwaway certificate authority."""

    name: x509.Name
    key: ec.EllipticCurvePrivateKey


@dataclass(frozen=True)
class MtlsKafka:
    """A running broker: its two addresses, the client files in ``tls`` and the SASL password."""

    address: str
    sasl_address: str
    tls: Path
    password: str

    def ssl_env(self, user: str) -> dict[str, str]:
        """Return the ``GOLD_EVENTS_*`` variables of one mTLS user."""
        return {
            "GOLD_EVENTS_BOOTSTRAP_SERVERS": self.address,
            "GOLD_EVENTS_SECURITY_PROTOCOL": "SSL",
            "GOLD_EVENTS_SSL_CA_LOCATION": str(self.tls / "ca.pem"),
            "GOLD_EVENTS_SSL_CERTIFICATE_LOCATION": str(self.tls / f"{user}.pem"),
            "GOLD_EVENTS_SSL_KEY_LOCATION": str(self.tls / f"{user}.key"),
        }

    def settings(self, user: str) -> GoldEventSettings:
        """Return the mTLS settings of one user."""
        return GoldEventSettings(
            bootstrap_servers=self.address,
            security_protocol="SSL",
            ssl_ca_location=self.tls / "ca.pem",
            ssl_certificate_location=self.tls / f"{user}.pem",
            ssl_key_location=self.tls / f"{user}.key",
        )

    def admin(self) -> AdminClient:
        """Return an admin client that signs in as the super user."""
        # The stub types the config values as a union, and `dict` is invariant.
        return AdminClient(kafka_client_config(self.settings("admin"), "test-admin"))  # ty: ignore[invalid-argument-type]


def _certificate(builder: x509.CertificateBuilder, issuer: Issuer) -> bytes:
    now = datetime.now(UTC)
    signed = (
        builder.issuer_name(issuer.name)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .sign(issuer.key, hashes.SHA256())
    )
    return signed.public_bytes(serialization.Encoding.PEM)


def _key_pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _write_tls_files(tls: Path) -> None:
    """Write the CA, the broker PEM and the certificates of ``admin`` and ``subscriber``."""
    issuer = Issuer(_name("test-ca"), ec.generate_private_key(ec.SECP256R1()))
    authority = (
        x509.CertificateBuilder()
        .subject_name(issuer.name)
        .public_key(issuer.key.public_key())
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    )
    (tls / "ca.pem").write_bytes(_certificate(authority, issuer))

    broker_key = ec.generate_private_key(ec.SECP256R1())
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    broker = (
        x509.CertificateBuilder()
        .subject_name(_name("broker"))
        .public_key(broker_key.public_key())
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
    )
    (tls / "broker.pem").write_bytes(_key_pem(broker_key) + _certificate(broker, issuer))

    for user in ("admin", "subscriber"):
        key = ec.generate_private_key(ec.SECP256R1())
        client = x509.CertificateBuilder().subject_name(_name(user)).public_key(key.public_key())
        (tls / f"{user}.pem").write_bytes(_certificate(client, issuer))
        (tls / f"{user}.key").write_bytes(_key_pem(key))


def _broker_env(kafka: MtlsKafka) -> dict[str, str]:
    return {
        "KAFKA_PROCESS_ROLES": "broker,controller",
        "KAFKA_NODE_ID": "1",
        "KAFKA_LISTENERS": (
            "CLIENTS://0.0.0.0:9092,INTERNAL://127.0.0.1:9094,CONTROLLER://127.0.0.1:9093,PASSWORDS://0.0.0.0:9095"
        ),
        "KAFKA_ADVERTISED_LISTENERS": (
            f"CLIENTS://{kafka.address},INTERNAL://127.0.0.1:9094,PASSWORDS://{kafka.sasl_address}"
        ),
        "KAFKA_LISTENER_SECURITY_PROTOCOL_MAP": (
            "CLIENTS:SSL,INTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT,PASSWORDS:SASL_PLAINTEXT"
        ),
        "KAFKA_CONTROLLER_LISTENER_NAMES": "CONTROLLER",
        "KAFKA_INTER_BROKER_LISTENER_NAME": "INTERNAL",
        "KAFKA_CONTROLLER_QUORUM_VOTERS": "1@127.0.0.1:9093",
        "KAFKA_SSL_CLIENT_AUTH": "required",
        "KAFKA_SSL_KEYSTORE_TYPE": "PEM",
        "KAFKA_SSL_KEYSTORE_LOCATION": "/tmp/tls/broker.pem",  # noqa: S108
        "KAFKA_SSL_TRUSTSTORE_TYPE": "PEM",
        "KAFKA_SSL_TRUSTSTORE_LOCATION": "/tmp/tls/ca.pem",  # noqa: S108
        "KAFKA_SSL_PRINCIPAL_MAPPING_RULES": "RULE:^CN=([^,]+).*$/$1/",
        "KAFKA_SASL_ENABLED_MECHANISMS": "PLAIN",
        "KAFKA_LISTENER_NAME_PASSWORDS_PLAIN_SASL_JAAS_CONFIG": JAAS.format(password=kafka.password),
        "KAFKA_AUTHORIZER_CLASS_NAME": "org.apache.kafka.metadata.authorizer.StandardAuthorizer",
        "KAFKA_SUPER_USERS": "User:admin;User:ANONYMOUS",
        "KAFKA_AUTO_CREATE_TOPICS_ENABLE": "false",
        "KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR": "1",
        "KAFKA_HEAP_OPTS": "-Xmx256m -Xms256m",
    }


def _subscriber_bindings() -> list[AclBinding]:
    """Read the ACLs of ``subscriber`` from the Kafka profile."""
    users = yaml.safe_load_all(USERS_FILE.read_text())
    subscriber = next(user for user in users if user["metadata"]["name"] == "subscriber")
    return [
        AclBinding(
            ResourceType[acl["resource"]["type"].upper()],
            acl["resource"]["name"],
            ResourcePatternType[acl["resource"]["patternType"].upper()],
            PRINCIPAL,
            "*",
            AclOperation[operation.upper()],
            AclPermissionType.ALLOW,
        )
        for acl in subscriber["spec"]["authorization"]["acls"]
        for operation in acl["operations"]
    ]


def _wait_for_broker(admin: AdminClient, name: str) -> None:
    deadline = time.monotonic() + START_SECONDS
    while True:
        try:
            admin.list_topics(timeout=2)
        except KafkaException:
            if time.monotonic() > deadline:
                log = docker("logs", "--tail", "100", name)
                pytest.fail(f"Kafka did not answer within {START_SECONDS} s:\n{log.stdout.decode()}")
            time.sleep(0.5)
        else:
            return


@pytest.fixture(scope="module")
def mtls_kafka(tmp_path_factory) -> Iterator[MtlsKafka]:
    """Start a broker with the topic and the ACLs of ``subscriber``, and remove it afterwards."""
    tls = tmp_path_factory.mktemp("tls")
    _write_tls_files(tls)
    for path in tls.iterdir():
        path.chmod(0o644)
    tls.chmod(0o755)
    port, sasl_port = _free_port(), _free_port()
    kafka = MtlsKafka(f"127.0.0.1:{port}", f"127.0.0.1:{sasl_port}", tls, secrets.token_hex(16))
    image = yaml.load(COMPOSE_FILE.read_text(), Loader=ComposeLoader)["services"]["kafka"]["image"]  # noqa: S506
    name = f"srdp-test-kafka-{uuid.uuid4().hex[:8]}"
    env = [argument for key, value in _broker_env(kafka).items() for argument in ("-e", f"{key}={value}")]
    created = docker(
        "create", "--name", name, "-p", f"127.0.0.1:{port}:9092", "-p", f"127.0.0.1:{sasl_port}:9095", *env, image
    )
    if created.returncode != 0:
        pytest.skip(f"cannot create Kafka in Docker: {created.stderr.decode().strip()}")
    try:
        for command in (("cp", str(tls), f"{name}:/tmp/tls"), ("start", name)):
            done = docker(*command)
            assert done.returncode == 0, done.stderr.decode()
        admin = kafka.admin()
        _wait_for_broker(admin, name)
        for future in admin.create_topics([NewTopic(TOPIC, num_partitions=1, replication_factor=1)]).values():
            future.result(ADMIN_SECONDS)
        for future in admin.create_acls(_subscriber_bindings()).values():
            future.result(ADMIN_SECONDS)
        yield kafka
    finally:
        docker("rm", "-f", "-v", name)


def _run_main(monkeypatch, caplog, env: dict[str, str]) -> list[str]:
    """Run the access check with the variables in ``env``, and return its result lines."""
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    caplog.set_level(logging.INFO, logger=access_check.__name__)
    access_check.main()
    return [message for message in caplog.messages if message.startswith(("PASS ", "FAIL "))]


def test_access_check_passes_on_mtls(mtls_kafka, monkeypatch, caplog):
    """The three checks pass when ``subscriber`` signs in with its certificate."""
    assert _run_main(monkeypatch, caplog, mtls_kafka.ssl_env("subscriber")) == [
        "PASS subscriber_cannot_publish",
        "PASS foreign_group_is_denied",
        "PASS foreign_certificate_is_denied",
    ]


def test_access_check_passes_on_sasl(mtls_kafka, monkeypatch, caplog):
    """The three checks pass when ``subscriber`` signs in with its password."""
    env = {
        "GOLD_EVENTS_BOOTSTRAP_SERVERS": mtls_kafka.sasl_address,
        "GOLD_EVENTS_SECURITY_PROTOCOL": "SASL_PLAINTEXT",
        "GOLD_EVENTS_USERNAME": "subscriber",
        "GOLD_EVENTS_PASSWORD": mtls_kafka.password,
    }
    assert _run_main(monkeypatch, caplog, env) == [
        "PASS subscriber_cannot_publish",
        "PASS foreign_group_is_denied",
        "PASS bad_password_is_denied",
    ]


def test_broker_refuses_the_forged_certificate(mtls_kafka):
    """The broker answers the forged certificate with the alert ``certificate unknown``."""
    settings = mtls_kafka.settings("subscriber")
    certificate_pem, key_pem = forged_client_certificate((mtls_kafka.tls / "subscriber.pem").read_bytes())
    config = kafka_client_config(settings, "test-forged")
    del config["ssl.certificate.location"], config["ssl.key.location"]
    errors: list[KafkaError] = []
    # The stub leaves callables such as `error_cb` out of the config type.
    admin = AdminClient(
        {  # ty: ignore[invalid-argument-type]
            **config,
            "ssl.certificate.pem": certificate_pem,
            "ssl.key.pem": key_pem,
            "error_cb": errors.append,
        }
    )
    with pytest.raises(KafkaException):
        admin.list_topics(timeout=ADMIN_SECONDS)
    admin.poll(0)
    assert "certificate unknown" in " ".join(error.str() for error in errors)


def test_wider_acl_makes_the_check_fail(mtls_kafka):
    """``subscriber`` with ``Write`` on the topic publishes, and the check reports that."""
    admin = mtls_kafka.admin()
    write = (ResourceType.TOPIC, TOPIC, ResourcePatternType.LITERAL, PRINCIPAL, "*")
    allow = (AclOperation.WRITE, AclPermissionType.ALLOW)
    try:
        for future in admin.create_acls([AclBinding(*write, *allow)]).values():
            future.result(ADMIN_SECONDS)
        assert check_subscriber_cannot_publish(mtls_kafka.settings("subscriber")) == "the message was published"
    finally:
        for future in admin.delete_acls([AclBindingFilter(*write, *allow)]).values():
            future.result(ADMIN_SECONDS)
