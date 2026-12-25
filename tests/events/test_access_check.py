# SPDX-License-Identifier: MPL-2.0
import logging
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import confluent_kafka as ck
import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pydantic import ValidationError

from srdp.events import access_check
from srdp.events.access_check import (
    AccessCheckSettings,
    check_bad_password_is_denied,
    check_foreign_certificate_is_denied,
    check_subscriber_cannot_publish,
    forged_client_certificate,
    select_checks,
)
from srdp.events.model import GoldEventSettings

pytestmark = pytest.mark.usefixtures("gold_events_env")


class AcceptingProducer:
    """A producer whose broker accepts every message."""

    def __init__(self, config: dict[str, object], **kwargs: object) -> None:
        """Store the config; the logger argument is ignored."""
        del kwargs
        self.config = config
        self.callbacks: list[object] = []

    def produce(self, topic: str, **kwargs: object) -> None:
        """Keep the delivery callback."""
        del topic
        self.callbacks.append(kwargs["on_delivery"])

    def flush(self, timeout: float) -> int:
        """Report a successful delivery of every message."""
        del timeout
        for callback in self.callbacks:
            callback(None, None)  # ty: ignore[call-non-callable]
        return 0


def test_subscriber_check_flags_success(monkeypatch):
    """A producer without an error makes the check return a line."""
    monkeypatch.setattr(ck, "Producer", AcceptingProducer)
    line = check_subscriber_cannot_publish(GoldEventSettings())
    assert line is not None
    assert "published" in line


class DenyingProducer(AcceptingProducer):
    """A producer whose broker refuses the topic in the delivery report."""

    def flush(self, timeout: float) -> int:
        """Report a topic authorization failure for every message."""
        del timeout
        error = ck.KafkaError(ck.KafkaError.TOPIC_AUTHORIZATION_FAILED)
        for callback in self.callbacks:
            callback(error, None)  # ty: ignore[call-non-callable]
        return 0


class FatalProducer(AcceptingProducer):
    """A producer whose flush raises a fatal cluster authorization error."""

    def flush(self, timeout: float) -> int:
        """Raise the fatal error."""
        del timeout
        raise ck.KafkaException(ck.KafkaError(ck.KafkaError.CLUSTER_AUTHORIZATION_FAILED))


def test_subscriber_check_passes_on_topic_denied(monkeypatch):
    """A topic authorization failure in the delivery report gives None."""
    monkeypatch.setattr(ck, "Producer", DenyingProducer)
    assert check_subscriber_cannot_publish(GoldEventSettings()) is None


def test_subscriber_check_survives_fatal_error(monkeypatch):
    """A fatal cluster authorization error from flush gives None, not a crash."""
    monkeypatch.setattr(ck, "Producer", FatalProducer)
    assert check_subscriber_cannot_publish(GoldEventSettings()) is None


def test_subscriber_producer_not_idempotent(monkeypatch):
    """The check producer does not ask for idempotence."""
    seen: list[dict[str, object]] = []

    class Spy(DenyingProducer):
        def __init__(self, config: dict[str, object], **kwargs: object) -> None:
            super().__init__(config, **kwargs)
            seen.append(config)

    monkeypatch.setattr(ck, "Producer", Spy)
    check_subscriber_cannot_publish(GoldEventSettings())
    assert "enable.idempotence" not in seen[0]


def test_bad_password_client_is_quiet(monkeypatch):
    """The admin client gets the module logger and log level 0."""
    seen: dict[str, object] = {}

    class FakeAdmin:
        def __init__(self, config: dict[str, object], **kwargs: object) -> None:
            seen["config"] = config
            seen["kwargs"] = kwargs

        def list_topics(self, timeout: float) -> None:
            del timeout
            raise ck.KafkaException(ck.KafkaError(ck.KafkaError._AUTHENTICATION))

        def poll(self, timeout: float) -> int:
            del timeout
            return 0

    monkeypatch.setattr(access_check, "AdminClient", FakeAdmin)
    assert check_bad_password_is_denied(GoldEventSettings()) is None
    assert seen["config"]["log_level"] == "0"  # ty: ignore[invalid-argument-type]
    assert seen["kwargs"] == {"logger": access_check.logger}


def test_access_check_fails_on_unexpected_success(monkeypatch, caplog):
    """Two passing checks and one failing check give two PASS lines, one FAIL line and exit 1."""
    monkeypatch.setattr(access_check, "check_subscriber_cannot_publish", lambda _settings: None)
    monkeypatch.setattr(access_check, "check_foreign_group_is_denied", lambda _settings: "group read a message")
    monkeypatch.setattr(access_check, "check_bad_password_is_denied", lambda _settings: None)
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as caught:
        access_check.main()
    assert caught.value.code == 1
    assert [record.getMessage() for record in caplog.records] == [
        "PASS subscriber_cannot_publish",
        "FAIL foreign_group_is_denied: group read a message",
        "PASS bad_password_is_denied",
    ]


