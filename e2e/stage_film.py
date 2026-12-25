"""Keep the manifest of a video that is filmed in stages, one process per stage."""

import tempfile
from collections.abc import Sequence
from pathlib import Path

from film import FilmSegment
from pydantic import AwareDatetime, BaseModel
from recording_plan import RecordingMeta

MANIFEST_NAME = "manifest.json"
SECONDS_PER_MINUTE = 60


class StageError(ValueError):
    """A stage cannot be added, or a stage is not filmed yet."""


class Manifest(BaseModel, frozen=True):
    """The origin and the start of one video, its stages in video order and the segments filmed so far."""

    name: str
    directory: Path
    meta: RecordingMeta
    started_at: AwareDatetime
    stages: tuple[str, ...]
    segments: dict[str, list[FilmSegment]]


def check_stage(manifest: Manifest, stage: str, *, retake: bool) -> None:
    """Check that a stage can be filmed now.

    Args:
        manifest: Manifest of the video.
        stage: Name of the stage.
        retake: True to film a stage again, False to film it for the first time.

    Raises:
        StageError: The video has no such stage, the stage is already filmed, or there is nothing to retake.
    """
    if stage not in manifest.stages:
        msg = f"video {manifest.name} has no stage {stage!r}, only: {', '.join(manifest.stages)}"
        raise StageError(msg)
    if retake != (stage in manifest.segments):
        msg = f"stage {stage!r} of video {manifest.name} is {'not filmed yet' if retake else 'already filmed'}"
        raise StageError(msg)


def _with_segments(manifest: Manifest, stage: str, segments: Sequence[FilmSegment]) -> Manifest:
    if not segments:
        msg = f"stage {stage!r} has no segments"
        raise StageError(msg)
    return manifest.model_copy(update={"segments": {**manifest.segments, stage: list(segments)}})


def add_stage(manifest: Manifest, stage: str, segments: Sequence[FilmSegment]) -> Manifest:
    """Return a copy of the manifest with the segments of one stage.

    Args:
        manifest: Manifest of the video.
        stage: Name of the filmed stage.
        segments: Segments of the stage in video order.

    Returns:
        The new manifest.

    Raises:
        StageError: The video has no such stage, the stage is already filmed, or there are no segments.
    """
    check_stage(manifest, stage, retake=False)
    return _with_segments(manifest, stage, segments)


def replace_stage(manifest: Manifest, stage: str, segments: Sequence[FilmSegment]) -> Manifest:
    """Return a copy of the manifest with other segments for a filmed stage.

    Args:
        manifest: Manifest of the video.
        stage: Name of the filmed stage.
        segments: New segments of the stage in video order.

    Returns:
        The new manifest.

    Raises:
        StageError: The video has no such stage, the stage is not filmed yet, or there are no segments.
    """
    check_stage(manifest, stage, retake=True)
    return _with_segments(manifest, stage, segments)


def ordered_segments(manifest: Manifest) -> list[FilmSegment]:
    """Return the segments of all stages in the order of `manifest.stages`.

    Args:
        manifest: Manifest of the video.

    Returns:
        The segments in video order.

    Raises:
        StageError: One or more stages are not filmed. The message names all of them.
    """
    missing = [stage for stage in manifest.stages if stage not in manifest.segments]
    if missing:
        msg = f"video {manifest.name} misses the stages: {', '.join(missing)}"
        raise StageError(msg)
    return [segment for stage in manifest.stages for segment in manifest.segments[stage]]


def save_manifest(manifest: Manifest) -> Path:
    """Write the manifest to its folder, readable by the owner only.

    The file is replaced in one step.

    Args:
        manifest: Manifest of the video. Its folder exists.

    Returns:
        The file `<directory>/manifest.json`.

    Raises:
        OSError: The file cannot be written.
    """
    target = manifest.directory / MANIFEST_NAME
    # A named temporary file has mode 600.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=manifest.directory, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def find_manifest(root: Path, name: str) -> Manifest:
    """Return the manifest of the newest recording of a video.

    Args:
        root: Folder that holds one folder per recording, named `YYYYMMDD-HHMMSS`.
        name: Name of the video.

    Returns:
        The manifest of the last folder by name whose manifest has this name.

    Raises:
        FileNotFoundError: No folder under `root` holds a manifest of this video.
    """
    for path in sorted(root.glob(f"*/{MANIFEST_NAME}"), reverse=True):
        manifest = Manifest.model_validate_json(path.read_text(encoding="utf-8"))
        if manifest.name == name:
            return manifest
    msg = f"no manifest of video {name} in a folder under {root}"
    raise FileNotFoundError(msg)


def cut_text(seconds: float) -> str:
    """Return the Dutch subtitle for a cut.

    Args:
        seconds: Length of the part that is cut out, at least 1.

    Returns:
        A sentence with whole seconds below one minute and rounded minutes from then on.
    """
    whole = round(seconds)
    if whole < SECONDS_PER_MINUTE:
        return f"Hier is {whole} {'seconde' if whole == 1 else 'seconden'} geknipt."
    minutes = round(seconds / SECONDS_PER_MINUTE)
    return f"Hier is ongeveer {minutes} {'minuut' if minutes == 1 else 'minuten'} geknipt."
