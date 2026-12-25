"""Tests for ``python -m srdp.setup``: the order of the steps and when it stops."""

import json
import os
import urllib.error
from pathlib import Path
from typing import Any, Self

import pytest

from srdp.setup.__main__ import main

GARAGE_ENV = {
    "SETUP_GARAGE__ENABLED": "true",
    "SETUP_GARAGE__ADMIN_URL": "http://garage.test:3903",
    "SETUP_GARAGE__BUCKET": "ducklake",
    "SETUP_GARAGE__ADMIN_TOKEN": "admin-token",
    "SETUP_GARAGE__WRITER_KEY_ID": "GK" + "a" * 24,
    "SETUP_GARAGE__WRITER_SECRET": "c" * 64,
    "SETUP_GARAGE__READER_KEY_ID": "GK" + "b" * 24,
    "SETUP_GARAGE__READER_SECRET": "d" * 64,
}


class FakeCursor:
    """A cursor on an empty cluster: nothing exists yet."""

    def __init__(self, statements: list[str]) -> None:  # noqa: D107
        self.statements = statements

    def __enter__(self) -> Self:  # noqa: D105
        return self

    def __exit__(self, *_: object) -> None:  # noqa: D105
        pass

    def execute(self, query: object, _params: object = None) -> None:
        """Record the statement."""
        self.statements.append(query if isinstance(query, str) else repr(query))

    def fetchone(self) -> None:
        """Answer every existence check with 'no'."""


