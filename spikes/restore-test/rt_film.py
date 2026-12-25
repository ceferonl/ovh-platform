# SPDX-License-Identifier: MPL-2.0
"""Film the recovery test: the platform before the loss, and the restored platform after it."""

import argparse
import logging
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Generator, Sequence
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import NamedTuple

import httpx
from entra_session import settings_reason
from film import FilmMeta, FilmSegment, finish_film
from film_screen import FilmScreen
from platform_plan import PERSONS_QUERY, PlatformScene
from playwright.sync_api import Browser, BrowserContext, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import Field, SecretStr, TypeAdapter, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from record import (
    LOGIN_NAME_FIELD,
    NOISY_LOGGERS,
    SCENES_DIR_MODE,
    SCREEN_TIMEOUT_MS,
    TOKEN_NAME,
    TOOL_TIMEOUT_SECONDS,
    Screens,
    check_probe,
    cookie_values,
    login,
)
from record_platform import (
    LABEL_NAME,
    RING_INSIDE_SCRIPT,
    RUN_ROW,
    Shot,
    Stage,
    browser_context,
    check_log,
    launch,
    masked_playwright,
    removed_on_error,
    save_label,
    shoot,
    show,
    show_local,
)
from record_session import (
    LOG_FORMAT,
    SCENES_DIR_NAME,
    RecordingTooLongError,
    exit_on_stop_signals,
    load_viewer,
    logged_output,
    media_duration,
    output_dir_for,
    probe_argv,
    run_tool,
)
from recording_plan import RECORDING_LIMIT_SECONDS, RecordingMeta
from rt_backup import T1_FILE
from rt_check import NOW_FILE
from rt_cluster import ACCOUNTS_FILE
from rt_compare import load_stand
from rt_film_plan import (
    AFTER_SCENES,
    API_COMMAND,
    BACKUP_COMMAND,
    BEFORE_SCENES,
    CHECK_COMMAND,
    LOSE_COMMAND,
    REFUSED_STATUS,
    RESTORE_COMMAND,
    RUN_QUERY,
    VIDEO_STEM,
    FilmCheckError,
    api_lines,
    film_closing_page,
    film_title_page,
    latest_run,
    loss_lines,
    require_equal_stand,
    restore_lines,
    stand_lines,
    with_minutes,
)
from rt_login import VIEWER_FILE
from rt_stand import Stand
from rt_state import RunState, StateStore
from secret_guard import MediaReport, SecretGuard, UnsafeEnvironmentError, check_debug_env, read_env_file
from subtitles import Narration, place_cues

from oeapi import HTTP_OK, NO_ROLE_ACCOUNT, DemoSettings, demo_http_client, fetch_token, load_accounts
from srdp.orchestration.chain import CHAIN_JOB_NAME

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).parents[2]
STATE_FILE = "state.json"
FILM_DIR = "film"
BEFORE_DIR = "before"
PART_FILE = "segments.json"
BEFORE_PREFIX = "before-"
# The page of Dagster asks its own GraphQL API, with its own session.
GRAPHQL_SCRIPT = """async (query) => {
  const headers = { "Content-Type": "application/json" };
  const answer = await fetch("/graphql", { method: "POST", headers, body: JSON.stringify({ query }) });
  return await answer.json();
}"""
SEGMENTS = TypeAdapter(list[FilmSegment])


class FilmSettings(BaseSettings):
    """Settings of the recovery test video, read from the environment.

    Attributes:
        domain: Base domain of the run.
        state_dir: Folder with the state, the stands and the logins of the run, and with the part `before`.
        project_id: Zitadel project ID of the API.
        output_root: Folder that holds one folder per video.
    """

    model_config = SettingsConfigDict(env_prefix="RESTORE_TEST_", hide_input_in_errors=True)

    domain: str
    state_dir: Path
    project_id: str = Field(min_length=1)
    output_root: Path = Field(default_factory=lambda: Path.home() / ".local/share/platform/opname")


class Outside(NamedTuple):
    """The ways to the platform: a browser, new contexts in the size of the video, and an HTTP client."""

    browser: Browser
    open_context: Callable[[], BrowserContext]
    http: httpx.Client


