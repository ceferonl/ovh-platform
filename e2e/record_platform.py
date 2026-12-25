"""Film the platform on the dev environment: login, HR chain, API and the operator access over the mesh."""

import logging
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from datetime import UTC, datetime
from ipaddress import IPv4Address
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import urlsplit

import httpx
from entra_check import MICROSOFT_BUTTON_NAME, MS_USER_FIELD, login_with_entra
from entra_session import load_entra_user, settings_reason
from film import FilmMeta, FilmSegment, finish_film, label_page
from film_screen import FilmScreen
from mesh_relay import HTTPS_PORT, mesh_relay
from platform_plan import (
    API_COMMAND,
    LATEST_RUN_QUERY,
    MAX_RUN_AGE,
    PERSONS_QUERY,
    PLATFORM_JOB,
    PLATFORM_LOCATION,
    PLATFORM_SCENES,
    PlatformCheckError,
    PlatformScene,
    chart_version,
    check_latest_run,
    cut_page,
    employee_lines,
    platform_closing_page,
    platform_title_page,
)
from playwright.sync_api import Browser, BrowserContext, BrowserType, Page, StorageState, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from record import (
    NOISY_LOGGERS,
    SCENES_DIR_MODE,
    SCREEN_TIMEOUT_MS,
    TOOL_TIMEOUT_SECONDS,
    VIEWPORT,
    Screens,
    check_probe,
    check_tools,
    cookie_values,
)
from record_session import (
    LOG_FORMAT,
    LOG_NAME,
    SCENES_DIR_NAME,
    exit_on_stop_signals,
    logged_output,
    output_dir_for,
    run_tool,
)
from recording_plan import RECORDING_LIMIT_SECONDS, RecordingMeta
from secret_guard import (
    SecretGuard,
    UnsafeEnvironmentError,
    check_debug_env,
    private_findings,
    raise_findings,
    read_env_file,
)

from oeapi import demo_http_client

logger = logging.getLogger(__name__)

VIDEO_STEM = "video-2-platform-ovhcloud"
REPO_ROOT = Path(__file__).parents[1]
CHART_PIN = "deploy/gitops/clusters/ovhcloud/{env}/apps/srdp-values.yaml"
LABEL_SVG = Path(__file__).parent / "assets" / "eu-ai-label.svg"
LABEL_NAME = "label.png"
LABEL_SELECTOR = "#label"
FILM_LOCALE = "nl-NL"
# The headless shell of Playwright shows an empty page instead of the Chromium error page.
FULL_CHROMIUM = "chromium"
# Time for images, fonts and the first data of a page, before the film starts.
SETTLE_MS = 2000
# Time in which the browser draws the last change of a shot, such as a ring.
DRAW_MS = 500
DNS_ERROR = "ERR_NAME_NOT_RESOLVED"
ERROR_PAGE_TEXT = "#main-message"
HUB_CARD = "a.card"
MICROSOFT_BUTTON = f"button:has-text('{MICROSOFT_BUTTON_NAME}')"
SCHEDULE_TAG = "[class*=BaseTag_baseTag]:has(a:text-is('Every 10 minutes'))"
RUN_ROW = "[class*=RunsFeedRow_rowGrid]:has(a[href='/runs/{run_id}'])"
# The rows of the run list touch each other, so a ring outside the row is hidden.
RING_INSIDE_SCRIPT = "(element) => { element.style.outlineOffset = '-4px'; }"
OPS = "dagster.ops"
RELOAD_BUTTON = "button:enabled:has(:text-is('Reload'))"
PROXY_PATTERN = r"^[A-Za-z0-9.-]+:\d+$"
SETTINGS_HINT = (
    "Run the recording with `just demo-record-platform`. "
    "An empty MESH_OPS_ADDRESS means that the mesh has no address for dagster.ops of dev."
)

Shot = Callable[[], None]


class SceneFailedError(RuntimeError):
    """A page of a scene did not show. The message names the scene and the host only."""