@pytest.mark.parametrize(
    ("protocol", "third"),
    [("SASL_PLAINTEXT", "bad_password_is_denied"), ("SSL", "foreign_certificate_is_denied")],
)
def test_foreign_group_fails_per_protocol(monkeypatch, caplog, protocol, third):
    """Without the skip setting a foreign group that reads gives FAIL and exit 1, with SASL and with mTLS."""
    settings = AccessCheckSettings.model_construct(security_protocol=protocol)
    monkeypatch.setattr(access_check, "AccessCheckSettings", lambda: settings)
    monkeypatch.setattr(access_check, "check_subscriber_cannot_publish", lambda _settings: None)
    monkeypatch.setattr(access_check, "check_foreign_group_is_denied", lambda _settings: "the group read a message")
    monkeypatch.setattr(access_check, f"check_{third}", lambda _settings: None)
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as caught:
        access_check.main()
    assert caught.value.code == 1
    assert "FAIL foreign_group_is_denied: the group read a message" in caplog.messages


def test_skip_setting_is_off_by_default():
    """Without the variable the group check is not skipped."""
    assert AccessCheckSettings().skip_foreign_group_check is False


def test_empty_skip_setting_is_rejected(monkeypatch):
    """An empty variable is an error and does not fall back to the default."""
    monkeypatch.setenv("GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK", "")
    with pytest.raises(ValidationError, match="skip_foreign_group_check"):
        AccessCheckSettings()


@pytest.mark.parametrize(("publish_problem", "exits"), [(None, False), ("published", True)])
def test_skip_covers_only_the_group_check(monkeypatch, caplog, publish_problem, exits):
    """The setting replaces the group check by one SKIP line, and another failing check still gives exit 1."""
    monkeypatch.setenv("GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK", "true")

    def must_not_run(_settings):
        pytest.fail("the group check ran")

    monkeypatch.setattr(access_check, "check_subscriber_cannot_publish", lambda _settings: publish_problem)
    monkeypatch.setattr(access_check, "check_foreign_group_is_denied", must_not_run)
    monkeypatch.setattr(access_check, "check_bad_password_is_denied", lambda _settings: None)
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) if exits else nullcontext():
        access_check.main()
    assert caplog.messages == [
        "FAIL subscriber_cannot_publish: published" if exits else "PASS subscriber_cannot_publish",
        (
            "SKIP foreign_group_is_denied: GOLD_EVENTS_SKIP_FOREIGN_GROUP_CHECK is on, "
            "so Kafka may accept a foreign consumer group"
        ),
        "PASS bad_password_is_denied",
    ]


def test_access_check_does_not_import_dagster():
    """Importing srdp.events.access_check leaves dagster out of sys.modules."""
    result = subprocess.run(
        [sys.executable, "-c", "import srdp.events.access_check, sys; assert 'dagster' not in sys.modules"],
        check=False,
    )
    assert result.returncode == 0


