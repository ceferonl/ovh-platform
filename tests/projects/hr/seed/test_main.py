import uuid

import pytest

from seed import lakehouse
from seed.__main__ import COMMANDS, main


@pytest.fixture
def seed_env(monkeypatch, postgres, tmp_path):
    """Point the seed at fresh source and catalog databases and a temporary dlt folder."""
    source_db, catalog_db = f"hr_{uuid.uuid4().hex[:8]}", f"ducklake_{uuid.uuid4().hex[:8]}"
    postgres.createdb(source_db)
    postgres.createdb(catalog_db)
    monkeypatch.setenv("HR_SOURCE_DSN", f"postgresql://postgres:pw@127.0.0.1:{postgres.port}/{source_db}")
    monkeypatch.setenv("DUCKLAKE_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("DUCKLAKE_PG_PORT", str(postgres.port))
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    monkeypatch.setenv("DUCKLAKE_PG_DB", catalog_db)
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", str(tmp_path / "lake"))
    monkeypatch.setenv("DLT_DATA_DIR", str(tmp_path / "dlt"))


def test_demo_sequence_succeeds(seed_env):
    """The demo commands in order each exit with 0."""
    for command in (
        "reset",
        "init",
        "mutate-fte",
        "inject-bad",
        "fix-bad",
        "cdc-demo",
        "cdc-toggle",
        "cdc-update",
        "cdc-delete",
        "reset",
    ):
        assert main([command]) == 0, command


def test_state_error_exits_with_one(seed_env, caplog):
    """A command in the wrong state logs the reason and exits with 1."""
    assert main(["init"]) == 0
    assert main(["init"]) == 1
    assert "run reset first" in caplog.text


def test_init_if_empty_is_a_command():
    """The command is registered in COMMANDS."""
    assert "init-if-empty" in COMMANDS


def test_init_if_empty_exits_with_zero(seed_env):
    """The command exits with 0 on an empty and on a filled source."""
    assert main(["init-if-empty"]) == 0
    assert main(["init-if-empty"]) == 0


def test_unknown_command_is_refused(seed_env):
    """The parser refuses a command outside COMMANDS."""
    with pytest.raises(SystemExit):
        main(["drop-all"])


def test_cdc_reset_needs_no_source(monkeypatch):
    """Seed cdc-reset runs without HR_SOURCE_DSN and calls drop_cdc_generation once."""
    monkeypatch.delenv("HR_SOURCE_DSN", raising=False)
    monkeypatch.setenv("DUCKLAKE_PG_PASSWORD", "pw")
    calls = []
    monkeypatch.setattr(lakehouse, "drop_cdc_generation", calls.append)

    assert main(["cdc-reset"]) == 0
    assert len(calls) == 1