class PlatformSettings(BaseSettings):
    """Settings of the platform recording, read from the environment.

    Attributes:
        record_env: Cloud environment that is filmed. The subtitles name dev.
        domain: Base domain of that environment.
        mesh_proxy: SOCKS5 proxy into the mesh as `host:port`, from `MESH_PROXY`.
        mesh_ops_address: Address of `dagster.ops.<domain>` in the mesh, from `MESH_OPS_ADDRESS`.
        entra_user_file: File with the Entra account of the HR demo user.
        output_root: Folder that holds one folder per recording.
    """

    model_config = SettingsConfigDict(env_prefix="SRDP_", hide_input_in_errors=True)

    record_env: Literal["dev"]
    domain: str
    mesh_proxy: str = Field(validation_alias="MESH_PROXY", pattern=PROXY_PATTERN)
    mesh_ops_address: IPv4Address = Field(validation_alias="MESH_OPS_ADDRESS")
    entra_user_file: Path = Field(default_factory=lambda: Path.home() / ".config/platform/entra-user.secrets")
    output_root: Path = Field(default_factory=lambda: Path.home() / ".local/share/platform/opname")


class Stage(NamedTuple):
    """A browser page and the camera on it."""

    page: Page
    camera: FilmScreen


class Access(NamedTuple):
    """The ways into the platform: a guest page, a signed-in page, the API token and the mesh."""

    guest: Stage
    member: Stage
    token: SecretStr
    open_mesh: Callable[[], AbstractContextManager[Stage]]


def shoot(stage: Stage, scene: PlatformScene, shots: Sequence[Shot], check: str) -> list[FilmSegment]:
    """Film one segment per shot. Each shot prepares the page off camera.

    Args:
        stage: The page and its camera.
        scene: The scene.
        shots: One shot for all texts, or one shot per text.
        check: What the scene shows, for the report.

    Returns:
        The segments in video order.

    Raises:
        ValueError: The number of shots is not one and not the number of texts.
    """
    groups = [scene.texts] if len(shots) == 1 else [(text,) for text in scene.texts]
    segments: list[FilmSegment] = []
    for number, (shot, texts) in enumerate(zip(shots, groups, strict=True), start=1):
        shot()
        stage.page.wait_for_timeout(DRAW_MS)
        segments.append(stage.camera.film(f"{scene.key}-{number}", texts, check))
    return segments


@contextmanager
def masked_playwright(stage: Stage, place: str) -> Generator[None]:
    """Replace a Playwright error by one without a URL, a header or typed text.

    Raises:
        SceneFailedError: A Playwright call failed.
    """
    try:
        yield
    except PlaywrightError as err:
        host = urlsplit(stage.page.url).hostname
        msg = f"{place} stopped on {host}: {type(err).__name__}"
        # The cause is dropped on purpose: a Playwright error can quote a cookie or a login URL.
        raise SceneFailedError(msg) from None


def show(page: Page, url: str, ready: str) -> None:
    """Open a page and wait until the element shows and the page is at rest."""
    page.goto(url, timeout=SCREEN_TIMEOUT_MS)
    settle(page, ready)


def settle(page: Page, ready: str) -> None:
    """Wait until the element shows and the page is at rest."""
    page.locator(ready).first.wait_for(timeout=SCREEN_TIMEOUT_MS)
    page.wait_for_timeout(SETTLE_MS)


def show_local(page: Page, document: str) -> None:
    """Show a local HTML document."""
    page.goto("about:blank", timeout=SCREEN_TIMEOUT_MS)
    page.set_content(document, timeout=SCREEN_TIMEOUT_MS)


