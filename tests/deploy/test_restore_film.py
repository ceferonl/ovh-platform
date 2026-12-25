"""Film the recovery test (#383) in a real Chromium against a fake platform."""

import importlib
import json
import shutil
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from film import FilmMeta, FilmSegment, finish_film
from playwright.sync_api import Browser
from playwright.sync_api import Error as PlaywrightError
from record_session import run_tool
from secret_guard import SecretGuard, SecretLeakError

# The rt_* modules import each other by plain name, so the tests use the same names.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "spikes" / "restore-test"))
rt_film = importlib.import_module("rt_film")
plan = importlib.import_module("rt_film_plan")
rt_stand = importlib.import_module("rt_stand")
site = importlib.import_module("tests.spikes.restore_film_site")

# One pytest-xdist worker films the part `before` once for all tests (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("restore-film")

DAY = timedelta(days=1)
TABLES = ("lake.bronze.a", "lake.silver.a", "lake.gold.a", "lake.platinum.a", "ods.x", "hr.y")
T1 = rt_stand.Stand(
    taken_at=datetime(2026, 12, 25, 11, 0, tzinfo=UTC),
    tables={name: rt_stand.TableStand(rows=2, checksum=f"sum-{name}") for name in TABLES},
    services={name: frozenset({"id-1"}) for name in rt_stand.REQUIRED_SERVICES},
)

OutsideMaker = Callable[..., "rt_film.Outside"]


def _settings(folder: Path) -> "rt_film.FilmSettings":
    return rt_film.FilmSettings(
        domain=site.DOMAIN, state_dir=folder / "state", project_id="project-1", output_root=folder / "opname"
    )


def _part(settings: "rt_film.FilmSettings") -> dict[str, bytes]:
    """Read every file of the part `before`."""
    folder = settings.state_dir / "film" / "before"
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def _outputs(settings: "rt_film.FilmSettings") -> list[Path]:
    return list(settings.output_root.iterdir()) if settings.output_root.exists() else []


def _keep_scene(monkeypatch: pytest.MonkeyPatch, name: str, key: str) -> None:
    """Leave one scene in `BEFORE_SCENES` or `AFTER_SCENES`."""
    monkeypatch.setattr(rt_film, name, tuple(scene for scene in getattr(plan, name) if scene.key == key))


@pytest.fixture(scope="module")
def browser(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Browser]:
    with site.film_browser(tmp_path_factory.mktemp("home")) as browser:
        yield browser


@pytest.fixture(scope="module")
def outside_of(browser: Browser) -> Iterator[OutsideMaker]:
    """Give a function that opens a new fake platform."""
    clients = []

    def make(ended_at: datetime | None = None, **answers: object) -> "rt_film.Outside":
        platform = site.Site(ended_at or datetime.now(tz=UTC) + DAY, **answers)
        clients.append(platform.http)
        return rt_film.Outside(browser, lambda: platform.open_context(browser), platform.http)

    yield make
    for client in clients:
        client.close()


@pytest.fixture(scope="module")
def outside(outside_of: OutsideMaker) -> "rt_film.Outside":
    return outside_of()


@pytest.fixture(scope="module")
def filmed(outside: "rt_film.Outside", tmp_path_factory: pytest.TempPathFactory) -> "rt_film.FilmSettings":
    """Film the part `before` once with all scenes. A test must not change this folder."""
    settings = _settings(tmp_path_factory.mktemp("filmed"))
    site.write_state(settings.state_dir, T1)
    rt_film.film_before(settings, outside)
    return settings


@pytest.fixture
def settings(filmed: "rt_film.FilmSettings", tmp_path: Path) -> "rt_film.FilmSettings":
    """Give the settings of a restored run that has the part `before`."""
    shutil.copytree(filmed.state_dir, tmp_path / "state")
    site.write_state(tmp_path / "state", T1, T1)
    return _settings(tmp_path)


def test_both_parts_make_one_video(settings, outside) -> None:
    """The two parts give one video with its subtitles, frames, table and report."""
    video = rt_film.film_after(settings, outside)

    folder = video.parent
    assert video.name == "hersteltest-platform.webm"
    assert {path.name for path in folder.iterdir()} == {
        "hersteltest-platform.webm",
        "hersteltest-platform.srt",
        "begin.png",
        "midden.png",
        "einde.png",
        "ondertitels.md",
        "rapport.txt",
        "record.log",
    }
    srt = (folder / "hersteltest-platform.srt").read_text(encoding="utf-8")
    assert srt.index("Straks verdwijnt het") < srt.index("cluster en de databucket") < srt.index("Het hele platform is")
    assert "ongeveer 16 minuten" in " ".join(srt.split())
    assert "| nee |" not in (folder / "ondertitels.md").read_text(encoding="utf-8")
    assert "omgeving: OVHcloud, chart 1.2.3\n" in (folder / "rapport.txt").read_text(encoding="utf-8")


