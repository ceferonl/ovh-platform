import uuid

import pytest


@pytest.fixture
def ducklake_env(monkeypatch, postgres, tmp_path):
    """Point the settings at a fresh catalog database, because a catalog keeps the data path it was created with."""
    database = f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(database)
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_DB", database)
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