class PlatformFilm:
    """Films each scene of `PLATFORM_SCENES` and checks what it shows."""

    def __init__(self, access: Access, domain: str, http: httpx.Client, meta: RecordingMeta) -> None:
        """Store the access, the URLs, the HTTP client for the API and the origin for the title page."""
        self._access = access
        self._hub_url = f"https://{domain}"
        self._screens = Screens(domain)
        self._http = http
        self._meta = meta

    def film(self, scene: PlatformScene) -> list[FilmSegment]:
        """Film one scene.

        Args:
            scene: The scene.

        Returns:
            Its segments in video order.

        Raises:
            SceneFailedError: A page did not show.
            PlatformCheckError: The platform does not show what the subtitles say.
            SecretLeakError: A page showed a secret or private data.
        """
        scenes: dict[str, Callable[[PlatformScene], list[FilmSegment]]] = {
            "title": lambda scene: self._local(scene, platform_title_page(self._meta)),
            "login": self._login,
            "cut": lambda scene: self._local(scene, cut_page()),
            "hub": self._hub,
            "run": self._run,
            "api": self._api,
            "blocked": self._blocked,
            "mesh": self._mesh,
            "closing": lambda scene: self._local(scene, platform_closing_page()),
        }
        return scenes[scene.key](scene)

    def _local(self, scene: PlatformScene, document: str) -> list[FilmSegment]:
        guest = self._access.guest
        with masked_playwright(guest, scene.key):
            return shoot(guest, scene, [lambda: show_local(guest.page, document)], f"{scene.key}: local page")

    def _login(self, scene: PlatformScene) -> list[FilmSegment]:
        page, camera = guest = self._access.guest

        def choose_microsoft() -> None:
            show(page, self._hub_url, MICROSOFT_BUTTON)
            camera.highlight(MICROSOFT_BUTTON)

        def empty_field() -> None:
            page.locator(MICROSOFT_BUTTON).click(timeout=SCREEN_TIMEOUT_MS)
            settle(page, MS_USER_FIELD)

        with masked_playwright(guest, scene.key):
            check = "login: Zitadel offers Microsoft, and the Microsoft field is empty"
            return shoot(guest, scene, [choose_microsoft, empty_field], check)

    def _hub(self, scene: PlatformScene) -> list[FilmSegment]:
        member = self._access.member
        with masked_playwright(member, scene.key):
            shots = [lambda: show(member.page, self._hub_url, HUB_CARD)]
            return shoot(member, scene, shots, "hub: the signed-in user sees the start page")

    def _run(self, scene: PlatformScene) -> list[FilmSegment]:
        page, camera = member = self._access.member
        url = f"{self._screens.host('dagster')}/locations/{PLATFORM_LOCATION}/jobs/{PLATFORM_JOB}/runs"

        def ring_schedule() -> None:
            show(page, url, SCHEDULE_TAG)
            camera.highlight(SCHEDULE_TAG)

        def ring_run() -> None:
            row = RUN_ROW.format(run_id=self._latest_run(page))
            show(page, url, row)
            camera.highlight(row)
            page.locator(row).evaluate(RING_INSIDE_SCRIPT, timeout=SCREEN_TIMEOUT_MS)

        with masked_playwright(member, scene.key):
            minutes = round(MAX_RUN_AGE.total_seconds() / 60)
            check = f"run: {PLATFORM_JOB} ended with success in the last {minutes} minutes"
            return shoot(member, scene, [ring_schedule, ring_run], check)

    def _latest_run(self, page: Page) -> str:
        url = f"{self._screens.host('dagster')}/graphql"
        response = page.request.post(url, data={"query": LATEST_RUN_QUERY}, timeout=SCREEN_TIMEOUT_MS)
        return check_latest_run(response.json(), datetime.now(tz=UTC))

    def _api(self, scene: PlatformScene) -> list[FilmSegment]:
        response = self._http.get(
            f"{self._screens.host('api')}/persons?{PERSONS_QUERY}",
            headers={"Authorization": f"Bearer {self._access.token.get_secret_value()}"},
        )
        response.raise_for_status()
        lines = employee_lines(response.json()["items"])
        member = self._access.member
        with masked_playwright(member, scene.key):
            shots = [lambda: member.camera.show_terminal(API_COMMAND, lines)]
            return shoot(member, scene, shots, f"api: {len(lines.splitlines())} employees with status 200")

    def _blocked(self, scene: PlatformScene) -> list[FilmSegment]:
        page, camera = member = self._access.member
        host = f"dagster.ops of {self._meta.environment}"

        def fail_to_open() -> None:
            try:
                page.goto(self._screens.host(OPS), timeout=SCREEN_TIMEOUT_MS)
            except PlaywrightError as err:
                if DNS_ERROR not in str(err):
                    msg = f"{host} failed without {DNS_ERROR}"
                    raise PlatformCheckError(msg) from None
            else:
                msg = f"{host} opens without the mesh"
                raise PlatformCheckError(msg)
            settle(page, ERROR_PAGE_TEXT)
            camera.highlight(ERROR_PAGE_TEXT)

        with masked_playwright(member, scene.key):
            return shoot(member, scene, [fail_to_open], f"blocked: {DNS_ERROR} without the mesh")

    def _mesh(self, scene: PlatformScene) -> list[FilmSegment]:
        with self._access.open_mesh() as stage, masked_playwright(stage, scene.key):
            page, camera = stage
            url = f"{self._screens.host(OPS)}/deployment/locations"
            shots = [lambda: show(page, url, RELOAD_BUTTON), lambda: camera.highlight(RELOAD_BUTTON)]
            return shoot(stage, scene, shots, "mesh: Dagster offers an enabled Reload button")