def test_parts_keep_their_own_files(settings, outside, monkeypatch) -> None:
    """A scene that both parts have gives two files, and the file of `before` keeps its content."""
    joined: dict[Path, bytes] = {}
    paths: list[Path] = []

    def finish(output_dir: Path, segments: Sequence[FilmSegment], meta: FilmMeta, guard: SecretGuard) -> Path:
        paths.extend(segment.path for segment in segments)
        joined.update({path: path.read_bytes() for path in paths})
        return finish_film(output_dir, segments, meta, guard)

    monkeypatch.setattr(rt_film, "finish_film", finish)
    _keep_scene(monkeypatch, "AFTER_SCENES", "rows")

    rt_film.film_after(settings, outside)

    assert [path.name for path in paths] == [
        "before-title-1.webm",
        "before-login-1.webm",
        "before-run-1.webm",
        "before-api-1.webm",
        "before-rows-1.webm",
        "rows-1.webm",
    ]
    part = _part(settings)
    kept = {path.name.removeprefix("before-"): content for path, content in joined.items() if path != paths[-1]}
    assert kept == {name: content for name, content in part.items() if name.endswith(".webm")}


def test_before_stays_in_the_state_folder(filmed) -> None:
    """The part `before` writes no output folder, and its list holds file names only."""
    assert _outputs(filmed) == []
    part = _part(filmed)
    names = [segment["path"] for segment in json.loads(part["segments.json"])]
    assert names == ["title-1.webm", "login-1.webm", "run-1.webm", "api-1.webm", "rows-1.webm"]
    assert part.keys() == {*names, "segments.json", "record.log"}


def test_after_needs_before(settings, outside) -> None:
    shutil.rmtree(settings.state_dir / "film")

    with pytest.raises(plan.FilmCheckError, match="restore-test-film before"):
        rt_film.film_after(settings, outside)

    assert _outputs(settings) == []


def test_failed_after_keeps_before(settings, outside, monkeypatch) -> None:
    """A leak that wipes the segments leaves no output, and a second call still succeeds."""

    def leak(_output_dir: Path, segments: Sequence[FilmSegment], *_: object) -> Path:
        for segment in segments:
            segment.path.unlink()
        raise SecretLeakError

    segments = settings.state_dir / "film" / "before" / "segments.json"
    segments.write_text(json.dumps(json.loads(segments.read_text(encoding="utf-8"))[:1]), encoding="utf-8")
    part = _part(settings)
    _keep_scene(monkeypatch, "AFTER_SCENES", "closing")
    with monkeypatch.context() as patch:
        patch.setattr(rt_film, "finish_film", leak)
        with pytest.raises(SecretLeakError):
            rt_film.film_after(settings, outside)

    assert _outputs(settings) == []
    assert _part(settings) == part
    assert rt_film.film_after(settings, outside).is_file()


def test_failed_retake_keeps_before(settings, outside_of, monkeypatch) -> None:
    """A second `before` that fails leaves the first one as it was."""
    part = _part(settings)
    _keep_scene(monkeypatch, "BEFORE_SCENES", "api")

    with pytest.raises(plan.FilmCheckError):
        rt_film.film_before(settings, outside_of(api_statuses=(200, 200)))

    assert _part(settings) == part
    assert [path.name for path in (settings.state_dir / "film").iterdir()] == ["before"]


def test_retake_replaces_before(tmp_path) -> None:
    """The new folder takes the place of the old one, and nothing else is left."""
    for name in ("before", "before-new"):
        (tmp_path / name).mkdir()
        (tmp_path / name / f"{name}.webm").touch()

    rt_film.replace_folder(tmp_path / "before-new", tmp_path / "before")

    assert [str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*.webm")] == ["before/before-new.webm"]
    assert [path.name for path in tmp_path.iterdir()] == ["before"]


def test_failed_replace_keeps_before(tmp_path) -> None:
    """The old folder comes back when the new one cannot take its place."""
    (tmp_path / "before").mkdir()
    (tmp_path / "before" / "run-1.webm").touch()

    with pytest.raises(FileNotFoundError):
        rt_film.replace_folder(tmp_path / "before-new", tmp_path / "before")

    assert (tmp_path / "before" / "run-1.webm").is_file()


def _film_clip(path: Path, seconds: int) -> None:
    """Write a clip of one colour, or an empty file for 0 seconds."""
    if not seconds:
        path.touch()
        return
    source = f"color=s=320x180:r=5:d={seconds}"
    run_tool(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "libvpx", "-y", str(path)], 60)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe")