class Shown(NamedTuple):
    """What the video states about the run. `now` is None before the loss."""

    state: RunState
    t1: Stand
    now: Stand | None
    meta: RecordingMeta


class Tokens(NamedTuple):
    """The API tokens of the account with the role and of the account without it."""

    with_role: SecretStr
    without_role: SecretStr


class PersonsApi:
    """Asks the API for employees as each account."""

    def __init__(self, http: httpx.Client, url: str, tokens: Tokens) -> None:
        """Store the HTTP client, the base URL of the API and the tokens."""
        self._http = http
        self._url = url
        self._tokens = tokens

    def lines(self) -> str:
        """Ask for employees without and with the role, and format both answers.

        Raises:
            FilmCheckError: An account got another status than its role gives, or the answer has no employee.
        """
        refused, allowed = self._get(self._tokens.without_role), self._get(self._tokens.with_role)
        if allowed.status_code != HTTP_OK:
            msg = f"the API must give {HTTP_OK} to an account with the role, got {allowed.status_code}"
            raise FilmCheckError(msg)
        return api_lines(refused.status_code, allowed.json()["items"])

    def _get(self, token: SecretStr) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token.get_secret_value()}"}
        return self._http.get(f"{self._url}/persons?{PERSONS_QUERY}", headers=headers)


class Session(NamedTuple):
    """A signed-in and a guest context, the URL of Dagster, the API and the guard that knows every secret."""

    member: BrowserContext
    guest: BrowserContext
    dagster_url: str
    api: PersonsApi
    guard: SecretGuard


class Access(NamedTuple):
    """The ways into the platform while filming: a guest page, a signed-in page and the API."""

    guest: Stage
    member: Stage
    api: PersonsApi


class RestoreFilm:
    """Films each scene of `BEFORE_SCENES` and `AFTER_SCENES` and checks what it shows."""

    def __init__(self, access: Access, dagster_url: str, shown: Shown) -> None:
        """Store the access, the URL of Dagster and what the video states about the run."""
        self._access = access
        self._dagster_url = dagster_url
        self._shown = shown

    def film(self, scene: PlatformScene) -> list[FilmSegment]:
        """Film one scene.

        Args:
            scene: The scene.

        Returns:
            Its segments in video order.

        Raises:
            SceneFailedError: A page did not show.
            FilmCheckError: The platform or the run does not show what the subtitles say.
            SecretLeakError: A page showed a secret or private data.
        """
        state, meta = self._shown.state, self._shown.meta
        scenes: dict[str, Callable[[PlatformScene], list[FilmSegment]]] = {
            "title": lambda scene: self._local(scene, film_title_page(meta)),
            "login": self._login,
            "run": self._run,
            "api": self._api,
            "rows": self._rows,
            "loss": lambda scene: self._terminal(scene, (LOSE_COMMAND, loss_lines(state)), "loss: the cleanup ended"),
            "restore": lambda scene: self._terminal(
                scene, (RESTORE_COMMAND, restore_lines(state)), "restore: every step ended"
            ),
            "closing": lambda scene: self._local(scene, film_closing_page()),
        }
        return scenes[scene.key](scene)

    def _local(self, scene: PlatformScene, document: str) -> list[FilmSegment]:
        guest = self._access.guest
        return self._shoot(guest, scene, lambda: show_local(guest.page, document), f"{scene.key}: local page")

    def _terminal(self, scene: PlatformScene, shown: tuple[str, str], check: str) -> list[FilmSegment]:
        """Film a page with a command and its output."""
        guest = self._access.guest
        return self._shoot(guest, scene, lambda: guest.camera.show_terminal(*shown), check)

    def _login(self, scene: PlatformScene) -> list[FilmSegment]:
        guest = self._access.guest

        def show_login() -> None:
            show(guest.page, self._dagster_url, LOGIN_NAME_FIELD)
            if guest.page.locator(LOGIN_NAME_FIELD).first.input_value(timeout=SCREEN_TIMEOUT_MS):
                msg = "the field for the login name is not empty"
                raise FilmCheckError(msg)

        return self._shoot(guest, scene, show_login, "login: a guest gets the login page with an empty field")

    def _run(self, scene: PlatformScene) -> list[FilmSegment]:
        page, camera = member = self._access.member
        after = None if self._shown.now is None else self._shown.state.stamps["restore_ended"]
        with masked_playwright(member, scene.key):
            page.goto(self._dagster_url, timeout=SCREEN_TIMEOUT_MS)
            run = latest_run(page.evaluate(GRAPHQL_SCRIPT, RUN_QUERY), after)
        row = RUN_ROW.format(run_id=run.run_id)

        def ring_run() -> None:
            show(page, f"{self._dagster_url}/locations/{run.location}/jobs/{CHAIN_JOB_NAME}/runs", row)
            camera.highlight(row)
            page.locator(row).evaluate(RING_INSIDE_SCRIPT, timeout=SCREEN_TIMEOUT_MS)

        check = f"run: {CHAIN_JOB_NAME} ended with success at {run.ended_at.isoformat(timespec='seconds')}"
        return self._shoot(member, scene, ring_run, check)

    def _api(self, scene: PlatformScene) -> list[FilmSegment]:
        check = f"api: {REFUSED_STATUS} without the role, {HTTP_OK} and employees with it"
        return self._terminal(scene, (API_COMMAND, self._access.api.lines()), check)

    def _rows(self, scene: PlatformScene) -> list[FilmSegment]:
        t1, now = self._shown.t1, self._shown.now
        if now is None:
            return self._terminal(scene, (BACKUP_COMMAND, stand_lines(t1, None)), "rows: the stand of the backup")
        check = "rows: every table has the rows and the checksum of the backup"
        return self._terminal(scene, (CHECK_COMMAND, stand_lines(t1, now)), check)

    @staticmethod
    def _shoot(stage: Stage, scene: PlatformScene, shot: Shot, check: str) -> list[FilmSegment]:
        with masked_playwright(stage, scene.key):
            return shoot(stage, scene, [shot], check)


