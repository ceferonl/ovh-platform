"""Offline tests for `e2e/presentation_package.py`."""

import logging
import os
import secrets
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest
from presentation_package import build_package, main
from secret_guard import SecretGuard, SecretLeakError

ROOT = Path(__file__).resolve().parents[2]
SLOT_PAGE = '<html><body><p class="demo-date" data-demo-date></p></body></html>'


def _fake_secret() -> str:
    return "probe-" + secrets.token_hex(8)


@pytest.fixture
def source_dir(tmp_path: Path) -> Path:
    source = tmp_path / "src"
    (source / "brand").mkdir(parents=True)
    (source / "index.html").write_text(SLOT_PAGE, encoding="utf-8")
    (source / "brand" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    return source


@pytest.fixture
def video(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    path = out / "demo-keten.webm"
    path.write_bytes(b"webm-bytes")
    return path


def _index(zip_path: Path) -> str:
    with zipfile.ZipFile(zip_path) as archive:
        return archive.read("presentatie/index.html").decode("utf-8")


def test_package_holds_deck_and_video(source_dir: Path, video: Path) -> None:
    """The zip holds presentatie/index.html and presentatie/demo-keten.webm."""
    zip_path = build_package(source_dir, video, SecretGuard({}), None)
    assert zip_path == video.parent / "presentatie.zip"
    with zipfile.ZipFile(zip_path) as archive:
        names = set(archive.namelist())
    assert {"presentatie/index.html", "presentatie/demo-keten.webm", "presentatie/brand/logo.svg"} <= names


def test_missing_video_stops(source_dir: Path, tmp_path: Path) -> None:
    """A missing video raises FileNotFoundError and writes no zip."""
    missing = tmp_path / "out" / "demo-keten.webm"
    with pytest.raises(FileNotFoundError):
        build_package(source_dir, missing, SecretGuard({}), None)
    assert not (missing.parent / "presentatie.zip").exists()


def test_demo_date_filled(source_dir: Path, video: Path) -> None:
    """With 2027-01-14 the data-demo-date element reads '14 januari 2027'; without a date it stays empty."""
    filled = _index(build_package(source_dir, video, SecretGuard({}), date(2027, 1, 14)))
    assert "data-demo-date>14 januari 2027</p>" in filled
    empty = _index(build_package(source_dir, video, SecretGuard({}), None))
    assert "data-demo-date></p>" in empty


def test_date_slot_must_exist_once(source_dir: Path, video: Path) -> None:
    """A deck without exactly one date slot raises ValueError and writes no zip."""
    (source_dir / "index.html").write_text(SLOT_PAGE * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="data-demo-date"):
        build_package(source_dir, video, SecretGuard({}), date(2027, 1, 14))
    assert not (video.parent / "presentatie.zip").exists()


def test_leak_in_package_stops(source_dir: Path, video: Path) -> None:
    """A known value inside any packaged file raises SecretLeakError and writes no zip."""
    secret = _fake_secret()
    (source_dir / "brand" / "notes.txt").write_text(f"x {secret} y", encoding="utf-8")
    with pytest.raises(SecretLeakError) as raised:
        build_package(source_dir, video, SecretGuard({"MY_KEY": secret}), None)
    assert "MY_KEY" in str(raised.value)
    assert "notes.txt" in str(raised.value)
    assert secret not in str(raised.value)
    assert not (video.parent / "presentatie.zip").exists()


def test_main_empty_date_is_no_date(source_dir: Path, video: Path, tmp_path: Path, monkeypatch) -> None:
    """Main with [video, env_file, ""] writes the zip with an empty date slot."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("presentation_package.SOURCE_DIR", source_dir)
    env_file = tmp_path / "env"
    env_file.write_text("A_PASSWORD=" + _fake_secret() + "\n", encoding="utf-8")
    assert main([str(video), str(env_file), ""]) == 0
    assert "data-demo-date></p>" in _index(video.parent / "presentatie.zip")


def test_main_reads_home_secret_files(source_dir: Path, video: Path, tmp_path: Path, monkeypatch) -> None:
    """Main scans for the values in ~/.config/ovh-platform/*.secrets."""
    home = tmp_path / "home"
    (home / ".config" / "ovh-platform").mkdir(parents=True)
    secret = _fake_secret()
    (home / ".config" / "ovh-platform" / "x.secrets").write_text(f"VIEWER_PASSWORD={secret}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    (source_dir / "leak.txt").write_text(secret, encoding="utf-8")
    monkeypatch.setattr("presentation_package.SOURCE_DIR", source_dir)
    env_file = tmp_path / "env"
    env_file.write_text("", encoding="utf-8")
    with pytest.raises(SecretLeakError):
        main([str(video), str(env_file)])
    assert not (video.parent / "presentatie.zip").exists()


def test_main_missing_env_names_path(video: Path, tmp_path: Path, caplog) -> None:
    """Main with a missing env file exits non-zero and names the path."""
    missing = tmp_path / "nope.env"
    with caplog.at_level(logging.ERROR):
        assert main([str(video), str(missing)]) != 0
    assert str(missing) in caplog.text


def test_real_deck_has_one_date_slot(video: Path) -> None:
    """The real demo/presentatie packs with a date and no finding."""
    zip_path = build_package(ROOT / "demo" / "presentatie", video, SecretGuard({}), date(2027, 1, 14))
    assert "14 januari 2027" in _index(zip_path)


def test_recipe_path_imports_module() -> None:
    """A subprocess with PYTHONPATH=projects/hhs-hr/src:e2e imports presentation_package."""
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'projects/hhs-hr/src'}:{ROOT / 'e2e'}"}
    subprocess.run([sys.executable, "-c", "import presentation_package"], env=env, check=True)