@pytest.mark.parametrize("seconds", [0, 3], ids=["empty", "shorter-than-subtitles"])
def test_unusable_segment_keeps_before(tmp_path, monkeypatch, seconds: int) -> None:
    """A segment that cannot go into the video stops the part, and the earlier part stays as it was."""
    settings = _settings(tmp_path)
    site.write_state(settings.state_dir, T1)
    earlier = settings.state_dir / "film" / "before"
    earlier.mkdir(parents=True)
    (earlier / "title-1.webm").write_bytes(b"earlier film")
    (earlier / "segments.json").write_text("[]", encoding="utf-8")
    part = _part(settings)

    def film_scenes(_session: object, _shown: object, scenes: Sequence, folder: Path) -> list[FilmSegment]:
        path = folder / "title-1.webm"
        _film_clip(path, seconds)
        return [FilmSegment(path=path, seconds=60, texts=scenes[0].texts, check="title: local page")]

    monkeypatch.setattr(rt_film, "signed_in", lambda *_: nullcontext())
    monkeypatch.setattr(rt_film, "final_guard", lambda _: SecretGuard({}))
    monkeypatch.setattr(rt_film, "film_scenes", film_scenes)

    with pytest.raises(plan.FilmCheckError, match=r"title-1\.webm"):
        rt_film.film_before(settings, None)

    assert _part(settings) == part
    assert [path.name for path in (settings.state_dir / "film").iterdir()] == ["before"]


def test_after_names_before_old(tmp_path) -> None:
    """A part that an interrupted retake left under the name `before-old` is named with its repair."""
    (tmp_path / "before-old").mkdir()

    with pytest.raises(plan.FilmCheckError, match=r"[Rr]ename \S*before-old to before"):
        rt_film.read_before(tmp_path / "before")


def test_filled_login_field_stops(settings, outside, monkeypatch) -> None:
    """A login page that already holds a name stops the film, and the error does not show the name."""
    monkeypatch.setattr(
        site, "LOGIN_PAGE", site.LOGIN_PAGE.replace('name="loginName"', 'name="loginName" value="iemand"')
    )
    _keep_scene(monkeypatch, "BEFORE_SCENES", "login")

    with pytest.raises(plan.FilmCheckError, match="login") as error:
        rt_film.film_before(settings, outside)

    assert "iemand" not in str(error.value)


def test_changed_stand_stops_before_filming(settings, outside) -> None:
    """Another checksum stops the part `after` before the browser opens a page."""
    tables = T1.tables | {"lake.gold.a": rt_stand.TableStand(rows=2, checksum="other")}
    site.write_state(settings.state_dir, T1, T1.model_copy(update={"tables": tables}))
    closed = outside._replace(open_context=lambda: pytest.fail("the browser opened"))

    with pytest.raises(plan.FilmCheckError, match=r"lake\.gold\.a"):
        rt_film.film_after(settings, closed)

    assert _outputs(settings) == []


@pytest.mark.parametrize("statuses", [(200, 200), (403, 403)], ids=["role-not-needed", "role-refused"])
def test_api_must_refuse(settings, outside_of, monkeypatch, statuses: tuple[int, int]) -> None:
    """The account without the role gets 403 and the account with it gets 200, or the film stops."""
    _keep_scene(monkeypatch, "BEFORE_SCENES", "api")

    with pytest.raises(plan.FilmCheckError, match="the API must give"):
        rt_film.film_before(settings, outside_of(api_statuses=statuses))


def test_old_run_stops_after(settings, outside_of, monkeypatch) -> None:
    """A last run from before the end of the restore stops the part `after`."""
    _keep_scene(monkeypatch, "AFTER_SCENES", "run")

    with pytest.raises(plan.FilmCheckError, match="before the restore"):
        rt_film.film_after(settings, outside_of(datetime.now(tz=UTC) - DAY))


def test_shown_secret_stops(settings, outside, monkeypatch) -> None:
    """A page that shows a value of the secrets files stops the film."""
    secrets = settings.state_dir / "viewer.secrets"
    secrets.write_text("VIEWER_LOGIN_NAME=synthetic-viewer\nVIEWER_PASSWORD=account zonder rol\n", encoding="utf-8")
    _keep_scene(monkeypatch, "BEFORE_SCENES", "api")

    with pytest.raises(SecretLeakError, match="viewer:VIEWER_PASSWORD"):
        rt_film.film_before(settings, outside)


@pytest.fixture
def main_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Set the variables that the recipe sets."""
    monkeypatch.setattr(rt_film, "exit_on_stop_signals", lambda: None)
    for name in ("DEBUG", "PWDEBUG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RESTORE_TEST_DOMAIN", site.DOMAIN)
    monkeypatch.setenv("RESTORE_TEST_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("RESTORE_TEST_PROJECT_ID", "project-1")


def test_main_hides_playwright_text(main_env, monkeypatch, caplog) -> None:
    """The log names the type of a Playwright error and not its text."""

    def fail(*_: object) -> str:
        raise PlaywrightError("cookie: geheim")  # noqa: EM101

    monkeypatch.setattr(rt_film, "record", fail)

    assert rt_film.main(["before"]) == 1

    assert "The recording failed with Error" in caplog.text
    assert "geheim" not in caplog.text


def test_main_names_missing_setting(main_env, monkeypatch, caplog) -> None:
    monkeypatch.delenv("RESTORE_TEST_PROJECT_ID")
    monkeypatch.setattr(rt_film, "record", lambda *_: pytest.fail("the recording started"))

    assert rt_film.main(["after"]) == 1

    assert "project_id" in caplog.text