@contextmanager
def signed_in(settings: FilmSettings, outside: Outside) -> Generator[Session]:
    """Fetch both API tokens and log the test user in, off camera.

    Args:
        settings: Settings of the video.
        outside: The ways to the platform.

    Yields:
        The session. Its contexts close at the end.

    Raises:
        SecretLeakError: The guard misses a fake secret on a page.
        LoginError: The login failed.
    """
    viewer_file, accounts_file = settings.state_dir / VIEWER_FILE, settings.state_dir / ACCOUNTS_FILE
    viewer = load_viewer(viewer_file)
    with_role, without_role = load_accounts(accounts_file)
    demo = DemoSettings(domain=settings.domain, project_id=settings.project_id, DEMO_CLIENTS_FILE=accounts_file)
    tokens = Tokens(fetch_token(outside.http, demo, with_role), fetch_token(outside.http, demo, without_role))
    known = {
        f"{path.stem}:{key}": value
        for path in (viewer_file, accounts_file)
        for key, value in read_env_file(path).items()
    }
    known[TOKEN_NAME] = tokens.with_role.get_secret_value()
    known[f"token:{NO_ROLE_ACCOUNT}"] = tokens.without_role.get_secret_value()
    guard = SecretGuard(known)
    screens = Screens(settings.domain)
    api = PersonsApi(outside.http, demo.api_url, tokens)
    with closing(outside.open_context()) as member, closing(outside.open_context()) as guest:
        check_probe(member, guard)
        login(member, viewer, screens, settings.domain)
        yield Session(member, guest, screens.host("dagster"), api, guard.with_values(cookie_values(member)))


def film_scenes(session: Session, shown: Shown, scenes: Sequence[PlatformScene], scenes_dir: Path) -> list[FilmSegment]:
    """Film the scenes in order into a folder.

    Args:
        session: The signed-in and the guest context.
        shown: What the video states about the run.
        scenes: The scenes in video order.
        scenes_dir: Folder for the segments.

    Returns:
        The segments in video order.
    """

    def stage(context: BrowserContext) -> Stage:
        page = context.new_page()
        return Stage(page, FilmScreen(page, session.guard, scenes_dir))

    access = Access(stage(session.guest), stage(session.member), session.api)
    film = RestoreFilm(access, session.dagster_url, shown)
    segments: list[FilmSegment] = []
    for scene in scenes:
        segments.extend(film.film(scene))
        logger.info("Scene %s is filmed.", scene.key)
    return segments


