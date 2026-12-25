"""Offline tests for the manifest of a recording in stages in `e2e/stage_film.py`."""

import stat
from pathlib import Path

import pytest
from film import FilmSegment
from stage_film import (
    MANIFEST_NAME,
    Manifest,
    StageError,
    add_stage,
    cut_text,
    find_manifest,
    ordered_segments,
    save_manifest,
)
from subtitles import cue_seconds, wrap_cue

STAGES = ("plan", "apply", "check")
THREE_HOURS = 3 * 60 * 60


def _segment(name: str) -> FilmSegment:
    return FilmSegment(path=Path(f"{name}.webm"), seconds=5.0, texts=(f"Stap {name}.",), check=f"{name} klopt")


def _manifest(directory: Path, name: str = "video-test") -> Manifest:
    return Manifest(name=name, directory=directory, stages=STAGES, segments={})


def test_missing_stage_is_refused(tmp_path: Path) -> None:
    """The order of an incomplete recording names every missing stage."""
    manifest = add_stage(_manifest(tmp_path), "apply", [_segment("apply")])

    with pytest.raises(StageError, match="plan, check"):
        ordered_segments(manifest)


def test_stage_twice_is_refused(tmp_path: Path) -> None:
    """A stage that is already filmed cannot be added again."""
    manifest = add_stage(_manifest(tmp_path), "plan", [_segment("plan")])

    with pytest.raises(StageError, match="plan"):
        add_stage(manifest, "plan", [_segment("plan-again")])


def test_unknown_stage_is_refused(tmp_path: Path) -> None:
    """A stage that the video does not have cannot be added."""
    with pytest.raises(StageError, match="teardown"):
        add_stage(_manifest(tmp_path), "teardown", [_segment("teardown")])


def test_add_stage_keeps_the_argument(tmp_path: Path) -> None:
    """Adding a stage returns a new manifest and leaves the old one empty."""
    manifest = _manifest(tmp_path)

    added = add_stage(manifest, "plan", [_segment("plan")])

    assert manifest.segments == {}
    assert added.segments == {"plan": [_segment("plan")]}


def test_order_is_fixed(tmp_path: Path) -> None:
    """The segments follow the stages, whatever the order of adding."""
    manifest = _manifest(tmp_path)
    for stage, names in (("check", ["c"]), ("plan", ["a1", "a2"]), ("apply", ["b"])):
        manifest = add_stage(manifest, stage, [_segment(name) for name in names])

    segments = ordered_segments(manifest)

    assert [segment.path.stem for segment in segments] == ["a1", "a2", "b", "c"]


def test_saved_manifest_is_found(tmp_path: Path) -> None:
    """A saved manifest comes back with its stages and segments."""
    manifest = add_stage(_manifest(tmp_path / "20261225-100000"), "plan", [_segment("plan")])
    manifest.directory.mkdir()

    saved = save_manifest(manifest)

    assert saved == manifest.directory / MANIFEST_NAME
    assert find_manifest(tmp_path, "video-test") == manifest


def test_manifest_file_is_private(tmp_path: Path) -> None:
    """Only the owner can read the file and no temporary file stays behind."""
    manifest = _manifest(tmp_path)
    save_manifest(manifest)

    saved = save_manifest(manifest)

    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [saved]


def test_failed_save_keeps_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A save that fails leaves the previous manifest and no temporary file."""
    saved = save_manifest(_manifest(tmp_path))
    before = saved.read_text(encoding="utf-8")

    def fail(_source: Path, _target: Path) -> None:
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(Path, "replace", fail)

    with pytest.raises(OSError, match="disk full"):
        save_manifest(add_stage(_manifest(tmp_path), "plan", [_segment("plan")]))

    assert saved.read_text(encoding="utf-8") == before
    assert list(tmp_path.iterdir()) == [saved]


def test_newest_folder_wins(tmp_path: Path) -> None:
    """The manifest of the latest folder of a video is found."""
    for folder in ("20261225-100000", "20261224-100000"):
        directory = tmp_path / folder
        directory.mkdir()
        save_manifest(_manifest(directory))

    found = find_manifest(tmp_path, "video-test")

    assert found.directory.name == "20261225-100000"


def test_other_video_is_skipped(tmp_path: Path) -> None:
    """A newer folder of another video does not count."""
    for folder, name in (("20261224-100000", "video-test"), ("20261225-100000", "video-other")):
        directory = tmp_path / folder
        directory.mkdir()
        save_manifest(_manifest(directory, name))
    (tmp_path / "20261226-100000").mkdir()

    found = find_manifest(tmp_path, "video-test")

    assert found.directory.name == "20261224-100000"


def test_no_manifest_is_an_error(tmp_path: Path) -> None:
    """A video without a recording is reported with its name and the folder."""
    with pytest.raises(FileNotFoundError, match=r"video-test.*absent"):
        find_manifest(tmp_path / "absent", "video-test")


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (1, "Hier is 1 seconde geknipt."),
        (36.4, "Hier is 36 seconden geknipt."),
        (59.4, "Hier is 59 seconden geknipt."),
        (59.6, "Hier is ongeveer 1 minuut geknipt."),
        (60, "Hier is ongeveer 1 minuut geknipt."),
        (24 * 60 + 10, "Hier is ongeveer 24 minuten geknipt."),
        (THREE_HOURS, "Hier is ongeveer 180 minuten geknipt."),
    ],
)
def test_cut_text_names_the_duration(seconds: float, text: str) -> None:
    """Seconds below one minute, rounded minutes from then on."""
    assert cut_text(seconds) == text


def test_cut_text_fits_a_subtitle() -> None:
    """Every duration up to three hours passes the subtitle limits."""
    for seconds in range(1, THREE_HOURS + 1):
        text = cut_text(seconds)
        wrap_cue(text)
        cue_seconds(text)
