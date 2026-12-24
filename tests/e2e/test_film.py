"""Offline tests for the AI label and the finishing of one video in `e2e/film.py`."""

import shutil
from datetime import date
from pathlib import Path

import pytest
from film import FilmMeta, FilmSegment, finish_film, frame_argv, label_page, labelled_concat_argv
from record_session import RecordingTooLongError, media_duration, run_tool
from secret_guard import MediaReport, SecretGuard, SecretLeakError
from subtitles import SubtitleError

NO_FFMPEG = shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None
SECRET = "sec" + "ret-" + "x" * 12
META = FilmMeta(
    name="video-test",
    environment="lokaal",
    commit="abc1234",
    recorded_on=date(2026, 12, 24),
    limit_seconds=360,
    label=Path("label.png"),
)
FRAMES = ("begin.png", "midden.png", "einde.png")
OUTPUTS = ("video-test.webm", "video-test.srt", *FRAMES, "ondertitels.md", "rapport.txt")


def test_label_page_has_text() -> None:
    """The label page shows the icon, its alt text and the Dutch words."""
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>'

    page = label_page(svg)

    assert svg in page
    assert "Gemaakt met AI" in page
    assert 'aria-label="AI"' in page


def test_concat_burns_label() -> None:
    """The join overlays the label top right and drops audio and metadata."""
    argv = labelled_concat_argv(Path("list.txt"), Path("label.png"), Path("out.webm"))

    assert argv[argv.index("-filter_complex") + 1] == "overlay=main_w-overlay_w-24:24"
    assert argv[argv.index("-c:v") + 1] == "libvpx-vp9"
    assert "-an" in argv
    assert argv[argv.index("-map_metadata") + 1] == "-1"
    assert argv[-1] == "out.webm"


def test_frame_argv_seeks_the_moment() -> None:
    """One frame is taken at the given second."""
    argv = frame_argv(Path("v.webm"), 3.96, Path("einde.png"))

    assert argv[argv.index("-ss") + 1] == "3.960"
    assert argv.index("-ss") < argv.index("-i")
    assert argv[argv.index("-frames:v") + 1] == "1"


def test_limit_can_be_raised() -> None:
    """200 s is too long by default and fits a limit of 360 s."""
    report = MediaReport.model_validate({"format": {"duration": "200.0"}})

    with pytest.raises(RecordingTooLongError):
        media_duration(report)
    assert media_duration(report, 360) == 200.0


def _lavfi(source: str, output: Path, *options: str) -> Path:
    run_tool(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, *options, "-y", str(output)], 60)
    return output


def _inputs(folder: Path, check: str = "kleur gezien", first: str = "Stap een.") -> tuple[list[FilmSegment], FilmMeta]:
    segments = []
    for number, text in enumerate((first, "Stap twee."), start=1):
        path = _lavfi("color=c=blue:s=1280x720:r=25:d=2", folder / f"segment-{number}.webm", "-c:v", "libvpx")
        # The claimed length differs from the file, so only the measured one gives the right times.
        segments.append(FilmSegment(path=path, seconds=5, texts=(text,), check=check))
    label = _lavfi("color=c=red:s=100x40", folder / "label.png", "-frames:v", "1")
    return segments, META.model_copy(update={"label": label})


def _pixel(image: Path) -> bytes:
    return run_tool(
        [
            "ffmpeg", "-v", "error", "-i", str(image), "-vf", "format=rgb24,crop=1:1:1200:40",
            "-f", "rawvideo", "-",
        ],
        60,
    )  # fmt: skip


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
def test_finish_film(tmp_path: Path) -> None:
    """All files exist, the label is in the frames and the times follow the files."""
    segments, meta = _inputs(tmp_path)

    video = finish_film(tmp_path, segments, meta, SecretGuard({}))

    assert video == tmp_path / "video-test.webm"
    assert [name for name in OUTPUTS if not (tmp_path / name).is_file()] == []
    for name in FRAMES:
        red, green, blue = _pixel(tmp_path / name)
        assert (red > 200, green < 60, blue < 60) == (True, True, True), name
    assert "00:00:02,000 --> " in (tmp_path / "video-test.srt").read_text(encoding="utf-8")
    report = (tmp_path / "rapport.txt").read_text(encoding="utf-8").splitlines()
    assert report == [
        "omgeving: lokaal",
        "commit: abc1234",
        "opgenomen op: 2026-12-24",
        "duur: 4.0 seconden",
        "bestand: video-test.webm",
        "segment 1: kleur gezien",
        "segment 2: kleur gezien",
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [*OUTPUTS, "label.png", "segment-1.webm", "segment-2.webm"]
    )


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
def test_secret_removes_all_files(tmp_path: Path) -> None:
    """A secret in the report removes the outputs and the segments."""
    segments, meta = _inputs(tmp_path, check=SECRET)

    with pytest.raises(SecretLeakError, match=r"probe in rapport\.txt"):
        finish_film(tmp_path, segments, meta, SecretGuard({"probe": SECRET}))

    assert [path.name for path in tmp_path.iterdir()] == ["label.png"]


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
@pytest.mark.parametrize(
    ("inputs", "match"),
    [
        ({"check": "gezien op 10.0.0.1"}, r"ipv4 in rapport\.txt"),
        ({"first": "a@example.org"}, r"email in video-test\.srt"),
    ],
    ids=["report", "srt"],
)
def test_private_data_removes_all(tmp_path: Path, inputs: dict[str, str], match: str) -> None:
    """Private data in a text file removes the outputs and the segments."""
    segments, meta = _inputs(tmp_path, **inputs)

    with pytest.raises(SecretLeakError, match=match):
        finish_film(tmp_path, segments, meta, SecretGuard({}))

    assert [path.name for path in tmp_path.iterdir()] == ["label.png"]


KEPT = ["label.png", "segment-1.webm", "segment-2.webm"]


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
def test_ffmpeg_failure_keeps_segments(tmp_path: Path) -> None:
    """A failing join keeps the segments and leaves no output."""
    segments, meta = _inputs(tmp_path)
    meta.label.rename(tmp_path / "moved.png")

    with pytest.raises(RuntimeError, match="ffmpeg failed"):
        finish_film(tmp_path, segments, meta, SecretGuard({}))

    assert sorted(path.name for path in tmp_path.iterdir()) == ["moved.png", *KEPT[1:]]


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
def test_too_long_video_keeps_segments(tmp_path: Path) -> None:
    """A recording above the limit of the video stops and keeps the segments."""
    segments, meta = _inputs(tmp_path)

    with pytest.raises(RecordingTooLongError):
        finish_film(tmp_path, segments, meta.model_copy(update={"limit_seconds": 1}), SecretGuard({}))

    assert sorted(path.name for path in tmp_path.iterdir()) == KEPT


@pytest.mark.skipif(NO_FFMPEG, reason="ffmpeg and ffprobe are needed")
def test_short_segment_keeps_segments(tmp_path: Path) -> None:
    """A segment shorter than its subtitles writes no `.srt` and keeps the segments."""
    # The text needs 5.1 s and the segment file lasts 2 s.
    segments, meta = _inputs(tmp_path, first="Deze ondertitel duurt veel langer dan het beeld zelf.")

    with pytest.raises(SubtitleError, match="shorter than its subtitles"):
        finish_film(tmp_path, segments, meta, SecretGuard({}))

    assert sorted(path.name for path in tmp_path.iterdir()) == KEPT
