# SPDX-License-Identifier: MPL-2.0
import importlib
from collections.abc import Callable
from pathlib import Path

import pytest

from etl.cdc import cdc_settings
from etl.uc3 import uc3_event_settings
from srdp.events.model import GoldEventSettings
from srdp.kafka_auth import KafkaClientSettings, kafka_auth_config

SERVERS = "kafka.invalid:9093"
SSL_FIELDS = ("ssl_ca_location", "ssl_certificate_location", "ssl_key_location")


@pytest.fixture
def pem_paths(tmp_path: Path) -> dict[str, Path]:
    """Three synthetic PEM files; the settings only check that they exist."""
    paths = {field: tmp_path / f"{field}.pem" for field in SSL_FIELDS}
    for path in paths.values():
        path.write_text("synthetic")
    return paths


@pytest.mark.parametrize(
    ("read_settings", "prefix"),
    [(GoldEventSettings, "GOLD_EVENTS_"), (cdc_settings, "HR_CDC_"), (uc3_event_settings, "UC3_EVENTS_")],
)
def test_settings_keep_their_prefix(
    read_settings: Callable[[], KafkaClientSettings],
    prefix: str,
    pem_paths: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each Kafka client reads SECURITY_PROTOCOL and the SSL paths under its own prefix."""
    monkeypatch.setenv(f"{prefix}BOOTSTRAP_SERVERS", SERVERS)
    monkeypatch.setenv(f"{prefix}SECURITY_PROTOCOL", "SSL")
    for field, path in pem_paths.items():
        monkeypatch.setenv(f"{prefix}{field.upper()}", str(path))
    assert kafka_auth_config(read_settings())["ssl.key.location"] == str(pem_paths["ssl_key_location"])


def test_ssl_without_bootstrap_stays_pad_a(minimal_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """HR_CDC_SECURITY_PROTOCOL=SSL without HR_CDC_BOOTSTRAP_SERVERS builds pad A, with no CDC asset."""
    monkeypatch.delenv("HR_CDC_BOOTSTRAP_SERVERS", raising=False)
    monkeypatch.setenv("HR_CDC_SECURITY_PROTOCOL", "SSL")

    defs = importlib.reload(importlib.import_module("etl.definitions")).defs

    names = {key.path[-1] for key in defs.resolve_asset_graph().get_all_asset_keys()}
    assert "hr_employee" in names
    assert not {name for name in names if name.startswith("hr_cdc_")}