def final_guard(session: Session) -> SecretGuard:
    """Return the guard with the cookies that the session has after filming."""
    return session.guard.with_values(cookie_values(session.member))


def check_segments(segments: Sequence[FilmSegment]) -> None:
    """Check that each file is a video that lasts as long as its subtitles.

    Args:
        segments: The segments, with the path of each file.

    Raises:
        FilmCheckError: A file is not a video, is longer than the limit or is shorter than its subtitles.
    """
    for segment in segments:
        try:
            report = MediaReport.model_validate_json(run_tool(probe_argv(segment.path), TOOL_TIMEOUT_SECONDS))
            place_cues([Narration(seconds=media_duration(report), texts=segment.texts)])
        except (RuntimeError, ValueError, RecordingTooLongError) as err:
            msg = f"the segment {segment.path.name} cannot go into the video: {err}"
            raise FilmCheckError(msg) from err


def _old_folder(target: Path) -> Path:
    """Return the place of the earlier folder while a new one takes its place."""
    return target.with_name(f"{target.name}-old")


def replace_folder(new: Path, target: Path) -> None:
    """Put a folder in the place of another. After an error the old folder is back in its place.

    Args:
        new: The finished folder.
        target: The place. A folder that is there goes away after the change.

    Raises:
        OSError: The new folder cannot take the place.
    """
    old = _old_folder(target)
    try:
        if target.exists():
            shutil.rmtree(old, ignore_errors=True)
            target.rename(old)
        new.rename(target)
    except BaseException:
        if old.exists() and not target.exists():
            old.rename(target)
        raise
    shutil.rmtree(old, ignore_errors=True)


def read_before(folder: Path) -> list[FilmSegment]:
    """Read the segments of the part `before`.

    Args:
        folder: Folder of the part.

    Returns:
        The segments, with the path of each file.

    Raises:
        FilmCheckError: There is no such part, or only the folder of an interrupted change is left.
    """
    old = _old_folder(folder)
    if old.exists() and not folder.exists():
        msg = f"the part before is missing, but {old.name} holds an earlier one. Rename {old} to {folder.name}"
        raise FilmCheckError(msg)
    try:
        content = (folder / PART_FILE).read_bytes()
    except FileNotFoundError as err:
        msg = "the part before is missing. Run `just restore-test-film before` after the backup and before the loss"
        raise FilmCheckError(msg) from err
    return [part.model_copy(update={"path": folder / part.path}) for part in SEGMENTS.validate_json(content)]


def copy_segments(segments: Sequence[FilmSegment], scenes_dir: Path) -> list[FilmSegment]:
    """Copy the files of the part `before` next to those of `after`, with a prefix in their names."""
    copies = [part.model_copy(update={"path": scenes_dir / f"{BEFORE_PREFIX}{part.path.name}"}) for part in segments]
    for segment, copy in zip(segments, copies, strict=True):
        shutil.copyfile(segment.path, copy.path)
    return copies


def origin(state: RunState, now: datetime) -> RecordingMeta:
    """Return the environment, the commit and the date of a part."""
    argv = ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"]
    commit = run_tool(argv, TOOL_TIMEOUT_SECONDS).decode().strip()
    return RecordingMeta(environment=f"OVHcloud, chart {state.version}", commit=commit, recorded_on=now.date())


def film_before(settings: FilmSettings, outside: Outside) -> None:
    """Film the platform before the loss into the state folder. An error keeps an earlier part.

    Args:
        settings: Settings of the video.
        outside: The ways to the platform.

    Raises:
        SceneFailedError: A page did not show.
        FilmCheckError: The platform does not show what the subtitles say, or a segment cannot go into the video.
        SecretLeakError: A page or the log holds a secret or private data.
    """
    state = StateStore(settings.state_dir / STATE_FILE).load()
    t1 = load_stand(settings.state_dir / T1_FILE)
    shown = Shown(state, t1, None, origin(state, datetime.now().astimezone()))
    folder = settings.state_dir / FILM_DIR / BEFORE_DIR
    new = folder.with_name(f"{BEFORE_DIR}-new")
    with signed_in(settings, outside) as session:
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(mode=SCENES_DIR_MODE, parents=True)
        # The log starts after the login, because the login logs the name of the viewer.
        with removed_on_error(new), logged_output(new):
            segments = film_scenes(session, shown, BEFORE_SCENES, new)
            check_segments(segments)
            named = [part.model_copy(update={"path": Path(part.path.name)}) for part in segments]
            (new / PART_FILE).write_bytes(SEGMENTS.dump_json(named, indent=2))
            check_log(new, final_guard(session))
    replace_folder(new, folder)