class FakeConnection:
    """A Postgres connection that records what setup runs on it."""

    def __init__(self, events: list[str]) -> None:  # noqa: D107
        self.events = events
        self.statements: list[str] = []
        self.autocommit = False

    def cursor(self) -> FakeCursor:
        """Return a recording cursor."""
        return FakeCursor(self.statements)

    def close(self) -> None:
        """Note that the database step is done."""
        self.events.append("postgres closed")


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run setup against a fake Postgres and a Garage that never answers, recording both."""
    recorded: list[str] = []
    monkeypatch.setenv("POSTGRES_PASSWORD", "superuser-pw")
    monkeypatch.setenv("SETUP_DATABASES", json.dumps([{"name": "ducklake"}]))

    def connect(**_: Any) -> FakeConnection:
        recorded.append("postgres connect")
        return FakeConnection(recorded)

    def urlopen(request: Any, **_: Any) -> None:
        recorded.append(f"garage {request.full_url}")
        raise urllib.error.URLError(ConnectionRefusedError("connection refused"))

    monkeypatch.setattr("psycopg2.connect", connect)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr("srdp.setup.garage.time.sleep", lambda _: None)
    return recorded


def test_bad_garage_config_stops_setup_before_postgres(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> None:
    for name, value in GARAGE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SETUP_GARAGE__WRITER_KEY_ID", "not-a-garage-key")

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 1
    assert events == []


def test_bad_s3_config_stops_setup_before_postgres(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> None:
    """A missing DuckLake S3 setting stops setup before it changes any database."""
    monkeypatch.setenv("SETUP_DATABASES", json.dumps([{"name": "ducklake", "role": "w", "reader_role": "r"}]))
    monkeypatch.setenv("SETUP_PASSWORDS", json.dumps({"w": "writer-pw", "r": "reader-pw"}))
    monkeypatch.setenv("DUCKLAKE_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("DUCKLAKE_S3_BUCKET", "lake")

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 1
    assert events == []


def test_disabled_garage_step_never_contacts_garage(events: list[str]) -> None:
    main()

    assert events == ["postgres connect", "postgres closed"]


def test_unreachable_garage_fails_after_the_databases_and_names_garage(
    monkeypatch: pytest.MonkeyPatch, events: list[str]
) -> None:
    for name, value in GARAGE_ENV.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(RuntimeError, match="Garage"):
        main()

    assert events[:2] == ["postgres connect", "postgres closed"]
    assert events[2:]
    assert all(event == "garage http://garage.test:3903/v2/GetClusterStatus" for event in events[2:])


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_unwritable_data_dir_stops_setup(monkeypatch: pytest.MonkeyPatch, events: list[str], tmp_path: Path) -> None:
    (tmp_path / "main").mkdir()
    (tmp_path / "main").chmod(0o500)
    monkeypatch.setenv("SETUP_DATA_DIR", str(tmp_path))

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 1
    assert events == []


def test_writable_data_dir_lets_setup_run(monkeypatch: pytest.MonkeyPatch, events: list[str], tmp_path: Path) -> None:
    monkeypatch.setenv("SETUP_DATA_DIR", str(tmp_path))

    main()

    assert events == ["postgres connect", "postgres closed"]


LAKEKEEPER_DATABASES = [{"name": "lakekeeper", "enabled": False}, {"name": "openfga", "enabled": False}]
ICEBERG_ENV = {
    **GARAGE_ENV,
    "LAKE_FORMAT": "iceberg",
    "COMPOSE_PROFILES": "iceberg,s3",
    "SETUP_DATABASES": json.dumps([{"name": "ducklake"}, *LAKEKEEPER_DATABASES]),
    "SETUP_GARAGE__ICEBERG_BUCKET": "iceberg",
    "SETUP_GARAGE__ICEBERG_WRITER_KEY_ID": "GK" + "1" * 24,
    "SETUP_GARAGE__ICEBERG_WRITER_SECRET": "1" * 64,
    "SETUP_GARAGE__ICEBERG_READER_KEY_ID": "GK" + "2" * 24,
    "SETUP_GARAGE__ICEBERG_READER_SECRET": "2" * 64,
    "SETUP_GARAGE__LAKEKEEPER_KEY_ID": "GK" + "3" * 24,
    "SETUP_GARAGE__LAKEKEEPER_SECRET": "3" * 64,
    "LAKEKEEPER_ENCRYPTION_KEY_SET": "true",
    "OPENFGA_PRESHARED_KEY_SET": "true",
}

SHARED_BUCKET = {
    "DUCKLAKE_STORAGE_BACKEND": "s3",
    "DUCKLAKE_S3_BUCKET": "lake",
    "ICEBERG_S3_BUCKET": "lake",
    "ICEBERG_S3_PREFIX": "iceberg",
}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"COMPOSE_PROFILES": "s3"}, "COMPOSE_PROFILES=iceberg,s3"),
        ({"COMPOSE_PROFILES": "iceberg"}, "COMPOSE_PROFILES=iceberg,s3"),
        ({"COMPOSE_PROFILES": ""}, "COMPOSE_PROFILES=iceberg,s3"),
        ({"SETUP_GARAGE__ENABLED": "false"}, "SETUP_GARAGE_ENABLED=true"),
        ({"SETUP_GARAGE__ENABLED": "false", "LAKE_FORMAT": "ducklake"}, "SETUP_GARAGE_ENABLED=true"),
        ({"SETUP_LAKEKEEPER__AUTHORIZATION": "false"}, "srdp.toml"),
        ({"LAKEKEEPER_AUTHZ_BACKEND": "allowall"}, "[setup.lakekeeper] authorization"),
        ({"LAKEKEEPER_AUTHZ_BACKEND": "Allow-All"}, "[setup.lakekeeper] authorization"),
        ({"LAKEKEEPER_AUTHZ_BACKEND": "allowall", "SETUP_LAKEKEEPER__AUTHORIZATION": "false"}, "srdp.toml"),
        ({"LAKE_FORMAT": "Iceberg"}, "'ducklake' or 'iceberg'"),
        ({"LAKEKEEPER_ENCRYPTION_KEY_SET": ""}, "LAKEKEEPER_ENCRYPTION_KEY is empty"),
        ({"OPENFGA_PRESHARED_KEY_SET": ""}, "OPENFGA_PRESHARED_KEY is empty"),
        (SHARED_BUCKET, "another bucket or prefix"),
        ({**SHARED_BUCKET, "LAKE_FORMAT": "ducklake"}, "another bucket or prefix"),
        ({**SHARED_BUCKET, "LAKE_FORMAT": "ducklake", "COMPOSE_PROFILES": "s3"}, "another bucket or prefix"),
    ],
)
def test_bad_lake_config_stops_setup(
    monkeypatch: pytest.MonkeyPatch,
    events: list[str],
    caplog: pytest.LogCaptureFixture,
    changes: dict[str, str],
    message: str,
) -> None:
    """A lake that cannot work, or that checks no privileges, stops setup before it changes any database."""
    for name, value in {**ICEBERG_ENV, **changes}.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 1
    assert events == []
    assert message in caplog.text


def test_allowall_stops_the_default_deploy(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> None:
    """The check also runs without the profile iceberg."""
    monkeypatch.setenv("LAKEKEEPER_AUTHZ_BACKEND", "allowall")

    with pytest.raises(SystemExit):
        main()

    assert events == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, ("iceberg", True)),
        ({"LAKE_FORMAT": "ducklake"}, ("ducklake", True)),
        ({"LAKE_FORMAT": "ducklake", "COMPOSE_PROFILES": "s3"}, ("ducklake", False)),
    ],
)
def test_format_and_profile_reach_the_steps(
    monkeypatch: pytest.MonkeyPatch, events: list[str], changes: dict[str, str], expected: tuple[str, bool]
) -> None:
    """LAKE_FORMAT decides on the DuckLake catalog, and the profile iceberg on the bucket of the warehouse."""
    for name, value in {**ICEBERG_ENV, **changes}.items():
        monkeypatch.setenv(name, value)
    seen: list[object] = []
    monkeypatch.setattr("srdp.setup.__main__.setup_catalogs", lambda _settings, lake_format: seen.append(lake_format))
    monkeypatch.setattr("srdp.setup.__main__.setup_garage", lambda _target, *, iceberg: seen.append(iceberg))

    main()

    assert tuple(seen) == expected
    assert events == ["postgres connect", "postgres closed"]