def browser_context(browser: Browser, state: StorageState | None = None) -> BrowserContext:
    """Open a Dutch browser context in the size of the video, signed in when there is a state."""
    return browser.new_context(viewport=VIEWPORT, locale=FILM_LOCALE, storage_state=state)


def launch(browser_type: BrowserType, env: Mapping[str, str], *args: str) -> Browser:
    """Start a full Chromium without a window."""
    return browser_type.launch(channel=FULL_CHROMIUM, env={**env}, args=args)


@contextmanager
def mesh_browser(browser_type: BrowserType, env: Mapping[str, str], settings: PlatformSettings) -> Generator[Browser]:
    """Start a second browser that reaches `dagster.ops.<domain>` over the mesh.

    Chromium hands a host name to a SOCKS5 proxy unresolved, so a relay on loopback connects by address.
    """
    host = urlsplit(Screens(settings.domain).host(OPS)).hostname
    with mesh_relay(settings.mesh_proxy, settings.mesh_ops_address) as port:
        rule = f"--host-resolver-rules=MAP {host}:{HTTPS_PORT} 127.0.0.1:{port}"
        browser = launch(browser_type, env, rule)
        try:
            yield browser
        finally:
            browser.close()


def save_label(browser: Browser, path: Path) -> None:
    """Render the AI label to an image."""
    page = browser.new_page()
    try:
        page.set_content(label_page(LABEL_SVG.read_text(encoding="utf-8")), timeout=SCREEN_TIMEOUT_MS)
        page.locator(LABEL_SELECTOR).screenshot(path=path)
    finally:
        page.close()


@contextmanager
def removed_on_error(folder: Path) -> Generator[None]:
    """Remove the folder after any exit with an error."""
    try:
        yield
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            logger.warning("The folder of the failed recording is still there. Remove it by hand: %s", folder)
        raise


def check_log(output_dir: Path, guard: SecretGuard) -> None:
    """Stop when the log holds a secret or private data.

    Raises:
        SecretLeakError: The log holds one.
    """
    text = (output_dir / LOG_NAME).read_text(encoding="utf-8")
    raise_findings([*guard.scan(text, LOG_NAME), *private_findings(text, LOG_NAME)])


def finish_recording(
    output_dir: Path, segments: Sequence[FilmSegment], meta: RecordingMeta, guard: SecretGuard
) -> Path:
    """Make the video from the segments, check the log and remove the scenes folder.

    Returns:
        The video.

    Raises:
        SecretLeakError: An output or the log holds a secret or private data.
    """
    scenes_dir = output_dir / SCENES_DIR_NAME
    film_meta = FilmMeta(
        **meta.model_dump(), name=VIDEO_STEM, limit_seconds=RECORDING_LIMIT_SECONDS, label=scenes_dir / LABEL_NAME
    )
    video = finish_film(output_dir, segments, film_meta, guard)
    check_log(output_dir, guard)
    shutil.rmtree(scenes_dir)
    return video