def film_after(settings: FilmSettings, outside: Outside) -> Path:
    """Film the restored platform, and join it with the part `before` into one video.

    An error leaves no output folder and does not change the part `before`.

    Args:
        settings: Settings of the video.
        outside: The ways to the platform.

    Returns:
        The video.

    Raises:
        SceneFailedError: A page did not show.
        FilmCheckError: The part `before` is missing, or the platform does not show what the subtitles say.
        SecretLeakError: A page, an output or the log holds a secret or private data.
    """
    before = read_before(settings.state_dir / FILM_DIR / BEFORE_DIR)
    state = StateStore(settings.state_dir / STATE_FILE).load()
    t1, restored = (load_stand(settings.state_dir / name) for name in (T1_FILE, NOW_FILE))
    require_equal_stand(t1, restored)
    scenes = [with_minutes(scene, state) for scene in AFTER_SCENES]
    now = datetime.now().astimezone()
    meta = origin(state, now)
    with signed_in(settings, outside) as session:
        output_dir = output_dir_for(settings.output_root, now)
        # The log starts after the login, because the login logs the name of the viewer.
        with removed_on_error(output_dir), logged_output(output_dir):
            scenes_dir = output_dir / SCENES_DIR_NAME
            scenes_dir.mkdir(mode=SCENES_DIR_MODE)
            label = scenes_dir / LABEL_NAME
            save_label(outside.browser, label)
            segments = copy_segments(before, scenes_dir)
            segments += film_scenes(session, Shown(state, t1, restored, meta), scenes, scenes_dir)
            guard = final_guard(session)
            film_meta = FilmMeta(
                **meta.model_dump(), name=VIDEO_STEM, limit_seconds=RECORDING_LIMIT_SECONDS, label=label
            )
            video = finish_film(output_dir, segments, film_meta, guard)
            check_log(output_dir, guard)
            shutil.rmtree(scenes_dir)
    return video


def record(part: str, settings: FilmSettings) -> str:
    """Start a browser and film one part.

    Args:
        part: `before` or `after`.
        settings: Settings of the video.

    Returns:
        A sentence with the result.
    """
    with ExitStack() as stack:
        home = stack.enter_context(tempfile.TemporaryDirectory(prefix="srdp-film-"))
        http = stack.enter_context(demo_http_client())
        playwright = stack.enter_context(sync_playwright())
        browser = launch(playwright.chromium, {**os.environ, "HOME": home, "LANGUAGE": "nl"})
        stack.callback(browser.close)
        outside = Outside(browser, partial(browser_context, browser), http)
        if part == BEFORE_DIR:
            film_before(settings, outside)
            return "The part before is filmed."
        return f"The video is {film_after(settings, outside)}."


def main(argv: Sequence[str]) -> int:
    """Film one part and log the result.

    Args:
        argv: The part, `before` or `after`.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=("before", "after"))
    part = parser.parse_args(argv).part
    exit_on_stop_signals()
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stderr)
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        check_debug_env(os.environ)
        settings = FilmSettings()
    except (UnsafeEnvironmentError, ValidationError) as err:
        logger.error("%s", settings_reason(err))  # noqa: TRY400  # no traceback for a setting
        return 1
    try:
        result = record(part, settings)
    except PlaywrightError as err:
        # The text of a Playwright error can hold a cookie or a login URL.
        logger.error("The recording failed with %s. Nothing new was kept.", type(err).__name__)  # noqa: TRY400
        return 1
    except Exception:
        logger.exception("The recording failed. Nothing new was kept.")
        return 1
    logger.info("%s", result)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
