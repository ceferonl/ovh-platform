from pathlib import Path

import duckdb
import pytest

from srdp.io import extensions


def test_extra_extensions_follow_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """The command line directory and extra names reach the installer in order."""
    calls: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(extensions, "install_extensions", lambda directory, extra=(): calls.append((directory, extra)))

    extensions.main(["/opt/duckdb/extensions", "ui"])

    assert calls == [("/opt/duckdb/extensions", ("ui",))]


def test_a_missing_directory_is_refused() -> None:
    """Running the module without a directory exits with a usage message."""
    with pytest.raises(SystemExit, match="usage"):
        extensions.main([])


def test_an_invalid_extension_name_is_refused(tmp_path: Path) -> None:
    """A name with SQL characters stops the install before DuckDB runs anything."""
    with pytest.raises(ValueError, match="invalid DuckDB extension name"):
        extensions.install_extensions(str(tmp_path), ("spatial; DROP TABLE x",))


def test_the_extension_directory_turns_downloads_off() -> None:
    """A directory points DuckDB at the baked extensions and stops autoinstall."""
    conn = duckdb.connect()

    extensions.configure_extension_directory(conn, "/opt/duckdb/extensions")

    assert conn.execute("SELECT current_setting('extension_directory')").fetchall()[0][0] == "/opt/duckdb/extensions"
    assert conn.execute("SELECT current_setting('autoinstall_known_extensions')").fetchall()[0][0] is False


def test_no_extension_dir_keeps_downloads() -> None:
    """Local development keeps the default behaviour."""
    conn = duckdb.connect()

    extensions.configure_extension_directory(conn, None)

    assert conn.execute("SELECT current_setting('autoinstall_known_extensions')").fetchall()[0][0] is True