def film_scenes(
    settings: PlatformSettings, scenes: Sequence[PlatformScene], meta: RecordingMeta, output_dir: Path
) -> Path:
    """Sign in off camera, film the scenes and finish the video in the output folder.

    Returns:
        The video.
    """
    user = load_entra_user(settings.entra_user_file)
    file_values = read_env_file(settings.entra_user_file)
    guard = SecretGuard({f"{settings.entra_user_file.stem}:{key}": value for key, value in file_values.items()})
    scenes_dir = output_dir / SCENES_DIR_NAME
    scenes_dir.mkdir(mode=SCENES_DIR_MODE)
    with ExitStack() as stack:
        home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="srdp-record-")))
        env = {**os.environ, "HOME": str(home), "LANGUAGE": "nl"}
        http = stack.enter_context(demo_http_client())
        playwright = stack.enter_context(sync_playwright())
        browser = launch(playwright.chromium, env)
        stack.callback(browser.close)
        save_label(browser, scenes_dir / LABEL_NAME)
        login_context = browser.new_context()
        check_probe(login_context, guard)
        token = login_with_entra(login_context, settings.domain, user).token
        state = login_context.storage_state()
        guard = guard.with_values({"token": token.get_secret_value(), **cookie_values(login_context)})
        login_context.close()
        logger.info("The Entra user is signed in.")

        def stage(source: Browser, signed_in: StorageState | None) -> Stage:
            page = browser_context(source, signed_in).new_page()
            return Stage(page, FilmScreen(page, guard, scenes_dir))

        @contextmanager
        def open_mesh() -> Generator[Stage]:
            with mesh_browser(playwright.chromium, env, settings) as mesh:
                yield stage(mesh, state)

        access = Access(stage(browser, None), stage(browser, state), token, open_mesh)
        film = PlatformFilm(access, settings.domain, http, meta)
        segments: list[FilmSegment] = []
        for scene in scenes:
            segments.extend(film.film(scene))
            logger.info("Scene %s is filmed.", scene.key)
        guard = guard.with_values(cookie_values(access.member.page.context))
    return finish_recording(output_dir, segments, meta, guard)


def record(settings: PlatformSettings, scenes: Sequence[PlatformScene]) -> Path:
    """Film the scenes into a new output folder. An error leaves no folder.

    Args:
        settings: Settings of the recording.
        scenes: Scenes in video order.

    Returns:
        The video.
    """
    check_tools()
    commit = run_tool(["git", "rev-parse", "--short", "HEAD"], TOOL_TIMEOUT_SECONDS).decode().strip()
    pin = REPO_ROOT / CHART_PIN.format(env=settings.record_env)
    environment = f"OVHcloud {settings.record_env}, chart {chart_version(pin.read_text(encoding='utf-8'))}"
    now = datetime.now().astimezone()
    output_dir = output_dir_for(settings.output_root, now)
    with removed_on_error(output_dir), logged_output(output_dir):
        meta = RecordingMeta(environment=environment, commit=commit, recorded_on=now.date())
        return film_scenes(settings, scenes, meta, output_dir)


def main() -> int:
    """Run the recording and log the result.

    Returns:
        The exit code.
    """
    exit_on_stop_signals()
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, stream=sys.stderr)
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        check_debug_env(os.environ)
        settings = PlatformSettings()
    except (UnsafeEnvironmentError, ValidationError) as err:
        logger.error("%s. %s", settings_reason(err), SETTINGS_HINT)  # noqa: TRY400  # no traceback for a setting
        return 1
    try:
        video = record(settings, PLATFORM_SCENES)
    except PlaywrightError as err:
        # The text of a Playwright error can hold a cookie or a login URL.
        logger.error("The recording failed with %s. No video was kept.", type(err).__name__)  # noqa: TRY400
        return 1
    except Exception:
        logger.exception("The recording failed. No video was kept.")
        return 1
    logger.info("The video is %s.", video)
    return 0


if __name__ == "__main__":
    sys.exit(main())