def certificate(
    name: str, key: ec.EllipticCurvePrivateKey, issuer: str, issuer_key: ec.EllipticCurvePrivateKey
) -> bytes:
    """Return a PEM certificate of ``name``, signed by ``issuer_key``."""
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
    )
    return builder.sign(issuer_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


def ssl_settings(tmp_path: Path) -> GoldEventSettings:
    """Write a CA, a ``subscriber`` certificate and its key, and return mTLS settings that use them."""
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    files = {
        "ca.crt": certificate("ca", ca_key, "ca", ca_key),
        "user.crt": certificate("subscriber", key, "ca", ca_key),
        "user.key": key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
    }
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    return GoldEventSettings(
        security_protocol="SSL",
        ssl_ca_location=tmp_path / "ca.crt",
        ssl_certificate_location=tmp_path / "user.crt",
        ssl_key_location=tmp_path / "user.key",
    )


def fake_admin(
    monkeypatch: pytest.MonkeyPatch, *, own: str | None = None, forged: str | None = None
) -> list[dict[str, object]]:
    """Fake the admin client and return the configs of the clients that were made.

    ``own`` and ``forged`` are the text of the transport error of that login; ``None`` lets the login succeed.
    """
    configs: list[dict[str, object]] = []

    class FakeAdmin:
        def __init__(self, config: dict[str, object], **kwargs: object) -> None:
            del kwargs
            self.config = config
            configs.append(config)

        def list_topics(self, timeout: float) -> None:
            del timeout
            text = forged if "ssl.certificate.pem" in self.config else own
            if text is None:
                return
            error = ck.KafkaError(ck.KafkaError._TRANSPORT, text)
            if "error_cb" in self.config:
                self.config["error_cb"](error)  # ty: ignore[call-non-callable]
            raise ck.KafkaException(ck.KafkaError(ck.KafkaError._TRANSPORT))

        def poll(self, timeout: float) -> int:
            del timeout
            return 0

    monkeypatch.setattr(access_check, "AdminClient", FakeAdmin)
    return configs


def test_forged_certificate_copies_the_names(tmp_path):
    """The forged certificate has the names of the own one, another key and no signature of the CA."""
    settings = ssl_settings(tmp_path)
    own_pem = (tmp_path / "user.crt").read_bytes()
    certificate_pem, key_pem = forged_client_certificate(own_pem)
    own = x509.load_pem_x509_certificate(own_pem)
    forged = x509.load_pem_x509_certificate(certificate_pem.encode())
    key = serialization.load_pem_private_key(key_pem.encode(), password=None)
    assert settings.ssl_ca_location is not None
    ca = x509.load_pem_x509_certificate(settings.ssl_ca_location.read_bytes())
    assert (forged.subject, forged.issuer) == (own.subject, own.issuer)
    assert forged.public_key() != own.public_key()
    assert forged.public_key() == key.public_key()
    with pytest.raises(InvalidSignature):
        forged.verify_directly_issued_by(ca)


def test_foreign_certificate_denied(tmp_path, monkeypatch):
    """A refused forged certificate after a working own login gives None."""
    fake_admin(monkeypatch, forged="SSL handshake failed: ssl/tls alert certificate unknown")
    assert check_foreign_certificate_is_denied(ssl_settings(tmp_path)) is None


def test_foreign_certificate_accepted_fails(tmp_path, monkeypatch):
    """A broker that accepts the forged certificate gives a line."""
    fake_admin(monkeypatch)
    line = check_foreign_certificate_is_denied(ssl_settings(tmp_path))
    assert line is not None
    assert "the foreign certificate was accepted" in line


def test_foreign_certificate_needs_a_working_login(tmp_path, monkeypatch):
    """A failing own login gives a line, and no forged client is made."""
    configs = fake_admin(monkeypatch, own="Connect to ipv4 failed", forged="Connect to ipv4 failed")
    line = check_foreign_certificate_is_denied(ssl_settings(tmp_path))
    assert line is not None
    assert "own certificate" in line
    assert len(configs) == 1


def test_bare_transport_error_is_no_denial(tmp_path, monkeypatch):
    """A transport error without a TLS alert after a working own login gives a line."""
    fake_admin(monkeypatch, forged="Disconnected")
    line = check_foreign_certificate_is_denied(ssl_settings(tmp_path))
    assert line is not None
    assert "did not refuse the certificate" in line
    assert "Disconnected" in line


@pytest.mark.parametrize("alert", ["unknown ca", "bad certificate", "decrypt error", "Certificate Unknown"])
def test_certificate_alerts_are_a_denial(tmp_path, monkeypatch, alert):
    """Each certificate alert of the broker gives None, in any letter case."""
    fake_admin(monkeypatch, forged=f"SSL handshake failed: tlsv1 alert {alert}")
    assert check_foreign_certificate_is_denied(ssl_settings(tmp_path)) is None


@pytest.mark.parametrize("alert", ["certificate required", "Certificate Required"])
def test_missing_certificate_is_no_denial(tmp_path, monkeypatch, alert):
    """A broker that got no client certificate does not count as a refusal, in any letter case."""
    fake_admin(monkeypatch, forged=f"SSL handshake failed: tlsv13 alert {alert}")
    line = check_foreign_certificate_is_denied(ssl_settings(tmp_path))
    assert line is not None
    assert "did not send the certificate" in line


def test_foreign_config_has_no_own_key(tmp_path, monkeypatch):
    """The forged client gets its certificate and key from memory, and is quiet."""
    configs = fake_admin(monkeypatch)
    check_foreign_certificate_is_denied(ssl_settings(tmp_path))
    foreign = configs[1]
    assert "ssl.certificate.location" not in foreign
    assert "ssl.key.location" not in foreign
    assert {"ssl.certificate.pem", "ssl.key.pem"} <= foreign.keys()
    assert foreign["log_level"] == "0"


@pytest.mark.parametrize(
    ("protocol", "third"),
    [("SASL_PLAINTEXT", "bad_password_is_denied"), ("SSL", "foreign_certificate_is_denied")],
)
def test_select_checks_per_protocol(protocol, third):
    """Each protocol has its own third check."""
    checks = select_checks(GoldEventSettings.model_construct(security_protocol=protocol))
    assert [name for name, _check in checks] == ["subscriber_cannot_publish", "foreign_group_is_denied", third]
    assert [check for _name, check in checks] == [getattr(access_check, f"check_{name}") for name, _check in checks]


def test_select_checks_rejects_unknown_protocol():
    """An unknown protocol raises an error that names it."""
    with pytest.raises(ValueError, match="SASL_SSL"):
        select_checks(GoldEventSettings.model_construct(security_protocol="SASL_SSL"))


def test_unknown_protocol_from_env_stops(monkeypatch):
    """An unknown protocol in the environment stops main before any check."""
    monkeypatch.setenv("GOLD_EVENTS_SECURITY_PROTOCOL", "SASL_SSL")
    with pytest.raises(ValidationError, match="security_protocol"):
        access_check.main()
